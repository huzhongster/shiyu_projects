#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
需求预测引擎 (L2 引擎层 — 客户无关纯函数)
============================================
输入历史订单/改单 (list-of-dict)，输出分品类中长期需求预判。
算法基线：statsmodels 指数平滑 (Holt-Winters)；数据不足时回退移动平均。
不连数据库、不读写文件、不感知具体客户——所有 I/O 由 CLI 层负责。

LLM 行业/客户修正：本引擎只产出**算法基线**，SKILL.md 指导主 agent
在拿到基线后结合行业趋势/客户锁单信息做二次修正并写回契约，
保持引擎纯净、把 LLM 能力留在 agent 层 (低耦合)。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

try:
    import numpy as np
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
    _HAS_STATSMODELS = True
except Exception:  # pragma: no cover - 依赖缺失时优雅回退
    _HAS_STATSMODELS = False


def _month_key(date_val: Any) -> str:
    """把订单日期归一化为 YYYY-MM 月份键。"""
    if isinstance(date_val, str):
        return date_val[:7]
    if isinstance(date_val, datetime):
        return date_val.strftime("%Y-%m")
    return str(date_val)[:7]


def aggregate_monthly_demand(orders: list[dict]) -> dict[str, dict[str, float]]:
    """按 (品类, 月份) 聚合订单量。

    Returns:
        {category: {YYYY-MM: qty}}
    """
    agg: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for o in orders:
        cat = o.get("product_category") or "未分类"
        month = _month_key(o.get("order_date"))
        qty = float(o.get("order_qty") or 0)
        agg[cat][month] += qty
    return {c: dict(sorted(m.items())) for c, m in agg.items()}


def _forecast_series(values: list[float], horizon: int, seasonal_periods: int = 12) -> list[float]:
    """对单条月度序列做时序预测，返回未来 horizon 个月的预测值。"""
    n = len(values)
    if n == 0:
        return [0.0] * horizon

    # 数据太短或无 statsmodels：移动平均回退
    if not _HAS_STATSMODELS or n < max(4, seasonal_periods // 2):
        window = min(3, n)
        avg = sum(values[-window:]) / window
        return [round(avg, 2)] * horizon

    try:
        use_seasonal = n >= 2 * seasonal_periods
        model = ExponentialSmoothing(
            np.asarray(values, dtype=float),
            trend="add",
            seasonal="add" if use_seasonal else None,
            seasonal_periods=seasonal_periods if use_seasonal else None,
            initialization_method="estimated",
        )
        fit = model.fit()
        preds = fit.forecast(horizon)
        return [round(max(0.0, float(v)), 2) for v in preds]
    except Exception:
        window = min(3, n)
        avg = sum(values[-window:]) / window
        return [round(avg, 2)] * horizon


def forecast_demand(
    orders: list[dict],
    horizon: int = 6,
    locked_orders: list[dict] | None = None,
) -> dict[str, Any]:
    """生成分品类中长期需求预测基线。

    Args:
        orders: 历史订单 list-of-dict (含 product_category / order_date / order_qty)。
        horizon: 展望月数。
        locked_orders: 大客户锁单 (可选，用于标注确定性需求下限)。

    Returns:
        结构化预测结果 (payload)，含每品类的历史月度、预测月度、方法、锁单下限。
    """
    monthly = aggregate_monthly_demand(orders)

    # 锁单下限：按品类汇总已锁定订单量 (确定性需求)
    locked_floor: dict[str, float] = defaultdict(float)
    for lo in locked_orders or []:
        if lo.get("is_locked") or lo.get("big_customer"):
            cat = lo.get("product_category") or "未分类"
            locked_floor[cat] += float(lo.get("order_qty") or 0)

    categories_out: list[dict[str, Any]] = []
    for cat, month_map in monthly.items():
        months = list(month_map.keys())
        values = list(month_map.values())
        preds = _forecast_series(values, horizon)
        method = (
            "holt_winters"
            if _HAS_STATSMODELS and len(values) >= 4
            else "moving_average"
        )
        categories_out.append(
            {
                "category": cat,
                "history_months": months,
                "history_values": values,
                "forecast_horizon": horizon,
                "forecast_values": preds,
                "forecast_total": round(sum(preds), 2),
                "locked_floor": round(locked_floor.get(cat, 0.0), 2),
                "method": method,
                # 供 agent LLM 二次修正的锚点
                "llm_adjustment": None,
                "llm_rationale": None,
            }
        )

    categories_out.sort(key=lambda x: x["forecast_total"], reverse=True)
    return {
        "categories": categories_out,
        "summary": {
            "n_categories": len(categories_out),
            "grand_total_forecast": round(
                sum(c["forecast_total"] for c in categories_out), 2
            ),
            "algorithm": "statsmodels.ExponentialSmoothing (基线)",
            "statsmodels_available": _HAS_STATSMODELS,
        },
    }
