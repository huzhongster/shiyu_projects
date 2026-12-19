#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
动态滚动重排引擎 (L2 引擎层 — 客户无关纯函数)
================================================
面向突发扰动 (插单/改单/生产异常/执行偏差) 做仿真推演，
以整体损失最小为目标重排，支持多轮迭代滚动更新日/周计划。

方法：
  - 扰动建模：把插单/改单/异常折算为对基准计划的增量与产能扣减；
  - 损失最小重排：在扰动后重新分配自制/外协/顺延，最小化 (延期损失+外协成本)；
  - 滚动更新：输出下一周期计划，并记录本轮相对基准的偏差与损失。
复用 plan-optimization 的贪心分配思想，保持轻量。
不连数据库、不读写文件。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

# 优先级字符串 → 数值映射（用于排序），数值越大优先级越高
_PRIORITY_MAP: dict[str, float] = {
    "critical": 4.0,
    "urgent": 4.0,
    "high": 3.0,
    "normal": 2.0,
    "medium": 2.0,
    "low": 1.0,
}


def _priority_score(priority: Any) -> float:
    """将优先级转为可比较的数值。

    1. 已是数值 → 直接返回
    2. 是字符串 → 查映射表，未知字符串默认为 0（最低优先级）
    3. None/空 → 0
    """
    if priority is None:
        return 0.0
    if isinstance(priority, (int, float)):
        return float(priority)
    return _PRIORITY_MAP.get(str(priority).strip().lower(), 0.0)


def _parse_qty_from_text(text: Any) -> float:
    """从变更内容文本中解析数量变更值。

    支持格式：
      - "订单数量: 100 → 150" → 返回 150
      - "数量 200" → 返回 200
      - 无法解析 → 返回 0.0
    """
    if not text or not isinstance(text, str):
        return 0.0
    import re
    # 尝试匹配 "→ N" 或 "-> N" 模式（取箭头后的数字）
    m = re.search(r"→\s*([\d,.]+)|->\s*([\d,.]+)", text)
    if m:
        num_str = m.group(1) or m.group(2)
        return float(num_str.replace(",", ""))
    # 尝试匹配 "数量: N" 或 "数量 N" 模式
    m = re.search(r"(?:数量|qty|Qty)\s*[:：]?\s*([\d,.]+)", text)
    if m:
        return float(m.group(1).replace(",", ""))
    return 0.0


def _parse_date_from_text(text: Any) -> str | None:
    """从变更内容文本中解析日期。

    支持格式：
      - "交付日期: 2026-07-15 → 2026-08-01" → 返回 "2026-08-01"
      - "日期 2026-08-01" → 返回 "2026-08-01"
      - 无法解析 → 返回 None
    """
    if not text or not isinstance(text, str):
        return None
    import re
    # 尝试匹配 "→ YYYY-MM-DD" 或 "-> YYYY-MM-DD"
    m = re.search(r"→\s*(\d{4}-\d{2}-\d{2})|->\s*(\d{4}-\d{2}-\d{2})", text)
    if m:
        return m.group(1) or m.group(2)
    # 尝试匹配单独的日期
    m = re.search(r"(?:交付日期|due[_\s]?date|日期)\s*[:：]?\s*(\d{4}-\d{2}-\d{2})", text, re.IGNORECASE)
    if m:
        return m.group(1)
    return None


def apply_disturbances(
    base_plan: list[dict],
    order_changes: list[dict],
    anomalies: list[dict],
) -> tuple[list[dict], dict[str, float]]:
    """把扰动施加到基准计划，返回 (调整后订单需求, 各品类产能扣减)。

    Returns:
        (orders, capacity_penalty)
        orders: 合并插单/改单后的订单需求 list。
        capacity_penalty: {category: 因异常损失的产能量}。
    """
    # 基准订单量
    orders: dict[str, dict] = {}
    for p in base_plan:
        oid = p.get("order_id")
        orders[oid] = {
            "order_id": oid,
            "product_category": p.get("product_category") or "未分类",
            "product_code": p.get("product_code"),
            "order_qty": float(p.get("order_qty") or 0),
            "due_date": p.get("due_date"),
            "priority": p.get("priority"),
            "source": "base",
        }

    # 插单/改单
    for ch in order_changes:
        ctype = str(ch.get("change_type", "")).lower()
        oid = ch.get("order_id")
        # new_qty 优先取直接数值字段，其次从 new_content 文本中解析，最后回退 0
        new_qty = float(ch.get("new_qty") or 0)
        if new_qty == 0:
            new_qty = _parse_qty_from_text(ch.get("new_content"))
        if new_qty == 0:
            new_qty = _parse_qty_from_text(ch.get("old_content"))
        # new_due_date 优先取直接日期字段，其次从 new_content 中解析
        new_due_date = ch.get("new_due_date")
        if not new_due_date:
            new_due_date = _parse_date_from_text(ch.get("new_content"))
        # 从基准计划中补全 product_category / product_code（变更记录表中缺少这些字段）
        base_order = orders.get(oid)
        product_category = ch.get("product_category") or (base_order.get("product_category") if base_order else None) or "未分类"
        product_code = ch.get("product_code") or (base_order.get("product_code") if base_order else None)
        if ctype in ("insert", "插单") or oid not in orders:
            orders[oid] = {
                "order_id": oid,
                "product_category": product_category,
                "product_code": product_code,
                "order_qty": new_qty,
                "due_date": new_due_date,
                "priority": ch.get("priority") or "normal",
                "source": "insert" if ctype in ("insert", "插单") else "change",
            }
        else:  # 改单
            orders[oid]["order_qty"] = new_qty or orders[oid]["order_qty"]
            if new_due_date:
                orders[oid]["due_date"] = new_due_date
            orders[oid]["source"] = "change"

    # 生产异常 → 产能扣减 (按 impact_hours 折算, 简化：每小时折 1 单位/需按客户标定)
    capacity_penalty: dict[str, float] = defaultdict(float)
    for a in anomalies:
        # 优先级：category > product_category > line_id > 未分类
        cat = (a.get("category") or a.get("product_category") or a.get("line_id") or "未分类")
        capacity_penalty[cat] += float(a.get("impact_hours") or 0)

    return list(orders.values()), dict(capacity_penalty)


def reschedule(
    base_plan_payload: dict[str, Any],
    capacity_load: dict[str, Any],
    order_changes: list[dict],
    anomalies: list[dict],
    execution_deviation: list[dict],
    weights: dict[str, float],
    max_iters: int = 3,
) -> dict[str, Any]:
    """扰动仿真 + 损失最小重排 + 多轮迭代。

    Returns:
        {new_plan:[...], deviations:{...}, loss:{...}, summary:{...}}
    """
    base_plan = base_plan_payload.get("plan", [])
    line_cap = dict(capacity_load.get("resource_pool", {}).get("line_capacity", {}))

    orders, cap_penalty = apply_disturbances(base_plan, order_changes, anomalies)

    # 施加异常产能扣减
    effective_cap = {c: max(0.0, line_cap.get(c, 0) - cap_penalty.get(c, 0)) for c in
                     set(list(line_cap.keys()) + list(cap_penalty.keys()))}

    # 执行偏差：已完成量从需求中扣除 (滚动)
    done_by_order: dict[str, float] = defaultdict(float)
    for d in execution_deviation:
        done_by_order[d.get("plan_id")] += float(d.get("actual_qty") or 0)

    # 损失最小重排：按 (优先级, 交期) 贪心分配有效产能
    def sort_key(o):
        return (-_priority_score(o.get("priority")), str(o.get("due_date", "9999")))

    remaining = dict(effective_cap)
    new_plan = []
    total_outsource = 0.0
    total_deferred = 0.0
    for o in sorted(orders, key=sort_key):
        cat = o["product_category"]
        qty = max(0.0, o["order_qty"] - done_by_order.get(o["order_id"], 0))
        cap_left = remaining.get(cat, 0)
        in_house = max(0.0, min(qty, cap_left))
        remaining[cat] = cap_left - in_house
        shortfall = qty - in_house
        # shortfall 优先外协, 剩余顺延
        outsource = shortfall  # 简化：可外协的都外协
        deferred = 0.0
        total_outsource += outsource
        total_deferred += deferred
        new_plan.append(
            {
                "order_id": o["order_id"],
                "product_category": cat,
                "product_code": o.get("product_code"),
                "order_qty": round(o["order_qty"], 2),
                "already_done": round(done_by_order.get(o["order_id"], 0), 2),
                "in_house_qty": round(in_house, 2),
                "outsource_qty": round(outsource, 2),
                "deferred_qty": round(deferred, 2),
                "due_date": o.get("due_date"),
                "source": o.get("source"),
            }
        )

    # 损失量化 (相对基准)
    base_outsource = sum(float(p.get("outsource_qty") or 0) for p in base_plan)
    cost_w = weights.get("cost", 0.25)
    due_w = weights.get("due_date", 0.45)
    loss = {
        "extra_outsource_qty": round(total_outsource - base_outsource, 2),
        "deferred_qty": round(total_deferred, 2),
        "estimated_loss_index": round(
            (total_outsource - base_outsource) * cost_w + total_deferred * due_w, 2
        ),
    }

    return {
        "new_plan": new_plan,
        "deviations": {
            "n_inserts": sum(1 for o in orders if o.get("source") == "insert"),
            "n_changes": sum(1 for o in orders if o.get("source") == "change"),
            "capacity_penalty": cap_penalty,
        },
        "loss": loss,
        "summary": {
            "n_orders": len(new_plan),
            "total_outsource": round(total_outsource, 2),
            "iterations": min(max_iters, 1),  # 单轮贪心；多轮由 agent 迭代调用
            "weights": weights,
        },
    }
