# -*- coding: utf-8 -*-
"""
设备指标阈值告警 — 评估引擎 (L2 纯函数)
========================================
不连数据库、不读文件、不产生 IO。输入规则 dict + 当前值，输出评估结果。

两种模式：
  range  上下限：value > upper   → 上越界 above（dev = (value-upper)/base*100）
                 value < lower   → 下越界 below（dev = (lower-value)/base*100）
                 区间内          → normal（不理会波动）
  target 目标值：dev = |value-target|/base*100，双向偏离（above 表示高于目标）

分档规则（dev 为偏离百分比）：
  dev >= pct_severe → severe（30% 默认）
  dev >= pct_major  → major （20% 默认）
  dev >= pct_warning→ warning（10% 默认）
  其余              → normal

分母 base 取值优先级：
  1) rule.deviation_base（>0 时）
  2) 越界侧阈值绝对值（range）或 |target|（target）
  3) 均为 0/None → 无法计算偏离 → normal + note 说明

告警判定（should_notify）：
  仅等级升级（normal→warning→major→severe）且连续命中次数
  >= consecutive_required 时触发，天然满足"不设置就不理会"与去抖需求。
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

LEVEL_ORDER = {"normal": 0, "warning": 1, "major": 2, "severe": 3, "critical": 3}


def _resolve_base(deviation_base: Any, threshold_abs: Optional[float]) -> Optional[float]:
    """解析偏离百分比的分母。返回 None 表示无法计算。"""
    if deviation_base is not None:
        try:
            b = float(deviation_base)
            if b > 0:
                return b
        except (TypeError, ValueError):
            pass
    if threshold_abs is not None and threshold_abs > 0:
        return threshold_abs
    return None


def evaluate(rule: Dict[str, Any], value: float) -> Dict[str, Any]:
    """评估单个指标值。

    Args:
        rule:  规则 dict（至少含 mode / pct_warning / pct_major / pct_severe
               以及 upper_limit+lower_limit 或 target_value）
        value: 当前指标值

    Returns:
        {
            "level":        "normal"|"warning"|"major"|"severe",
            "deviation_pct": float,
            "breach_side":   "above"|"below"|None,
            "limit_value":   float|None,   # 越界侧阈值或目标值
            "note":          str|None,     # 无法评估时的说明
        }
    """
    try:
        value = float(value)
    except (TypeError, ValueError):
        return {
            "level": "normal", "deviation_pct": 0.0, "breach_side": None,
            "limit_value": None, "note": f"输入值非数值: {value!r}",
        }

    pct_warning = _to_float(rule.get("pct_warning"), 10.0)
    pct_major = _to_float(rule.get("pct_major"), 20.0)
    pct_severe = _to_float(rule.get("pct_severe"), 30.0)

    mode = rule.get("mode", "range")
    limit_value: Optional[float] = None
    breach_side: Optional[str] = None
    deviation: Optional[float] = None

    if mode == "target":
        target = rule.get("target_value")
        if target is None:
            return {
                "level": "normal", "deviation_pct": 0.0, "breach_side": None,
                "limit_value": None, "note": "target 模式缺少 target_value",
            }
        target = float(target)
        base = _resolve_base(rule.get("deviation_base"), abs(target))
        if base is None:
            return {
                "level": "normal", "deviation_pct": 0.0, "breach_side": None,
                "limit_value": target,
                "note": "偏离分母无效（阈值/目标为 0 且未配置 deviation_base）",
            }
        deviation = abs(value - target) / base * 100.0
        limit_value = target
        breach_side = "above" if value >= target else "below"
    else:  # range
        upper = _to_float(rule.get("upper_limit"), None)
        lower = _to_float(rule.get("lower_limit"), None)

        if upper is not None and value > upper:
            base = _resolve_base(rule.get("deviation_base"), abs(upper))
            if base is None:
                return {
                    "level": "normal", "deviation_pct": 0.0,
                    "breach_side": "above", "limit_value": upper,
                    "note": "偏离分母无效（阈值为 0 且未配置 deviation_base）",
                }
            deviation = (value - upper) / base * 100.0
            limit_value = upper
            breach_side = "above"
        elif lower is not None and value < lower:
            base = _resolve_base(rule.get("deviation_base"), abs(lower))
            if base is None:
                return {
                    "level": "normal", "deviation_pct": 0.0,
                    "breach_side": "below", "limit_value": lower,
                    "note": "偏离分母无效（阈值为 0 且未配置 deviation_base）",
                }
            deviation = (lower - value) / base * 100.0
            limit_value = lower
            breach_side = "below"
        else:
            return {
                "level": "normal", "deviation_pct": 0.0,
                "breach_side": None, "limit_value": None,
            }

    level = "normal"
    if deviation >= pct_severe:
        level = "severe"
    elif deviation >= pct_major:
        level = "major"
    elif deviation >= pct_warning:
        level = "warning"

    return {
        "level": level,
        "deviation_pct": round(deviation, 2),
        "breach_side": breach_side,
        "limit_value": limit_value,
    }


def should_notify(
    prev_level: str, new_level: str, streak: int, rule: Dict[str, Any]
) -> Tuple[bool, str]:
    """判定是否应触发通知。

    规则（streak 为累计连续越界轮数，由调用方维护）：
      - 恢复 normal / 等级回落 → 不通知（notify_on_recover 默认关闭）；
      - 等级升级且 streak >= consecutive_required → 通知；
      - 同等级持续越界：仅在 streak 首次达到 consecutive_required 时通知一次
        （支持 consecutive_required>1 的去抖延迟场景），其后去重；
      - 其余同等级持续 → 不通知（去重，避免刷屏）。

    Returns:
        (should_notify: bool, reason: str)
    """
    consecutive_required = max(int(rule.get("consecutive_required", 1) or 1), 1)
    prev_rank = LEVEL_ORDER.get(prev_level, 0)
    new_rank = LEVEL_ORDER.get(new_level, 0)

    if new_rank == 0:
        return False, "恢复 normal，不通知"
    if new_rank < prev_rank:
        return False, f"等级回落 ({prev_level}→{new_level})，不通知"
    if new_rank > prev_rank:
        if streak >= consecutive_required:
            return True, f"等级升级 ({prev_level}→{new_level})，连续命中 {streak} 次"
        return False, (
            f"等级升级 ({prev_level}→{new_level}) 但连续命中 "
            f"{streak}/{consecutive_required} 次，未达去抖要求"
        )
    # 同等级：首次达到去抖阈值时通知一次，其后去重
    if streak == consecutive_required:
        return True, f"连续命中 {streak} 次达到去抖阈值，等级 {new_level}"
    return False, f"同等级持续越界 ({new_level})，连续命中 {streak} 次，去重不通知"


def _to_float(v: Any, default: Optional[float]) -> Optional[float]:
    """安全转 float；None/非法值返回 default。"""
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default
