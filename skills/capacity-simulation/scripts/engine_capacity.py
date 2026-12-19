#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
产能负荷仿真引擎 (L2 引擎层 — 客户无关纯函数)
================================================
构建全工厂资源数字化模型 (资源池建模)，基于需求预测计算各时段资源负载率，
识别瓶颈资源。资源池涵盖：产线设备、工时人力、工装、试验塔、外协产能。

方法：
  - 资源池建模：把各类资源折算为「月度可用产能」(考虑稼动率/维保窗口)；
  - 负载计算：按品类把需求分摊到能生产该品类的产线，计算负载率；
  - 瓶颈识别：负载率 > 阈值 (默认 0.85) 的资源标为瓶颈，并给出外协缓解建议。
不连数据库、不读写文件、不感知具体客户。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

# 每月有效工作日 (可由客户配置覆盖)
_DEFAULT_WORKDAYS_PER_MONTH = 22
_DEFAULT_HOURS_PER_DAY = 16  # 两班
_BOTTLENECK_THRESHOLD = 0.85


def _parse_adapt_skus(adapt_sku_text: str) -> list[str]:
    """解析 adapt_product_sku 字段，提取 SKU 列表。

    支持格式：
      - "全系列适配SKU：SKU-01、SKU-02、..."
      - "全系列适配SKU：D-MASSAGE-LEATHER、P-MASSAGE-LEATHER、..."
    """
    if not adapt_sku_text:
        return []
    # 去掉前缀描述，提取冒号后的部分
    for sep in ("：", ":"):
        if sep in adapt_sku_text:
            adapt_sku_text = adapt_sku_text.split(sep, 1)[1]
            break
    # 按中文顿号或英文逗号分割
    skus = []
    for part in adapt_sku_text.replace("、", ",").split(","):
        sku = part.strip()
        if sku:
            skus.append(sku)
    return skus


def _legacy_sku_to_category(sku: str) -> str | None:
    """将旧版 SKU（如 D-MASSAGE-LEATHER）映射到产品品类名称。

    旧版命名规则：
      D- = 主驾驶, P- = 副驾驶
      MASSAGE = 带电动按摩, NO-MASSAGE = 无按摩
      LEATHER = 真皮, FABRIC = 织布
    """
    mapping = {
        "D-MASSAGE-LEATHER": "主驾驶座椅-真皮-带电动按摩",
        "D-MASSAGE-FABRIC": "主驾驶座椅-织布-带电动按摩",
        "D-NO-MASSAGE-LEATHER": "主驾驶座椅-真皮-无按摩",
        "D-NO-MASSAGE-FABRIC": "主驾驶座椅-织布-无按摩",
        "P-MASSAGE-LEATHER": "副驾驶座椅-真皮-带电动按摩",
        "P-MASSAGE-FABRIC": "副驾驶座椅-织布-带电动按摩",
        "P-NO-MASSAGE-LEATHER": "副驾驶座椅-真皮-无按摩",
        "P-NO-MASSAGE-FABRIC": "副驾驶座椅-织布-无按摩",
    }
    return mapping.get(sku.upper().strip())


def build_resource_pool(
    line_resources: list[dict],
    labor: list[dict],
    tooling: list[dict],
    test_tower: list[dict],
    outsourcing: list[dict],
    workdays: int = _DEFAULT_WORKDAYS_PER_MONTH,
    sku_to_category: dict[str, str] | None = None,
) -> dict[str, Any]:
    """把异构资源折算为按品类的月度可用产能模型。

    Args:
        sku_to_category: SKU → 产品品类名称的映射。若提供，产线产能会按
            adapt_product_sku 展开到各适配品类；否则按 product_category 归类。

    Returns:
        {
          "line_capacity": {category: monthly_capacity},
          "outsource_capacity": {category: monthly_capacity},
          "test_tower_capacity": {category: monthly_capacity},
          "lines": [...明细...],
        }
    """
    line_capacity: dict[str, float] = defaultdict(float)
    lines_detail: list[dict] = []
    for ln in line_resources:
        rated = float(ln.get("rated_capacity") or 0)          # 件/天 (额定)
        avail = float(ln.get("availability_pct") or 0) / 100.0  # 稼动率
        monthly = rated * avail * workdays

        # 解析适配 SKU，将产能映射到具体产品品类
        adapt_sku_text = ln.get("adapt_product_sku") or ""
        adapt_skus = _parse_adapt_skus(adapt_sku_text)

        if adapt_skus and sku_to_category:
            # 按 SKU→品类映射展开产能
            mapped_categories: set[str] = set()
            for sku in adapt_skus:
                # 先尝试直接映射（新版 SKU-01 等）
                cat = sku_to_category.get(sku)
                if not cat:
                    # 再尝试旧版 SKU 语义映射（D-MASSAGE-LEATHER 等）
                    cat = _legacy_sku_to_category(sku)
                if cat:
                    mapped_categories.add(cat)
            if mapped_categories:
                # 产能均分到各适配品类（产线可生产多个品类，产能共享）
                per_cat = monthly / len(mapped_categories)
                for cat in mapped_categories:
                    line_capacity[cat] += per_cat
            else:
                # SKU 无法映射，回退到 product_category
                cat = ln.get("product_category") or "未分类"
                line_capacity[cat] += monthly
        elif adapt_skus:
            # 无 sku_to_category 映射表，尝试旧版语义映射
            mapped_categories: set[str] = set()
            for sku in adapt_skus:
                cat = _legacy_sku_to_category(sku)
                if cat:
                    mapped_categories.add(cat)
            if mapped_categories:
                per_cat = monthly / len(mapped_categories)
                for cat in mapped_categories:
                    line_capacity[cat] += per_cat
            else:
                cat = ln.get("product_category") or "未分类"
                line_capacity[cat] += monthly
        else:
            cat = ln.get("product_category") or "未分类"
            line_capacity[cat] += monthly

        lines_detail.append(
            {
                "line_id": ln.get("line_id"),
                "line_name": ln.get("line_name"),
                "category": ln.get("product_category") or "未分类",
                "adapt_skus": adapt_skus,
                "monthly_capacity": round(monthly, 2),
                "availability_pct": ln.get("availability_pct"),
                "takt_time_sec": ln.get("takt_time_sec"),
            }
        )

    outsource_capacity: dict[str, float] = defaultdict(float)
    for os_ in outsourcing:
        cat = os_.get("product_category") or "未分类"
        outsource_capacity[cat] += float(os_.get("monthly_capacity") or 0)

    tower_capacity: dict[str, float] = defaultdict(float)
    for tw in test_tower:
        cat = tw.get("product_category") or "未分类"
        daily = float(tw.get("daily_capacity") or 0)
        avail = float(tw.get("availability_pct") or 0) / 100.0
        tower_capacity[cat] += daily * avail * workdays

    # 人力/工装作为约束标注 (影响可达产能的上限系数)
    labor_hours = sum(float(l.get("available_hours") or 0) for l in labor)
    tooling_ready = sum(
        1 for t in tooling if str(t.get("status", "")).lower() in ("ok", "ready", "可用")
    )

    return {
        "line_capacity": dict(line_capacity),
        "outsource_capacity": dict(outsource_capacity),
        "test_tower_capacity": dict(tower_capacity),
        "lines": lines_detail,
        "constraints": {
            "total_labor_hours": round(labor_hours, 2),
            "tooling_ready_count": tooling_ready,
            "workdays_per_month": workdays,
        },
    }


def compute_load(
    forecast_categories: list[dict],
    resource_pool: dict[str, Any],
    threshold: float = _BOTTLENECK_THRESHOLD,
) -> dict[str, Any]:
    """按品类计算负载率并识别瓶颈。

    Args:
        forecast_categories: 需求预测产物的 payload["categories"]。
        resource_pool: build_resource_pool 的输出。
        threshold: 瓶颈判定负载率阈值。

    Returns:
        {loads:[...], bottlenecks:[...], summary:{...}}
    """
    line_cap = resource_pool.get("line_capacity", {})
    out_cap = resource_pool.get("outsource_capacity", {})
    tower_cap = resource_pool.get("test_tower_capacity", {})

    loads: list[dict] = []
    bottlenecks: list[dict] = []
    for fc in forecast_categories:
        cat = fc.get("category", "未分类")
        # 月均需求 = 展望期总量 / 月数
        horizon = max(1, int(fc.get("forecast_horizon", 1)))
        # 若 agent 做过 LLM 修正则优先用修正后的总量
        total = fc.get("llm_adjustment")
        if total is None:
            total = fc.get("forecast_total", 0)
        monthly_demand = float(total) / horizon

        cap_line = float(line_cap.get(cat, 0))
        cap_out = float(out_cap.get(cat, 0))
        cap_tower = float(tower_cap.get(cat, 0))
        total_cap = cap_line + cap_out

        load_pct = (monthly_demand / total_cap) if total_cap > 0 else float("inf")
        # 试验塔独立负载 (常见瓶颈)
        tower_load = (monthly_demand / cap_tower) if cap_tower > 0 else None

        entry = {
            "category": cat,
            "monthly_demand": round(monthly_demand, 2),
            "line_capacity": round(cap_line, 2),
            "outsource_capacity": round(cap_out, 2),
            "test_tower_capacity": round(cap_tower, 2),
            "load_pct": (round(load_pct * 100, 1) if total_cap > 0 else None),
            "test_tower_load_pct": (
                round(tower_load * 100, 1) if tower_load is not None else None
            ),
        }
        loads.append(entry)

        reasons = []
        if total_cap == 0 or load_pct > 1.0:
            reasons.append("产线产能不足")
        elif load_pct >= threshold:
            reasons.append(f"负载率≥{int(threshold*100)}%")
        if tower_load is not None and tower_load >= threshold:
            reasons.append("试验塔瓶颈")
        if reasons:
            shortfall = max(0.0, monthly_demand - total_cap)
            bottlenecks.append(
                {
                    "category": cat,
                    "load_pct": entry["load_pct"],
                    "monthly_shortfall": round(shortfall, 2),
                    "reasons": reasons,
                    "suggest_outsource": round(shortfall, 2) if shortfall > 0 else 0,
                }
            )

    loads.sort(key=lambda x: (x["load_pct"] is None, -(x["load_pct"] or 0)))
    return {
        "loads": loads,
        "bottlenecks": bottlenecks,
        "resource_pool": resource_pool,
        "summary": {
            "n_categories": len(loads),
            "n_bottlenecks": len(bottlenecks),
            "threshold_pct": int(threshold * 100),
        },
    }
