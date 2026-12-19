# -*- coding: utf-8 -*-
"""
gap_analysis 模块单元测试
=========================
覆盖：
  1. classify_level     — 分级边界（1.67 / 1.33 / 空值）
  2. compute_gap        — 正/负/边界/空值
  3. compute_gap_summary — 空数据、基础统计、低于阈值占比、
                           连续低于次数、趋势方向
  4. 与 quality_repo 阈值常量一致性（LEVEL_EXCELLENT / LEVEL_QUALIFIED）

纯函数测试，无需数据库。
"""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from quality_control.gap_analysis import (  # noqa: E402
    DEFAULT_QUALIFIED_THRESHOLD,
    DEFAULT_SAFETY_THRESHOLD,
    classify_level,
    compute_gap,
    compute_gap_summary,
)


# ──────────────────────────────────────────────
# classify_level
# ──────────────────────────────────────────────
class TestClassifyLevel:
    def test_excellent_above_167(self):
        assert classify_level(1.67) == "excellent"
        assert classify_level(1.71) == "excellent"
        assert classify_level(2.0) == "excellent"

    def test_qualified_between_133_and_167(self):
        assert classify_level(1.33) == "qualified"
        assert classify_level(1.50) == "qualified"
        assert classify_level(1.66) == "qualified"

    def test_unqualified_below_133(self):
        assert classify_level(1.32) == "unqualified"
        assert classify_level(0.9) == "unqualified"

    def test_unknown_for_none(self):
        assert classify_level(None) == "unknown"

    def test_unknown_for_non_numeric(self):
        assert classify_level("abc") == "unknown"

    def test_custom_thresholds(self):
        # 自定义安全件阈值 2.0
        assert classify_level(1.8, safety_threshold=2.0) == "qualified"
        assert classify_level(2.0, safety_threshold=2.0) == "excellent"


# ──────────────────────────────────────────────
# compute_gap
# ──────────────────────────────────────────────
class TestComputeGap:
    def test_positive_gap(self):
        assert compute_gap(1.83) == 0.16

    def test_negative_gap(self):
        assert compute_gap(1.52) == -0.15

    def test_zero_gap_at_threshold(self):
        assert compute_gap(1.67) == 0.0

    def test_none_for_missing(self):
        assert compute_gap(None) is None

    def test_none_for_non_numeric(self):
        assert compute_gap("abc") is None

    def test_rounding_precision(self):
        assert compute_gap(1.6784, ndigits=2) == 0.01


# ──────────────────────────────────────────────
# compute_gap_summary
# ──────────────────────────────────────────────
def _mk_item(cpk, ts="2026-07-01 03:00:00", level=None):
    return {
        "id": 1,
        "device_id": "FS02",
        "metric_field": "weld_current",
        "cpk_value": cpk,
        "capability_level": level or ("unknown" if cpk is None else "excellent"),
        "calculated_at": ts,
    }


class TestComputeGapSummary:
    def test_empty_items(self):
        s = compute_gap_summary([])
        assert s["count"] == 0
        assert s["latest"] is None
        assert s["min_cpk"] is None
        assert s["trend"] == "insufficient"
        assert s["current_level"] == "unknown"
        assert s["safety_threshold"] == 1.67

    def test_basic_statistics(self):
        items = [_mk_item(1.40, "2026-07-01 03:00:00"),
                 _mk_item(1.55, "2026-07-02 03:00:00"),
                 _mk_item(1.80, "2026-07-03 03:00:00")]
        s = compute_gap_summary(items)
        assert s["count"] == 3
        assert s["min_cpk"] == 1.4
        assert s["max_cpk"] == 1.8
        assert s["avg_cpk"] == pytest.approx(1.583, abs=0.001)
        assert s["latest"]["cpk"] == 1.8
        assert s["latest"]["gap"] == 0.13
        assert s["current_level"] == "excellent"

    def test_points_below_safety(self):
        items = [_mk_item(1.20, "2026-07-01 03:00:00"),
                 _mk_item(1.60, "2026-07-02 03:00:00"),
                 _mk_item(1.80, "2026-07-03 03:00:00")]
        s = compute_gap_summary(items)
        assert s["points_below_safety"] == 2   # 1.20 / 1.60 < 1.67
        assert s["below_ratio"] == pytest.approx(2 / 3, abs=0.001)

    def test_consecutive_below_from_latest(self):
        # 最新连续 2 点低于 1.67，之前达标
        items = [_mk_item(1.80, "2026-07-01 03:00:00"),
                 _mk_item(1.60, "2026-07-02 03:00:00"),
                 _mk_item(1.55, "2026-07-03 03:00:00")]
        s = compute_gap_summary(items)
        assert s["consecutive_below"] == 2

    def test_consecutive_below_zero_when_latest_ok(self):
        items = [_mk_item(1.50, "2026-07-01 03:00:00"),
                 _mk_item(1.70, "2026-07-02 03:00:00")]
        s = compute_gap_summary(items)
        assert s["consecutive_below"] == 0

    def test_trend_up(self):
        items = [_mk_item(1.50, "2026-07-01 03:00:00"),
                 _mk_item(1.62, "2026-07-02 03:00:00"),
                 _mk_item(1.71, "2026-07-03 03:00:00")]
        assert compute_gap_summary(items)["trend"] == "up"

    def test_trend_down(self):
        items = [_mk_item(1.75, "2026-07-01 03:00:00"),
                 _mk_item(1.66, "2026-07-02 03:00:00"),
                 _mk_item(1.58, "2026-07-03 03:00:00")]
        assert compute_gap_summary(items)["trend"] == "down"

    def test_trend_flat(self):
        items = [_mk_item(1.60, "2026-07-01 03:00:00"),
                 _mk_item(1.60, "2026-07-02 03:00:00")]
        assert compute_gap_summary(items)["trend"] == "flat"

    def test_trend_insufficient_single_point(self):
        assert compute_gap_summary([_mk_item(1.60)])["trend"] == "insufficient"

    def test_skips_null_cpk_in_stats(self):
        items = [_mk_item(None, "2026-07-01 03:00:00"),
                 _mk_item(1.60, "2026-07-02 03:00:00"),
                 _mk_item(1.80, "2026-07-03 03:00:00")]
        s = compute_gap_summary(items)
        assert s["count"] == 2
        assert s["min_cpk"] == 1.6


# ──────────────────────────────────────────────
# 阈值常量一致性
# ──────────────────────────────────────────────
class TestThresholdConsistency:
    def test_matches_repo_constants(self):
        from quality_control import quality_repo
        assert DEFAULT_SAFETY_THRESHOLD == quality_repo.LEVEL_EXCELLENT
        assert DEFAULT_QUALIFIED_THRESHOLD == quality_repo.LEVEL_QUALIFIED
