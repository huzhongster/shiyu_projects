# -*- coding: utf-8 -*-
"""``core/ts_source`` 与 ``core/spc_rules`` 的纯函数测试（不碰数据库）。

这两块是时序/质量/OEE 三族接口的地基，一旦回归，症状是**错误但不报错**（时间
差 8 小时、限值算宽了、规则不触发），比抛异常更难查。所以这里把每个易错点都
钉死。
"""
from __future__ import annotations

import datetime as dt

import pytest

from core import spc_rules, ts_source


# --------------------------------------------------------------------------- #
# 时间                                                                         #
# --------------------------------------------------------------------------- #
def test_parse_time_accepts_date_and_datetime() -> None:
    assert ts_source._parse_time("2026-11-01") == dt.datetime(2026, 11, 1)
    assert ts_source._parse_time("2026-11-01 08:30") == dt.datetime(2026, 11, 1, 8, 30)
    assert ts_source._parse_time("2026-11-01T08:30:15") == dt.datetime(2026, 11, 1, 8, 30, 15)


def test_parse_time_rejects_garbage() -> None:
    """格式不对必须**报错**，不能静默当成 None —— 否则用户以为筛了时间窗，其实没筛。"""
    from core.api_errors import ApiError, ErrorCode

    assert ts_source._parse_time("") is None
    for bad in ("昨天", "2026/11/01", "1780000000"):
        with pytest.raises(ApiError) as raised:
            ts_source._parse_time(bad)
        assert raised.value.code == ErrorCode.BAD_TIME_RANGE


def test_ms_interprets_naive_time_as_cst() -> None:
    """库里的时间是**不带时区**的北京时间，浏览器按 ms 渲染必须还是北京时间。"""
    value = ts_source._ms(dt.datetime(2026, 11, 1, 8, 0, 0))
    assert value is not None
    # 北京时间 2026-11-01 08:00 == UTC 2026-11-01 00:00 == 1793491200000 ms
    assert value == 1793491200000


def test_ms_handles_none_and_non_datetime() -> None:
    assert ts_source._ms(None) is None
    # 只接受 datetime/date；字符串返回 None，由调用方自己先 _parse_time
    assert ts_source._ms("2026-11-01") is None


def test_resolve_window_default_and_explicit() -> None:
    start, stop = ts_source.resolve_window(default="-7d")
    assert start < stop
    assert stop - start >= dt.timedelta(days=7)

    a, b = ts_source.resolve_window(start="2026-11-01", stop="2026-11-02")
    assert a == dt.datetime(2026, 11, 1)
    assert b == dt.datetime(2026, 11, 2)


def test_resolve_window_rejects_backwards_range() -> None:
    from core.api_errors import ApiError

    with pytest.raises(ApiError):
        ts_source.resolve_window(start="2026-11-05", stop="2026-11-01")


@pytest.mark.parametrize(
    "text,seconds",
    [("-30min", 1800), ("-2h", 7200), ("-7d", 604800), ("-1w", 604800)],
)
def test_resolve_window_units(text: str, seconds: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """时间窗单位换算。把时钟钉死，否则这组用例会去打数据库。"""
    pinned = dt.datetime(2026, 11, 26, 12, 0, 0)
    monkeypatch.setattr(ts_source, "now", lambda: pinned)
    start, stop = ts_source.resolve_window(window=text)
    assert stop == pinned
    assert abs((stop - start).total_seconds() - seconds) < 5


# --------------------------------------------------------------------------- #
# SQL 拼装                                                                     #
# --------------------------------------------------------------------------- #
def test_qualify_prefixes_bare_columns_only() -> None:
    """``StationCode = 'C0700A'`` 在 JOIN 之后会变成歧义列 —— 必须补别名。"""
    assert ts_source._qualify("StationCode = 'C0700A'") == "t.[StationCode] = 'C0700A'"
    assert ts_source._qualify("t.[StationCode] = 'C0700A'") == "t.[StationCode] = 'C0700A'"
    assert ts_source._qualify("BatteryPackCode IS NOT NULL") == "t.[BatteryPackCode] IS NOT NULL"


def test_qualify_can_target_derived_table_alias() -> None:
    assert ts_source._qualify("StationCode = 'C0700A'", alias="j") == "j.[StationCode] = 'C0700A'"
    # 空别名 = 不加前缀（派生表内部的 WHERE 用的就是裸列名）
    assert ts_source._qualify("StationCode = 'C0700A'", alias="") == "[StationCode] = 'C0700A'"


def test_qualify_leaves_other_columns_alone() -> None:
    assert ts_source._qualify("WeldSpeed > 90 AND StationCode = 'X'") == "WeldSpeed > 90 AND t.[StationCode] = 'X'"


def test_clamp_rows_enforces_ceiling() -> None:
    assert ts_source._clamp_rows(None) == ts_source.DEFAULT_ROWS
    assert ts_source._clamp_rows(10) == 10
    assert ts_source._clamp_rows(10**9) == ts_source.MAX_ROWS
    assert ts_source._clamp_rows("abc") == ts_source.DEFAULT_ROWS
    assert ts_source._clamp_rows(0) > 0


# --------------------------------------------------------------------------- #
# 折叠                                                                         #
# --------------------------------------------------------------------------- #
def test_collapse_merges_same_timestamp_by_mean() -> None:
    """同一秒里多次焊接的读数必须合并 —— 否则 I 图上一个时刻会画出好几个点。"""
    rows = [
        (dt.datetime(2026, 11, 1, 8, 0, 0), 10.0),
        (dt.datetime(2026, 11, 1, 8, 0, 0), 20.0),
        (dt.datetime(2026, 11, 1, 8, 1, 0), 30.0),
    ]
    merged = ts_source._collapse(rows)
    assert len(merged) == 2
    assert merged[0]["v"] == pytest.approx(15.0)
    assert merged[0]["n"] == 2
    assert merged[1]["v"] == pytest.approx(30.0)


def test_collapse_keeps_single_rows_untouched() -> None:
    rows = [(dt.datetime(2026, 11, 1, 8, 0, 0), 5.0)]
    merged = ts_source._collapse(rows)
    assert merged == [{"t": "2026-11-01 08:00:00", "v": 5.0, "n": 1}]


def test_collapse_empty() -> None:
    assert ts_source._collapse([]) == []


# --------------------------------------------------------------------------- #
# SPC 规则                                                                     #
# --------------------------------------------------------------------------- #
def test_catalog_lists_all_rules() -> None:
    payload = spc_rules.catalog()
    codes = [item["code"] for item in payload["items"]]
    assert codes[:8] == ["WE1", "WE2", "WE3", "WE4", "WE5", "WE6", "WE7", "WE8"]
    assert len(codes) == len(set(codes)), "规则编号不能重复"
    assert payload["total"] == len(codes)


def test_we1_flags_point_beyond_three_sigma() -> None:
    values = [10.0] * 10 + [20.0]
    hits = spc_rules.evaluate(values, center=10.0, sigma=1.0)
    assert any(hit["rule"] == "WE1" for hit in hits)
    assert all(hit["index"] == 10 for hit in hits if hit["rule"] == "WE1")


def test_we2_flags_seven_same_side() -> None:
    values = [10.0] * 8 + [10.5, 10.5, 10.5, 10.5, 10.5, 10.5, 10.5]
    hits = spc_rules.evaluate(values, center=10.25, sigma=1.0)
    assert any(hit["rule"] == "WE2" for hit in hits)


def test_we3_flags_monotonic_run() -> None:
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    hits = spc_rules.evaluate(values, center=3.5, sigma=10.0)
    assert any(hit["rule"] == "WE3" for hit in hits)


def test_b1_flags_out_of_spec() -> None:
    values = [10.0, 10.0, 99.0]
    hits = spc_rules.evaluate(values, center=10.0, sigma=1.0, lsl=8.0, usl=12.0)
    assert any(hit["rule"] == "B1" for hit in hits)


def test_b4_flags_low_cpk() -> None:
    hits = spc_rules.evaluate([10.0] * 5, center=10.0, sigma=1.0, cpk=0.8)
    assert [hit["rule"] for hit in hits] == ["B4"]


def test_zero_sigma_skips_statistical_rules() -> None:
    """恒定点位（σ=0）跑 WE 规则只会刷屏，必须只跑业务规则。"""
    hits = spc_rules.evaluate([10.0] * 20, center=10.0, sigma=0.0, lsl=8.0, usl=12.0)
    assert all(hit["rule"].startswith("B") for hit in hits)


def test_empty_series_returns_nothing() -> None:
    assert spc_rules.evaluate([], center=0.0, sigma=1.0) == []


def test_hits_sorted_by_index() -> None:
    values = [10.0] * 20 + [1.0, 99.0]
    hits = spc_rules.evaluate(values, center=10.0, sigma=1.0, lsl=5.0, usl=50.0)
    indexes = [hit["index"] for hit in hits]
    assert indexes == sorted(indexes)
