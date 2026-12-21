# -*- coding: utf-8 -*-
"""tests/test_health_score.py —— health-v1 可解释评分模型。"""
from __future__ import annotations

from datetime import date

import pytest

import jac_health_score as H


def test_weights_sum_to_one_and_bands():
    assert sum(H.WEIGHTS.values()) == pytest.approx(1.0)
    assert H.band_of(85) == "normal"
    assert H.band_of(84.9) == "watch"
    assert H.band_of(70) == "watch"
    assert H.band_of(69.9) == "warning"
    assert H.band_of(55) == "warning"
    assert H.band_of(54.9) == "fault"
    assert H.band_of(None) == "unknown"


def test_margin_boundaries():
    assert H.margin_score_from_ratio(0.4)[0] == 100
    assert H.margin_score_from_ratio(0.0)[0] == 100
    assert H.margin_score_from_ratio(1.0)[0] == pytest.approx(57.14, abs=0.02)
    assert H.margin_score_from_ratio(1.8)[0] == 0
    assert H.margin_score_from_ratio(None)[0] == H.TREND_NEUTRAL_SCORE


def test_trend_score_flat_rising_and_insufficient():
    score, slope, n, status = H.trend_score_from_series([0.6, 0.6, 0.6])
    assert (score, slope, n, status) == (100, 0, 3, "flat_or_improving")
    score, slope, n, status = H.trend_score_from_series([0.6, 0.603, 0.606])
    assert score < 100 and slope > 0 and status == "rising"
    score, slope, n, status = H.trend_score_from_series([0.6])
    assert score == H.TREND_NEUTRAL_SCORE and status == "insufficient"


def test_window_states():
    asof = date(2026, 11, 12)
    assert H.window_state("暂不预警", asof)[0] == "none"
    assert H.window_state("已处置(11-05 清叶轮)", asof)[0] == "resolved"
    assert H.window_state("2026-11-13 ~ 11-19", asof)[0] == "predictive"
    assert H.window_state("2026-11-01 ~ 11-08", asof)[0] == "active"
    assert H.window_state("2026-11-01 ~ 11-08", date(2026, 11, 7))[0] == "active"
    assert H.window_state("下周三", asof)[0] == "unknown"
    assert H.window_score_from_state("active") == 60
    assert H.window_score_from_state("predictive") == 80


def test_score_is_weighted_sum_and_breakdown_consistent():
    result = H.score_snapshot(
        current=78, threshold=75,
        ratio_history=[0.82, 0.85, 0.9, 0.96, 1.02, 1.04],
        failure_window="2026-11-13 ~ 11-19",
        asof=date(2026, 11, 12),
    )
    calc = (
        result["margin"]["score"] * H.WEIGHTS["margin"]
        + result["trend"]["score"] * H.WEIGHTS["trend"]
        + result["window"]["score"] * H.WEIGHTS["window"]
    )
    assert result["total"] == pytest.approx(calc, abs=0.05)
    assert result["version"] == H.MODEL_VERSION
    assert result["window"]["state"] == "predictive"
    assert result["band"] in ("watch", "warning", "fault")
    assert 0 <= result["total"] <= 100


def test_eaU102_like_story_lands_in_warning_band():
    # 与当前演示数据同量级：78/75、缓慢上升、预测窗口
    result = H.score_snapshot(
        current=78, threshold=75,
        ratio_history=[0.99, 0.993, 0.996, 0.999, 1.002, 1.005, 1.008, 1.011, 1.014, 1.017, 1.02, 1.023, 1.026, 1.04],
        failure_window="2026-11-13 ~ 11-19",
        asof=date(2026, 11, 12),
    )
    assert 50 <= result["total"] < 70
    assert result["band"] in ("warning", "fault")
