# -*- coding: utf-8 -*-
"""看板纯函数的边界测试（不连库，毫秒级）。

这些函数决定看板上每一个数字。它们最容易在**分母为 0**、**跨天**、**跨班**
这些边界上悄悄给出一个"看起来正常"的错数，所以逐个写死预期值。
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from services import dashboard_service as d


# --------------------------------------------------------------------------- pct
@pytest.mark.parametrize(
    ("part", "whole", "expected"),
    [
        (1, 3, 33.3),
        (1, 8, 12.5),
        (0, 10, 0.0),
        (10, 10, 100.0),
        (Decimal("3"), Decimal("4"), 75.0),
    ],
)
def test_pct_normal(part, whole, expected) -> None:
    assert d.pct(part, whole) == expected


@pytest.mark.parametrize(
    ("part", "whole"),
    [(1, 0), (0, 0), (None, 5), (5, None), ("x", 5), (5, "x")],
)
def test_pct_returns_none_when_undefined(part, whole) -> None:
    """算不出来必须是 None —— 前端据此显示「—」，而不是显示 0% 误导排产。"""
    assert d.pct(part, whole) is None


# -------------------------------------------------------------------------- uph
def test_uph_uses_first_to_last_span() -> None:
    first = dt.datetime(2026, 11, 20, 8, 0)
    last = dt.datetime(2026, 11, 20, 10, 0)  # 120 分钟
    assert d.uph(120, first, last) == 60.0


def test_uph_tolerates_naive_and_short_spans() -> None:
    first = dt.datetime(2026, 11, 20, 8, 0)
    assert d.uph(1, first, dt.datetime(2026, 11, 20, 8, 30)) == 2.0


@pytest.mark.parametrize(
    ("packs", "first", "last"),
    [
        (0, dt.datetime(2026, 11, 20), dt.datetime(2026, 11, 21)),
        (10, None, dt.datetime(2026, 11, 21)),
        (10, dt.datetime(2026, 11, 20), None),
        (10, "2026-11-20 08:00:00", "2026-11-20 10:00:00"),  # 字符串不算时间
        (10, dt.datetime(2026, 11, 20, 10), dt.datetime(2026, 11, 20, 10)),  # 零跨度
        (10, dt.datetime(2026, 11, 20, 10), dt.datetime(2026, 11, 20, 9)),
    ],
)
def test_uph_is_none_when_unknowable(packs, first, last) -> None:
    assert d.uph(packs, first, last) is None


# ------------------------------------------------------------------------ delta
def test_delta_reports_diff_and_ratio() -> None:
    assert d.delta(166, 175) == {"diff": -9.0, "ratio": -5.1}


def test_delta_from_zero_keeps_diff_but_drops_ratio() -> None:
    """上期为 0 时环比是无穷大，不能编成 +100%，只给 diff。"""
    assert d.delta(5, 0) == {"diff": 5.0, "ratio": None}


@pytest.mark.parametrize(("current", "previous"), [(None, 1), (1, None), (None, None)])
def test_delta_is_none_without_both_sides(current, previous) -> None:
    assert d.delta(current, previous) is None


def test_delta_handles_strings_by_failing_softly() -> None:
    assert d.delta("abc", 1) is None


# --------------------------------------------------------------------- bucket_of
@pytest.mark.parametrize(
    ("minutes", "expected"),
    [
        (0, "0-2h"),
        (119, "0-2h"),
        (120, "2-8h"),
        (479, "2-8h"),
        (480, "8-24h"),
        (1439, "8-24h"),
        (1440, "over24h"),
        (99999, "over24h"),
        (None, "unknown"),
        ("abc", "unknown"),
        (Decimal("60"), "0-2h"),
    ],
)
def test_bucket_of_boundaries(minutes, expected) -> None:
    assert d.bucket_of(minutes) == expected


# ------------------------------------------------------------------- shift_slots
def test_shift_slots_single_full_shift() -> None:
    start = dt.datetime(2026, 11, 20, 8, 0)
    end = dt.datetime(2026, 11, 20, 20, 0)
    assert d.shift_slots(start, end) == 48  # 12h / 15min


def test_shift_slots_ignores_night_hours() -> None:
    """00:00 → 04:40 全在班外，不该给活跃率凑分母。"""
    start = dt.datetime(2026, 11, 25, 0, 0)
    end = dt.datetime(2026, 11, 25, 4, 40)
    assert d.shift_slots(start, end) == 0


def test_shift_slots_accumulates_across_days() -> None:
    start = dt.datetime(2026, 11, 19, 0, 0)
    end = dt.datetime(2026, 11, 25, 4, 40)
    # 19~24 共 6 个完整班次 × 48 槽；25 日 00:00-04:40 在班外。
    assert d.shift_slots(start, end) == 6 * 48


def test_shift_slots_partial_day_and_zero_length() -> None:
    start = dt.datetime(2026, 11, 20, 9, 7)
    assert d.shift_slots(start, dt.datetime(2026, 11, 20, 10, 7)) == 4
    assert d.shift_slots(start, start) == 0
    assert d.shift_slots(start, start - dt.timedelta(hours=1)) == 0


# --------------------------------------------------------------- normalize_days
@pytest.mark.parametrize(("value", "expected"), [(1, 1), (7, 7), (30, 30), ("7", 7)])
def test_normalize_days_accepts_supported_windows(value, expected) -> None:
    assert d.normalize_days(value) == expected


@pytest.mark.parametrize("value", [0, 3, 29, -1, 999, None, "abc", 7.5])
def test_normalize_days_falls_back_to_default(value) -> None:
    assert d.normalize_days(value) == d.DEFAULT_DAYS


# ------------------------------------------------------------------ _time_bounds
def test_time_bounds_of_today_are_calendar_day() -> None:
    start, end = d._time_bounds(1)
    assert "GETDATE()" in end
    assert "CAST(GETDATE() AS date)" in start


def test_time_bounds_of_previous_window_shift_back() -> None:
    start, end = d._time_bounds(7, previous=True)
    assert "GETDATE()" in end
    assert "7" in end  # 上一窗的终点 = 今天往前推 7 天


def test_time_bounds_differ_between_windows() -> None:
    assert d._time_bounds(7) != d._time_bounds(30)
    assert d._time_bounds(7) != d._time_bounds(1)


# -------------------------------------------------------------- _round / _tone
def test_round_tolerates_none_and_decimal() -> None:
    assert d._round(None) is None
    assert d._round(Decimal("1.234"), 1) == 1.2
    assert d._round("abc") is None


def test_tone_thresholds() -> None:
    """``_tone`` 只回三种串：``''``（无意见）/ ``good`` / ``bad``。"""
    assert d._tone(None) == ""
    assert d._tone(90, good_above=85) == "good"
    assert d._tone(80, good_above=85) == ""
    assert d._tone(5, bad_below=10) == "bad"
    assert d._tone(50, bad_below=10) == ""
    assert d._tone(5, good_above=85, bad_below=10) == "bad"
    assert d._tone(90, good_above=85, bad_below=10) == "good"
