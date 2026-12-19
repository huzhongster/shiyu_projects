# -*- coding: utf-8 -*-
"""
SPC 两级预警规则引擎 (L2)
==========================
实现面向座椅骨架安全件的「黄灯 / 红灯」两级业务预警，与西部电气 8 判异准则
（spc_rule_engine._check_rules）并存：

  黄灯（警报，通知工艺员关注）：
    9. 连续 2 点超出同侧 2σ   (yellow_2sigma_2)  → warning
   10. 连续 7 点单调上升/下降 (yellow_trend_7)   → warning
  红灯（行动，立即停机排查 / 启动 CAPA）：
   11. 连续 3 点超出同侧 3σ   (red_3sigma_3)     → severe
   12. 连续 8 点位于中心线同侧 (red_run_8)        → severe

与 WE8 的差异：
  - WE8 更细粒度（run_9 / trend_6 / zone_a_2of3 ...），用于后台完整判异；
  - 本模块为业务分级视图：黄=提前预警（2σ 级），红=必须行动（3σ 级）。
  二者可同时命中，由调用方合并。

rule_index 从 9 开始，避免与 WE8 的 1-8 冲突。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# ── 层级常量 ──
TIER_YELLOW = "yellow"
TIER_RED = "red"

# 层级 → 严重度映射（与 spc_alarm_events.severity 兼容）
TIER_SEVERITY: Dict[str, str] = {
    TIER_YELLOW: "warning",
    TIER_RED: "severe",
}

TIER_LABELS: Dict[str, str] = {
    TIER_YELLOW: "黄灯",
    TIER_RED: "红灯",
}

# 判异规则描述
TIER_RULE_DESCRIPTIONS: Dict[str, str] = {
    "yellow_2sigma_2": "连续2点超出同侧2σ（黄灯预警）",
    "yellow_trend_7": "连续7点单调上升或下降（黄灯预警）",
    "red_3sigma_3": "连续3点超出同侧3σ（红灯行动）",
    "red_run_8": "连续8点位于中心线同侧（红灯行动）",
}

# rule_index → 规则信息
TIER_RULES: Dict[str, Dict[str, Any]] = {
    "yellow_2sigma_2": {"rule_index": 9, "tier": TIER_YELLOW},
    "yellow_trend_7": {"rule_index": 10, "tier": TIER_YELLOW},
    "red_3sigma_3": {"rule_index": 11, "tier": TIER_RED},
    "red_run_8": {"rule_index": 12, "tier": TIER_RED},
}


def tier_of_alarm_type(alarm_type: str) -> Optional[str]:
    """由 alarm_type 派生业务层级；非两级规则返回 None（归为 we8）。"""
    if alarm_type in TIER_RULES:
        return TIER_RULES[alarm_type]["tier"]
    return None


def check_tier_rules(
    values: List[float], cl: float, sigma: float
) -> List[Dict[str, Any]]:
    """对样本序列执行黄灯/红灯两级判异，返回命中规则列表（最新优先）。

    Args:
        values: 时间正序样本序列
        cl: 中心线
        sigma: 过程标准差 σ（须为正值）

    Returns:
        [{"rule_index": int, "alarm_type": str, "tier": "yellow"|"red",
          "severity": str, "actual_value": float, "limit_value": float|None,
          "detail": str}, ...]

    注：sigma 由调用方传入（如 (UCL-CL)/3）。sigma<=0 时无法判定，返回空列表。
    """
    hits: List[Dict[str, Any]] = []
    n = len(values)
    if n < 2 or sigma is None or sigma <= 0:
        return hits

    latest = values[-1]

    def _make(alarm_type: str, actual: float, limit: Optional[float]) -> Dict[str, Any]:
        meta = TIER_RULES[alarm_type]
        return {
            "rule_index": meta["rule_index"],
            "alarm_type": alarm_type,
            "tier": meta["tier"],
            "severity": TIER_SEVERITY[meta["tier"]],
            "actual_value": actual,
            "limit_value": limit,
            "detail": TIER_RULE_DESCRIPTIONS[alarm_type],
        }

    # ── 规则 9: 连续 2 点超出同侧 2σ（黄灯）──
    if n >= 2:
        tail = values[-2:]
        above = all(v > cl + 2 * sigma for v in tail)
        below = all(v < cl - 2 * sigma for v in tail)
        if above or below:
            hits.append(_make(
                "yellow_2sigma_2", latest, cl + (2 * sigma if above else -2 * sigma)
            ))

    # ── 规则 10: 连续 7 点单调上升/下降（黄灯）──
    if n >= 7:
        tail = values[-7:]
        if all(tail[i] > tail[i - 1] for i in range(1, 7)):
            hits.append(_make("yellow_trend_7", latest, None))
        elif all(tail[i] < tail[i - 1] for i in range(1, 7)):
            hits.append(_make("yellow_trend_7", latest, None))

    # ── 规则 11: 连续 3 点超出同侧 3σ（红灯）──
    if n >= 3:
        tail = values[-3:]
        above = all(v > cl + 3 * sigma for v in tail)
        below = all(v < cl - 3 * sigma for v in tail)
        if above or below:
            hits.append(_make(
                "red_3sigma_3", latest, cl + (3 * sigma if above else -3 * sigma)
            ))

    # ── 规则 12: 连续 8 点位于中心线同侧（红灯）──
    if n >= 8:
        tail = values[-8:]
        above_count = sum(1 for v in tail if v > cl)
        below_count = sum(1 for v in tail if v < cl)
        if above_count >= 8 or below_count >= 8:
            hits.append(_make("red_run_8", latest, cl))

    return hits
