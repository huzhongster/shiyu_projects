#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""设备指标阈值告警 — 引擎评估边界、分档与通知去重单测。

覆盖：
  - range 模式上下越界边界（9.9/10/19.9/20/29.9/30% 分档）
  - target 模式双向偏离
  - 区间内/目标附近 → normal（"波动不理会"）
  - deviation_base 为 0/缺失 → normal + note（不除零崩溃）
  - consecutive_required 去抖（升级延迟 + 同等级首达阈值通知一次）
  - 等级升级 / 同等级去重 / 恢复回落 通知判定
"""

from __future__ import annotations

import os
import sys

import pytest

_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_MONITOR_SCRIPTS = os.path.join(_PROJECT_ROOT, "skills", "metric-threshold-monitor", "scripts")
for _p in (_PROJECT_ROOT, _MONITOR_SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from engine_metric_threshold import (  # noqa: E402
    LEVEL_ORDER,
    evaluate,
    should_notify,
)

# 默认分档 10/20/30，range 上限 100 下限 80
_RANGE_RULE = {
    "mode": "range",
    "upper_limit": 100.0,
    "lower_limit": 80.0,
    "pct_warning": 10,
    "pct_major": 20,
    "pct_severe": 30,
}


# ── range 模式分档边界（以上限 100 为基准） ──

@pytest.mark.parametrize("value,expected_level,expected_dev", [
    (109.9, "normal", 9.9),    # 偏离 9.9% < 10%
    (110.0, "warning", 10.0),  # ≥10% 边界
    (119.9, "warning", 19.9),  # < 20%
    (120.0, "major", 20.0),    # ≥20% 边界
    (129.9, "major", 29.9),    # < 30%
    (130.0, "severe", 30.0),   # ≥30% 边界
    (160.0, "severe", 60.0),
])
def test_range_above_boundaries(value, expected_level, expected_dev):
    result = evaluate(_RANGE_RULE, value)
    assert result["level"] == expected_level
    assert result["deviation_pct"] == expected_dev
    assert result["breach_side"] == "above"


@pytest.mark.parametrize("value,expected_level,expected_dev", [
    (70.0, "warning", 12.5),   # (80-70)/80 = 12.5% → warning
    (72.0, "warning", 10.0),   # (80-72)/80 = 10% 边界
    (64.0, "major", 20.0),     # (80-64)/80 = 20% 边界
    (56.0, "severe", 30.0),    # (80-56)/80 = 30% 边界
])
def test_range_below_boundaries(value, expected_level, expected_dev):
    result = evaluate(_RANGE_RULE, value)
    assert result["breach_side"] == "below"
    assert result["level"] == expected_level
    assert result["deviation_pct"] == expected_dev


def test_range_in_band_is_normal():
    """区间内波动一律不理会。"""
    for v in (80.0, 90.0, 99.9, 100.0):
        result = evaluate(_RANGE_RULE, v)
        assert result["level"] == "normal"
        assert result["breach_side"] is None


def test_range_single_bound_only_upper():
    rule = {"mode": "range", "upper_limit": 100.0,
            "pct_warning": 10, "pct_major": 20, "pct_severe": 30}
    assert evaluate(rule, 110.0)["level"] == "warning"
    # 无下限：低于 100 也视为 normal
    assert evaluate(rule, 50.0)["level"] == "normal"


# ── target 模式双向偏离 ──

_TARGET_RULE = {
    "mode": "target",
    "target_value": 100.0,
    "pct_warning": 10,
    "pct_major": 20,
    "pct_severe": 30,
}


@pytest.mark.parametrize("value,expected_level,expected_dev,expected_side", [
    (100.0, "normal", 0.0, "above"),
    (109.9, "normal", 9.9, "above"),
    (110.0, "warning", 10.0, "above"),
    (120.0, "major", 20.0, "above"),
    (130.0, "severe", 30.0, "above"),
    (90.0, "warning", 10.0, "below"),
    (80.0, "major", 20.0, "below"),
    (70.0, "severe", 30.0, "below"),
])
def test_target_bidirectional(value, expected_level, expected_dev, expected_side):
    result = evaluate(_TARGET_RULE, value)
    assert result["level"] == expected_level
    assert result["deviation_pct"] == expected_dev
    assert result["breach_side"] == expected_side
    assert result["limit_value"] == 100.0


def test_target_with_deviation_base_override():
    rule = {"mode": "target", "target_value": 100.0, "deviation_base": 200.0,
            "pct_warning": 10, "pct_major": 20, "pct_severe": 30}
    # 偏离 = |120-100|/200 = 10% → warning
    assert evaluate(rule, 120.0)["level"] == "warning"


# ── 分母为 0 / 缺失 → 不除零崩溃，返回 normal + note ──

def test_range_zero_threshold_no_base():
    rule = {"mode": "range", "upper_limit": 0.0,
            "pct_warning": 10, "pct_major": 20, "pct_severe": 30}
    result = evaluate(rule, 5.0)
    assert result["level"] == "normal"
    assert result.get("note")


def test_target_zero_target_no_base():
    rule = {"mode": "target", "target_value": 0.0,
            "pct_warning": 10, "pct_major": 20, "pct_severe": 30}
    result = evaluate(rule, 5.0)
    assert result["level"] == "normal"
    assert result.get("note")


def test_range_zero_threshold_with_base():
    rule = {"mode": "range", "upper_limit": 0.0, "deviation_base": 10.0,
            "pct_warning": 10, "pct_major": 20, "pct_severe": 30}
    # 偏离 = (5-0)/10 = 50% → severe
    result = evaluate(rule, 5.0)
    assert result["level"] == "severe"
    assert result["deviation_pct"] == 50.0


def test_invalid_value():
    result = evaluate(_RANGE_RULE, "abc")
    assert result["level"] == "normal"
    assert result.get("note")


def test_target_missing_target():
    result = evaluate({"mode": "target", "pct_warning": 10,
                       "pct_major": 20, "pct_severe": 30}, 5.0)
    assert result["level"] == "normal"
    assert result.get("note")


# ── 通知判定：升级 / 去抖 / 去重 / 恢复 ──

_RULE_DEBOUNCE = {"consecutive_required": 1}


def test_escalation_notifies():
    should, reason = should_notify("normal", "warning", 1, _RULE_DEBOUNCE)
    assert should
    assert "升级" in reason


def test_escalation_chain_all_levels():
    for prev, new in [("normal", "warning"), ("warning", "major"), ("major", "severe")]:
        should, _ = should_notify(prev, new, 1, _RULE_DEBOUNCE)
        assert should, f"{prev}→{new} 应通知"


def test_same_level_dedup():
    """同等级持续越界不重复通知（consecutive_required=1 时 streak>1 去重）。"""
    should, reason = should_notify("warning", "warning", 3, _RULE_DEBOUNCE)
    assert not should
    assert "去重" in reason


def test_recovery_not_notify():
    should, reason = should_notify("warning", "normal", 0, _RULE_DEBOUNCE)
    assert not should
    assert "恢复" in reason


def test_deescalation_not_notify():
    should, _ = should_notify("severe", "warning", 10, _RULE_DEBOUNCE)
    assert not should


def test_debounce_delays_escalation():
    """consecutive_required=2：升级首轮不通知，次轮才通知。"""
    rule = {"consecutive_required": 2}
    assert not should_notify("normal", "warning", 1, rule)[0]
    assert should_notify("normal", "warning", 2, rule)[0]


def test_debounce_same_level_first_threshold_hit():
    """consecutive_required=3：同等级持续 3 轮后首次达到阈值才通知一次。"""
    rule = {"consecutive_required": 3}
    # 第1轮 normal→warning streak=1：不通知（升级但未达去抖）
    assert not should_notify("normal", "warning", 1, rule)[0]
    # 第2轮 warning→warning streak=2：不通知
    assert not should_notify("warning", "warning", 2, rule)[0]
    # 第3轮 warning→warning streak=3：达到阈值，通知一次
    assert should_notify("warning", "warning", 3, rule)[0]
    # 第4轮同等级 streak=4：去重不通知
    assert not should_notify("warning", "warning", 4, rule)[0]


def test_level_order_ranks():
    assert LEVEL_ORDER == {"normal": 0, "warning": 1, "major": 2, "severe": 3, "critical": 3}
