# -*- coding: utf-8 -*-
"""SPC 两级预警规则引擎（黄灯 / 红灯）。

与 Western Electric 8 判异准则（:mod:`quality_control.spc_rule_engine`）**并存**：

  黄灯（警报，通知工艺员关注）
    9. 连续 2 点超出同侧 2σ    (``yellow_2sigma_2``) → warning
   10. 连续 7 点单调上升/下降  (``yellow_trend_7``)   → warning
  红灯（行动，立即停机排查 / 启动 CAPA）
   11. 连续 3 点超出同侧 3σ    (``red_3sigma_3``)     → severe
   12. 连续 8 点位于中心线同侧 (``red_run_8``)        → severe

``rule_index`` 从 9 开始，避免与 WE1–WE8 的 1–8 冲突。

⚠ 长城压铸与源项目（座椅骨架）的关键差异：**自相关**
----------------------------------------------------
源项目按独立同分布（IID）假设直接开满 4 条。长城压铸机是**连续节拍过程**，
点位存在强自相关（实测 2026-08-01，lag-1）：

    PW_T_CYC 0.961 / AT_P_NACC_A1 0.979 / PW_L_B 0.800 / PW_V_CF 0.713 / PW_T_SUM 0.659

在强自相关序列上，"连续 7 点单调"、"连续 8 点同侧"、"连续 2 点出 2σ" 几乎
是**必然事件**——不是工艺异常，而是相邻样本高度相关导致的假阳性。所以：

* :data:`DEFAULT_ENABLED` 只开 ``red_3sigma_3``（3σ 级、需要 3 点连续，即便在
  强自相关下也是小概率，且严重度足够高，误报代价可接受）；
* 另外三条需要现场工艺/质量工程师在 ``conf/cc_thresholds.json`` →
  ``spc.tier_rules.enabled`` 里**显式**开启，开启即表示接受其误报率；
* 调用方也可通过 ``check_tier_rules(..., enabled=[...])`` 逐次覆盖。

这样做的目的不是"少报"，而是**不接受未加说明的误报**——误报比漏报更容易让
现场放弃使用系统。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

# ── 层级常量 ──
TIER_YELLOW = "yellow"
TIER_RED = "red"

#: 层级 → 严重度映射（与 ``cc_spc_alarm_events.severity`` 兼容）
TIER_SEVERITY: Dict[str, str] = {
    TIER_YELLOW: "warning",
    TIER_RED: "severe",
}

TIER_LABELS: Dict[str, str] = {
    TIER_YELLOW: "黄灯",
    TIER_RED: "红灯",
}

#: 判异规则描述
TIER_RULE_DESCRIPTIONS: Dict[str, str] = {
    "yellow_2sigma_2": "连续2点超出同侧2σ（黄灯预警）",
    "yellow_trend_7": "连续7点单调上升或下降（黄灯预警）",
    "red_3sigma_3": "连续3点超出同侧3σ（红灯行动）",
    "red_run_8": "连续8点位于中心线同侧（红灯行动）",
}

#: alarm_type → 规则信息
TIER_RULES: Dict[str, Dict[str, Any]] = {
    "yellow_2sigma_2": {"rule_index": 9, "tier": TIER_YELLOW},
    "yellow_trend_7": {"rule_index": 10, "tier": TIER_YELLOW},
    "red_3sigma_3": {"rule_index": 11, "tier": TIER_RED},
    "red_run_8": {"rule_index": 12, "tier": TIER_RED},
}

#: 默认启用的规则。详见模块 docstring 的自相关说明。
DEFAULT_ENABLED: tuple = ("red_3sigma_3",)

#: 全部规则名（时间顺序无关，供接口枚举）
ALL_RULES: tuple = tuple(TIER_RULES)


def enabled_rules() -> List[str]:
    """从 ``conf/cc_thresholds.json`` → ``spc.tier_rules.enabled`` 读取启用列表。

    配置缺失 / 类型不对 / 含未知规则名时回落到 :data:`DEFAULT_ENABLED`，
    绝不因为配置写错而让判异静默失效或抛异常。
    """
    try:
        from cc_dict import threshold

        raw = threshold("spc.tier_rules.enabled", None)
    except Exception:  # noqa: BLE001 —— 技能层不可用时用模块默认
        return list(DEFAULT_ENABLED)
    if not isinstance(raw, (list, tuple)):
        return list(DEFAULT_ENABLED)
    valid = [str(r) for r in raw if str(r) in TIER_RULES]
    return valid


def tier_of_alarm_type(alarm_type: str) -> Optional[str]:
    """由 ``alarm_type`` 派生业务层级；非两级规则返回 None（归为 WE1–8）。"""
    meta = TIER_RULES.get(str(alarm_type or ""))
    return meta["tier"] if meta else None


def rule_index_of(alarm_type: str) -> Optional[int]:
    """``alarm_type`` → ``rule_index``（9–12）。"""
    meta = TIER_RULES.get(str(alarm_type or ""))
    return meta["rule_index"] if meta else None


def check_tier_rules(values: List[float], cl: float, sigma: float,
                     *, enabled: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """对样本序列执行黄灯/红灯两级判异，返回命中规则列表（最新优先）。

    Args:
        values: 时间正序样本序列
        cl: 中心线
        sigma: 过程标准差 σ（须为正值）
        enabled: 本次启用哪些规则；``None`` 表示读配置（见 :func:`enabled_rules`）

    Returns:
        ``[{"rule_index", "alarm_type", "tier", "tier_label", "severity",
        "actual_value", "limit_value", "detail", "hit_count"}, ...]``

    ``sigma <= 0``（零方差点位）时无法判定，返回空列表 —— 这不是错误。
    """
    hits: List[Dict[str, Any]] = []
    n = len(values)
    if n < 2 or sigma is None or sigma <= 0:
        return hits

    active = set(enabled_rules() if enabled is None else enabled)
    if not active:
        return hits

    latest = values[-1]

    def _make(alarm_type: str, actual: float, limit: Optional[float],
              hit_count: int = 1) -> Dict[str, Any]:
        meta = TIER_RULES[alarm_type]
        return {
            "rule_index": meta["rule_index"],
            "alarm_type": alarm_type,
            "tier": meta["tier"],
            "tier_label": TIER_LABELS[meta["tier"]],
            "severity": TIER_SEVERITY[meta["tier"]],
            "actual_value": actual,
            "limit_value": limit,
            "detail": TIER_RULE_DESCRIPTIONS[alarm_type],
            "hit_count": hit_count,
        }

    # ── 规则 9: 连续 2 点超出同侧 2σ（黄灯）──
    if "yellow_2sigma_2" in active and n >= 2:
        tail = values[-2:]
        above = all(v > cl + 2 * sigma for v in tail)
        below = all(v < cl - 2 * sigma for v in tail)
        if above or below:
            hits.append(_make(
                "yellow_2sigma_2", latest,
                cl + (2 * sigma if above else -2 * sigma), 2,
            ))

    # ── 规则 10: 连续 7 点单调上升/下降（黄灯）──
    if "yellow_trend_7" in active and n >= 7:
        tail = values[-7:]
        if all(tail[i] > tail[i - 1] for i in range(1, 7)):
            hits.append(_make("yellow_trend_7", latest, None, 7))
        elif all(tail[i] < tail[i - 1] for i in range(1, 7)):
            hits.append(_make("yellow_trend_7", latest, None, 7))

    # ── 规则 11: 连续 3 点超出同侧 3σ（红灯）──
    if "red_3sigma_3" in active and n >= 3:
        tail = values[-3:]
        above = all(v > cl + 3 * sigma for v in tail)
        below = all(v < cl - 3 * sigma for v in tail)
        if above or below:
            hits.append(_make(
                "red_3sigma_3", latest,
                cl + (3 * sigma if above else -3 * sigma), 3,
            ))

    # ── 规则 12: 连续 8 点位于中心线同侧（红灯）──
    if "red_run_8" in active and n >= 8:
        tail = values[-8:]
        above_count = sum(1 for v in tail if v > cl)
        below_count = sum(1 for v in tail if v < cl)
        if above_count >= 8 or below_count >= 8:
            hits.append(_make("red_run_8", latest, cl, 8))

    return hits


__all__ = [
    "TIER_YELLOW", "TIER_RED", "TIER_SEVERITY", "TIER_LABELS",
    "TIER_RULE_DESCRIPTIONS", "TIER_RULES", "ALL_RULES", "DEFAULT_ENABLED",
    "enabled_rules", "tier_of_alarm_type", "rule_index_of", "check_tier_rules",
]
