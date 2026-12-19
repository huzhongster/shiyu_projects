#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多约束计划优化引擎 (L2 引擎层 — 客户无关纯函数)
==================================================
综合交期/成本/产能/物料约束，多目标求解生成全局最优生产计划。
主求解器：OR-Tools CP-SAT (整数规划)；不可用时回退贪心启发式 (按优先级+交期排序)。

决策变量：每个订单在各时段 (月) 的排产量 / 是否外协。
约束：
  - 产能约束：各品类各月排产量 ≤ 可用产能 (来自产能仿真)；
  - 物料约束：受 BOM + 库存 + 在途约束的可投产量；
  - 需求约束：满足订单量 (允许延期，计惩罚)。
目标 (加权，权重来自客户配置 priority_weights)：
  - 交期：最小化加权延期；
  - 成本：最小化外协成本；
  - 产能：最大化产能利用率 (等价最小化闲置)；
  - 物料：优先齐套订单。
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


try:
    from ortools.sat.python import cp_model
    _HAS_ORTOOLS = True
except Exception:  # pragma: no cover
    _HAS_ORTOOLS = False


def _material_availability(bom: list[dict], inventory: list[dict], intransit: list[dict]) -> dict[str, float]:
    """按产品编码估算受物料约束的可投产上限 (最紧材料决定)。"""
    inv: dict[str, float] = defaultdict(float)
    for i in inventory:
        inv[i.get("material_code")] += float(i.get("on_hand_qty") or 0)
    for t in intransit:
        inv[t.get("material_code")] += float(t.get("intransit_qty") or 0)

    # 每产品所需材料
    prod_materials: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for b in bom:
        prod_materials[b.get("product_code")].append(
            (b.get("material_code"), float(b.get("qty_per_unit") or 1))
        )

    avail: dict[str, float] = {}
    for prod, mats in prod_materials.items():
        limits = []
        for mat, qpu in mats:
            if qpu > 0:
                limits.append(inv.get(mat, 0) / qpu)
        avail[prod] = min(limits) if limits else float("inf")
    return avail


def _greedy_plan(orders, capacity_by_cat, material_avail, weights) -> list[dict]:
    """回退启发式：按 (优先级, 交期) 排序，依次占用产能与物料。"""
    remaining_cap = dict(capacity_by_cat)
    remaining_mat = dict(material_avail)

    def sort_key(o):
        return (-_priority_score(o.get("priority")), str(o.get("due_date", "9999")))

    plan = []
    for o in sorted(orders, key=sort_key):
        cat = o.get("product_category") or "未分类"
        prod = o.get("product_code")
        qty = float(o.get("order_qty") or 0)
        cap_left = remaining_cap.get(cat, 0)
        mat_left = remaining_mat.get(prod, float("inf"))
        producible = max(0.0, min(qty, cap_left, mat_left))
        outsource = qty - producible
        remaining_cap[cat] = cap_left - producible
        if mat_left != float("inf"):
            remaining_mat[prod] = mat_left - producible
        plan.append(
            {
                "order_id": o.get("order_id"),
                "product_category": cat,
                "product_code": prod,
                "order_qty": qty,
                "in_house_qty": round(producible, 2),
                "outsource_qty": round(outsource, 2),
                "due_date": o.get("due_date"),
                "priority": o.get("priority"),
            }
        )
    return plan


def optimize_plan(
    orders: list[dict],
    capacity_load: dict[str, Any],
    bom: list[dict],
    inventory: list[dict],
    intransit: list[dict],
    weights: dict[str, float],
) -> dict[str, Any]:
    """生成全局最优生产计划。

    Args:
        orders: 待排订单 (含 product_category/product_code/order_qty/due_date/priority)。
        capacity_load: 产能仿真产物 payload (取 resource_pool.line_capacity + outsource)。
        bom / inventory / intransit: 物料数据。
        weights: 多目标权重 (due_date/cost/capacity/material)。

    Returns:
        {plan:[...], summary:{...}}
    """
    pool = capacity_load.get("resource_pool", {})
    line_cap = dict(pool.get("line_capacity", {}))
    material_avail = _material_availability(bom, inventory, intransit)

    if not _HAS_ORTOOLS or not orders:
        plan = _greedy_plan(orders, line_cap, material_avail, weights)
        method = "greedy_heuristic" if orders else "empty"
    else:
        plan = _cpsat_plan(orders, line_cap, material_avail, weights)
        method = "ortools_cp_sat"

    total_qty = sum(p["order_qty"] for p in plan)
    in_house = sum(p["in_house_qty"] for p in plan)
    outsource = sum(p["outsource_qty"] for p in plan)
    return {
        "plan": plan,
        "summary": {
            "n_orders": len(plan),
            "total_qty": round(total_qty, 2),
            "in_house_qty": round(in_house, 2),
            "outsource_qty": round(outsource, 2),
            "in_house_ratio": round(in_house / total_qty, 4) if total_qty else 0,
            "method": method,
            "weights": weights,
            "ortools_available": _HAS_ORTOOLS,
        },
    }


def _cpsat_plan(orders, line_cap, material_avail, weights) -> list[dict]:
    """CP-SAT 整数规划：决策各订单自制量，最小化加权 (延期 + 外协成本)。"""
    model = cp_model.CpModel()
    scale = 1  # 数量取整

    in_house_vars = {}
    outsource_vars = {}
    cat_terms: dict[str, list] = defaultdict(list)

    # 交期权重：越早交期惩罚越高 (用排序序号近似)
    due_sorted = sorted(
        range(len(orders)),
        key=lambda i: str(orders[i].get("due_date", "9999")),
    )
    due_rank = {i: r for r, i in enumerate(due_sorted)}

    obj_terms = []
    for idx, o in enumerate(orders):
        qty = int(round(float(o.get("order_qty") or 0) / scale))
        cat = o.get("product_category") or "未分类"
        prod = o.get("product_code")
        mat_cap = material_avail.get(prod, float("inf"))
        ub_inhouse = qty
        if mat_cap != float("inf"):
            ub_inhouse = min(qty, int(mat_cap))

        ih = model.NewIntVar(0, max(0, ub_inhouse), f"ih_{idx}")
        os_ = model.NewIntVar(0, qty, f"os_{idx}")
        model.Add(ih + os_ == qty)
        in_house_vars[idx] = ih
        outsource_vars[idx] = os_
        cat_terms[cat].append(ih)

        # 外协成本惩罚 (cost 权重) + 延期惩罚 (due_date 权重, 早交期外协惩罚更重)
        cost_w = int(weights.get("cost", 0.25) * 100)
        due_w = int(weights.get("due_date", 0.45) * 100)
        rank_penalty = (len(orders) - due_rank[idx])  # 越早交期越大
        obj_terms.append(os_ * (cost_w + due_w * rank_penalty // max(1, len(orders))))

    # 产能约束：各品类自制总量 ≤ 可用产线产能
    for cat, terms in cat_terms.items():
        cap = int(line_cap.get(cat, 0))
        model.Add(sum(terms) <= cap)

    model.Minimize(sum(obj_terms))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 10.0
    status = solver.Solve(model)

    plan = []
    solved = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    for idx, o in enumerate(orders):
        qty = float(o.get("order_qty") or 0)
        if solved:
            ih = float(solver.Value(in_house_vars[idx])) * scale
            os_ = float(solver.Value(outsource_vars[idx])) * scale
        else:
            ih, os_ = 0.0, qty
        plan.append(
            {
                "order_id": o.get("order_id"),
                "product_category": o.get("product_category") or "未分类",
                "product_code": o.get("product_code"),
                "order_qty": qty,
                "in_house_qty": round(ih, 2),
                "outsource_qty": round(os_, 2),
                "due_date": o.get("due_date"),
                "priority": o.get("priority"),
            }
        )
    return plan
