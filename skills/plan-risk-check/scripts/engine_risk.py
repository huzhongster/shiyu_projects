#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
计划冲突风险检测引擎 (L2 引擎层 — 客户无关纯函数)
====================================================
校验生产计划的资源/物料/交期冲突，量化延期/成本损失风险等级，
并基于历史案例做相似度推理，给出整改方案锚点 (由 agent LLM 深化)。

三类冲突校验：
  - 物料冲突：计划自制量 > 物料可投产上限 (BOM+库存+在途)；
  - 资源冲突：品类计划自制总量 > 产能上限 (来自产能仿真);
  - 交期冲突：外协量占比过高或交期紧的订单被大量外协。
风险量化：按缺口规模与成本影响映射到等级 (低/中/高/严重)。
案例推理：与 aps_anomaly_history / aps_delay_records 做关键词匹配，
返回最相似历史案例及其 resolution 作为整改参考。
不连数据库、不读写文件。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

_LEVELS = ["低", "中", "高", "严重"]


def _risk_level(ratio: float) -> str:
    """缺口/影响比例 → 风险等级。"""
    if ratio <= 0.05:
        return "低"
    if ratio <= 0.15:
        return "中"
    if ratio <= 0.30:
        return "高"
    return "严重"


def _material_availability(bom, inventory, intransit) -> dict[str, float]:
    inv: dict[str, float] = defaultdict(float)
    for i in inventory:
        inv[i.get("material_code")] += float(i.get("on_hand_qty") or 0)
    for t in intransit:
        inv[t.get("material_code")] += float(t.get("intransit_qty") or 0)
    prod_materials: dict[str, list] = defaultdict(list)
    for b in bom:
        prod_materials[b.get("product_code")].append(
            (b.get("material_code"), float(b.get("qty_per_unit") or 1))
        )
    avail = {}
    for prod, mats in prod_materials.items():
        limits = [inv.get(m, 0) / q for m, q in mats if q > 0]
        avail[prod] = min(limits) if limits else float("inf")
    return avail


def _match_cases(category: str, reason: str, anomalies: list[dict], delays: list[dict]) -> list[dict]:
    """基于品类/原因关键词匹配历史案例，返回参考整改。"""
    matches = []
    for a in anomalies:
        text = f"{a.get('root_cause','')}{a.get('anomaly_type','')}"
        if category and category in text or (reason and reason[:2] in text):
            matches.append(
                {
                    "source": "anomaly_history",
                    "occur_date": str(a.get("occur_date")),
                    "root_cause": a.get("root_cause"),
                    "resolution": a.get("resolution"),
                    "impact_hours": a.get("impact_hours"),
                }
            )
    for d in delays:
        if category and category in str(d.get("delay_reason", "")):
            matches.append(
                {
                    "source": "delay_records",
                    "planned_date": str(d.get("planned_date")),
                    "delay_days": d.get("delay_days"),
                    "delay_reason": d.get("delay_reason"),
                    "cost_impact": d.get("cost_impact"),
                }
            )
    return matches[:3]


def detect_risks(
    plan: dict[str, Any],
    capacity_load: dict[str, Any],
    bom: list[dict],
    inventory: list[dict],
    intransit: list[dict],
    anomaly_history: list[dict],
    delay_records: list[dict],
) -> dict[str, Any]:
    """检测计划冲突并量化风险。

    Args:
        plan: 计划优化产物 payload (取 plan[])。
        capacity_load: 产能仿真产物 payload (取 resource_pool.line_capacity)。
        bom/inventory/intransit: 物料数据。
        anomaly_history/delay_records: 历史案例。

    Returns:
        {risks:[...], summary:{...}}
    """
    plan_items = plan.get("plan", [])
    line_cap = dict(capacity_load.get("resource_pool", {}).get("line_capacity", {}))
    material_avail = _material_availability(bom, inventory, intransit)

    risks: list[dict] = []

    # 1) 物料冲突 (逐订单)
    for item in plan_items:
        prod = item.get("product_code")
        ih = float(item.get("in_house_qty") or 0)
        cap = material_avail.get(prod, float("inf"))
        if cap != float("inf") and ih > cap:
            gap = ih - cap
            ratio = gap / ih if ih else 0
            reason = "物料齐套不足"
            risks.append(
                {
                    "type": "material",
                    "order_id": item.get("order_id"),
                    "category": item.get("product_category"),
                    "gap_qty": round(gap, 2),
                    "level": _risk_level(ratio),
                    "reason": reason,
                    "cases": _match_cases(
                        item.get("product_category"), reason, anomaly_history, delay_records
                    ),
                }
            )

    # 2) 资源冲突 (按品类聚合)
    cat_inhouse: dict[str, float] = defaultdict(float)
    for item in plan_items:
        cat_inhouse[item.get("product_category") or "未分类"] += float(item.get("in_house_qty") or 0)
    for cat, ih in cat_inhouse.items():
        cap = line_cap.get(cat, 0)
        if ih > cap:
            gap = ih - cap
            ratio = gap / ih if ih else 0
            reason = "产线产能冲突"
            risks.append(
                {
                    "type": "resource",
                    "category": cat,
                    "planned_in_house": round(ih, 2),
                    "capacity": round(cap, 2),
                    "gap_qty": round(gap, 2),
                    "level": _risk_level(ratio),
                    "reason": reason,
                    "cases": _match_cases(cat, reason, anomaly_history, delay_records),
                }
            )

    # 3) 交期冲突 (外协占比过高)
    for item in plan_items:
        qty = float(item.get("order_qty") or 0)
        os_ = float(item.get("outsource_qty") or 0)
        if qty > 0 and os_ / qty >= 0.5:
            ratio = os_ / qty
            reason = "高外协占比→交期风险"
            risks.append(
                {
                    "type": "due_date",
                    "order_id": item.get("order_id"),
                    "category": item.get("product_category"),
                    "outsource_ratio": round(ratio, 3),
                    "level": _risk_level(ratio - 0.5),
                    "reason": reason,
                    "cases": _match_cases(
                        item.get("product_category"), reason, anomaly_history, delay_records
                    ),
                }
            )

    level_count = {lv: 0 for lv in _LEVELS}
    for r in risks:
        level_count[r["level"]] = level_count.get(r["level"], 0) + 1
    max_level = "低"
    for lv in _LEVELS:
        if level_count.get(lv, 0) > 0:
            max_level = lv

    return {
        "risks": risks,
        "summary": {
            "n_risks": len(risks),
            "by_type": {
                t: sum(1 for r in risks if r["type"] == t)
                for t in ("material", "resource", "due_date")
            },
            "by_level": level_count,
            "max_level": max_level,
        },
    }
