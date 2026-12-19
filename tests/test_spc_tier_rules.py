# -*- coding: utf-8 -*-
"""
spc_tier_rules 黄灯/红灯两级预警规则单元测试
==============================================
验证 4 条新规则（rule_index 9-12）：

  9.  yellow_2sigma_2  连续2点超出同侧2σ    → warning
  10. yellow_trend_7   连续7点单调上升/下降 → warning
  11. red_3sigma_3     连续3点超出同侧3σ    → severe
  12. red_run_8        连续8点位于中心线同侧 → severe
"""
from __future__ import annotations

import pytest

from quality_control.spc_tier_rules import (
    TIER_RED,
    TIER_YELLOW,
    check_tier_rules,
    tier_of_alarm_type,
)

CL = 100.0
SIGMA = 1.0


def _types(hits):
    return [h["alarm_type"] for h in hits]


class TestTierRuleYellow2Sigma2:
    def test_two_points_above_2sigma(self):
        values = [100.0, 100.0, 100.0, 102.5, 102.4]
        hits = check_tier_rules(values, CL, SIGMA)
        assert _types(hits) == ["yellow_2sigma_2"]
        h = hits[0]
        assert h["tier"] == TIER_YELLOW
        assert h["severity"] == "warning"
        assert h["rule_index"] == 9

    def test_two_points_below_2sigma(self):
        values = [100.0, 100.0, 100.0, 97.5, 97.4]
        hits = check_tier_rules(values, CL, SIGMA)
        assert _types(hits) == ["yellow_2sigma_2"]

    def test_boundary_exactly_2sigma_no_hit(self):
        # 严格大于 cl+2σ 才命中
        values = [100.0, 100.0, 100.0, 102.0, 102.0]
        assert check_tier_rules(values, CL, SIGMA) == []

    def test_single_point_beyond_2sigma_no_hit(self):
        values = [100.0, 100.0, 100.0, 102.5, 101.0]
        assert check_tier_rules(values, CL, SIGMA) == []


class TestTierRuleYellowTrend7:
    def test_seven_monotonic_up(self):
        values = [100.0, 100.5, 101.0, 101.5, 102.0, 102.5, 103.0]
        hits = check_tier_rules(values, CL, SIGMA)
        assert "yellow_trend_7" in _types(hits)
        h = next(x for x in hits if x["alarm_type"] == "yellow_trend_7")
        assert h["rule_index"] == 10
        assert h["tier"] == TIER_YELLOW

    def test_seven_monotonic_down(self):
        values = [103.0, 102.5, 102.0, 101.5, 101.0, 100.5, 100.0]
        hits = check_tier_rules(values, CL, SIGMA)
        assert "yellow_trend_7" in _types(hits)

    def test_six_points_no_hit(self):
        values = [100.0, 100.5, 101.0, 101.5, 102.0, 102.5]
        assert "yellow_trend_7" not in _types(check_tier_rules(values, CL, SIGMA))

    def test_not_monotonic_no_hit(self):
        values = [100.0, 100.5, 101.0, 101.5, 101.0, 101.5, 102.0]
        assert "yellow_trend_7" not in _types(check_tier_rules(values, CL, SIGMA))


class TestTierRuleRed3Sigma3:
    def test_three_points_above_3sigma(self):
        values = [100.0, 100.0, 100.0, 100.0, 104.0, 103.5, 104.5]
        hits = check_tier_rules(values, CL, SIGMA)
        assert "red_3sigma_3" in _types(hits)
        h = next(x for x in hits if x["alarm_type"] == "red_3sigma_3")
        assert h["rule_index"] == 11
        assert h["tier"] == TIER_RED
        assert h["severity"] == "severe"

    def test_two_points_no_hit(self):
        values = [100.0, 100.0, 100.0, 100.0, 104.0, 103.5, 101.0]
        assert "red_3sigma_3" not in _types(check_tier_rules(values, CL, SIGMA))

    def test_boundary_exactly_3sigma_no_hit(self):
        values = [100.0, 100.0, 100.0, 100.0, 103.0, 103.0, 103.0]
        assert "red_3sigma_3" not in _types(check_tier_rules(values, CL, SIGMA))


class TestTierRuleRedRun8:
    def test_eight_points_same_side(self):
        values = [100.1] * 8
        hits = check_tier_rules(values, CL, SIGMA)
        assert _types(hits) == ["red_run_8"]
        h = hits[0]
        assert h["rule_index"] == 12
        assert h["tier"] == TIER_RED
        assert h["severity"] == "severe"

    def test_eight_points_below(self):
        values = [99.9] * 8
        hits = check_tier_rules(values, CL, SIGMA)
        assert _types(hits) == ["red_run_8"]

    def test_seven_points_no_hit(self):
        values = [100.1] * 7
        assert check_tier_rules(values, CL, SIGMA) == []

    def test_mixed_sides_no_hit(self):
        values = [100.1] * 7 + [99.9]
        assert "red_run_8" not in _types(check_tier_rules(values, CL, SIGMA))


class TestEdgeCases:
    def test_sigma_zero_returns_empty(self):
        assert check_tier_rules([100.0, 100.0], CL, 0.0) == []
        assert check_tier_rules([100.0, 100.0], CL, None) == []

    def test_single_point_returns_empty(self):
        assert check_tier_rules([100.0], CL, SIGMA) == []

    def test_empty_values_returns_empty(self):
        assert check_tier_rules([], CL, SIGMA) == []

    def test_tier_of_alarm_type(self):
        assert tier_of_alarm_type("yellow_2sigma_2") == TIER_YELLOW
        assert tier_of_alarm_type("yellow_trend_7") == TIER_YELLOW
        assert tier_of_alarm_type("red_3sigma_3") == TIER_RED
        assert tier_of_alarm_type("red_run_8") == TIER_RED
        # WE8 规则不属于两级
        assert tier_of_alarm_type("beyond_ucl") is None
        assert tier_of_alarm_type("run_9") is None
        assert tier_of_alarm_type("") is None
