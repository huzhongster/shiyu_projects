# -*- coding: utf-8 -*-
"""
CPK / CMK 与安全件阈值差距（Gap）分析 — 纯函数工具 (L2)
=======================================================
面向前端 CPK 趋势图，提供与安全件阈值（默认 1.67，IATF16949）差距的
计算与汇总统计，无外部数据库依赖，便于单元测试与复用：

  - classify_level           按 Cpk 值分级（excellent / qualified / unqualified）
  - compute_gap              计算单点 gap = cpk − 阈值
  - compute_gap_summary      汇总趋势摘要（最新值/极值/均值/低于阈值统计/
                             连续低于次数/趋势方向）
  - level_color              前端可用的等级颜色映射

计算约定：
  - gap 默认对安全件阈值 1.67（安全件强制要求 Cpk≥1.67，如座椅骨架/滑轨）；
    一般件合格线 1.33 仅作参考（qualified_threshold）。
  - gap < 0 表示当前能力未达安全件要求；gap >= 0 表示达标。
  - 趋势方向基于最近两点差分：斜率 > 0 up / < 0 down / 否则 flat；
    数据不足 2 点返回 'insufficient'。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

# ── 与 stat_utils / quality_repo 保持一致的能力分级阈值 ──
DEFAULT_SAFETY_THRESHOLD = 1.67   # 安全件 Cpk 要求（IATF16949）
DEFAULT_QUALIFIED_THRESHOLD = 1.33  # 一般功能件 Cpk 要求

LEVEL_LABELS: Dict[str, str] = {
    "excellent": "优秀",
    "qualified": "合格",
    "unqualified": "不合格",
    "unknown": "未计算",
}

# 前端 ECharts 配色（与 quality_routes 的等级语义一致）
LEVEL_COLORS: Dict[str, str] = {
    "excellent": "#4CAF50",   # 绿
    "qualified": "#FF9800",   # 橙
    "unqualified": "#F44336",  # 红
    "unknown": "#9E9E9E",      # 灰
}


def classify_level(
    cpk_value: Optional[float],
    safety_threshold: float = DEFAULT_SAFETY_THRESHOLD,
    qualified_threshold: float = DEFAULT_QUALIFIED_THRESHOLD,
) -> str:
    """按 Cpk 值分级。

    Returns:
        'excellent'  cpk >= safety_threshold（1.67）
        'qualified'  qualified_threshold <= cpk < safety_threshold
        'unqualified' cpk < qualified_threshold
        'unknown'    cpk_value 为空/非数值
    """
    if cpk_value is None:
        return "unknown"
    try:
        cpk = float(cpk_value)
    except (TypeError, ValueError):
        return "unknown"
    if cpk >= safety_threshold:
        return "excellent"
    if cpk >= qualified_threshold:
        return "qualified"
    return "unqualified"


def compute_gap(
    cpk_value: Optional[float],
    safety_threshold: float = DEFAULT_SAFETY_THRESHOLD,
    ndigits: int = 3,
) -> Optional[float]:
    """计算单点 gap = cpk − 阈值（可为负，None 表示无法计算）。"""
    if cpk_value is None:
        return None
    try:
        cpk = float(cpk_value)
    except (TypeError, ValueError):
        return None
    return round(cpk - safety_threshold, ndigits)


def _safe_float(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _trend_direction(items: List[Dict[str, Any]], key: str = "cpk_value") -> str:
    """基于最近两点差分判断趋势方向；数据不足返回 'insufficient'。"""
    if len(items) < 2:
        return "insufficient"
    prev = _safe_float(items[-2].get(key))
    curr = _safe_float(items[-1].get(key))
    if prev is None or curr is None:
        return "insufficient"
    diff = curr - prev
    if diff > 1e-9:
        return "up"
    if diff < -1e-9:
        return "down"
    return "flat"


def _consecutive_below(
    items: List[Dict[str, Any]],
    safety_threshold: float = DEFAULT_SAFETY_THRESHOLD,
    key: str = "cpk_value",
) -> int:
    """从最新一条向前统计连续低于阈值的次数（0 表示最新点达标）。"""
    count = 0
    for item in reversed(items):
        cpk = _safe_float(item.get(key))
        if cpk is None or cpk >= safety_threshold:
            break
        count += 1
    return count


def compute_gap_summary(
    items: List[Dict[str, Any]],
    safety_threshold: float = DEFAULT_SAFETY_THRESHOLD,
    qualified_threshold: float = DEFAULT_QUALIFIED_THRESHOLD,
) -> Dict[str, Any]:
    """汇总 CPK 趋势的差距统计摘要（供前端趋势卡片渲染）。

    items 约定为按时间升序的能力指数行（与 list_capability_trend 返回一致，
    每条含 cpk_value / calculated_at / capability_level 等字段）。

    Returns:
        {
            "safety_threshold": 1.67,
            "qualified_threshold": 1.33,
            "count": 90,                       # 有效样本数
            "latest": {"cpk": 1.52, "gap": -0.15, "calculated_at": "..."},
            "min_cpk": 1.21, "max_cpk": 1.88, "avg_cpk": 1.56,
            "points_below_safety": 12,          # 历史低于 1.67 的点数
            "below_ratio": 0.133,               # 低于阈值占比（0~1）
            "consecutive_below": 2,             # 当前连续低于 1.67 的次数
            "trend": "down",                    # up / down / flat / insufficient
            "current_level": "qualified",
            "current_level_label": "合格",
        }
    """
    cpks: List[Tuple[float, Dict[str, Any]]] = []
    for item in items:
        cpk = _safe_float(item.get("cpk_value"))
        if cpk is not None:
            cpks.append((cpk, item))

    count = len(cpks)
    if count == 0:
        return {
            "safety_threshold": safety_threshold,
            "qualified_threshold": qualified_threshold,
            "count": 0,
            "latest": None,
            "min_cpk": None, "max_cpk": None, "avg_cpk": None,
            "points_below_safety": 0,
            "below_ratio": 0.0,
            "consecutive_below": 0,
            "trend": "insufficient",
            "current_level": "unknown",
            "current_level_label": LEVEL_LABELS["unknown"],
        }

    values = [c for c, _ in cpks]
    latest_cpk = values[-1]
    latest_item = cpks[-1][1]
    below = [v for v in values if v < safety_threshold]

    level = classify_level(latest_cpk, safety_threshold, qualified_threshold)

    return {
        "safety_threshold": safety_threshold,
        "qualified_threshold": qualified_threshold,
        "count": count,
        "latest": {
            "cpk": round(latest_cpk, 3),
            "gap": round(latest_cpk - safety_threshold, 3),
            "calculated_at": str(latest_item.get("calculated_at") or ""),
        },
        "min_cpk": round(min(values), 3),
        "max_cpk": round(max(values), 3),
        "avg_cpk": round(sum(values) / count, 3),
        "points_below_safety": len(below),
        "below_ratio": round(len(below) / count, 4),
        "consecutive_below": _consecutive_below(items, safety_threshold),
        "trend": _trend_direction(items),
        "current_level": level,
        "current_level_label": LEVEL_LABELS.get(level, level),
    }
