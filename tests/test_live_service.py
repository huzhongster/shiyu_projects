# -*- coding: utf-8 -*-
"""实时产线服务的纯函数与 SQL 静态体检（不连库，毫秒级）。

为什么这些断言值得写死：实时页面上每个数字都由下面这几个函数决定，而它们全都在
同一类边界上出过「看起来正常」的错数 —— 分母为 0 时的良率、只取一天时的状态灯、
窗口吸附后分桶长度对不上。这几处一旦错，页面不会报错，只会安静地说谎。
"""
from __future__ import annotations

import datetime as dt
import re

import pytest

from core.api_errors import ApiError, ErrorCode
from services import data_service, live_service as live

# dbkit 是 skills/_shared 下的扁平模块，靠 data_service 帮忙挂 sys.path。
data_service.ensure_shared_path()
import dbkit  # noqa: E402  (必须在上面的 sys.path 处理之后)


# --------------------------------------------------------------------------- pct
@pytest.mark.parametrize(
    ("part", "whole", "expected"),
    [
        (18, 35, 51.4),
        (0, 10, 0.0),
        (10, 10, 100.0),
        (1, 3, 33.3),
    ],
)
def test_pct_normal(part, whole, expected) -> None:
    assert live.pct(part, whole) == expected


@pytest.mark.parametrize(("part", "whole"), [(1, 0), (0, 0), (None, 5), (5, None), ("x", 5)])
def test_pct_undefined_is_none(part, whole) -> None:
    """算不出来必须是 None：前端据此显示「—」，而不是 0% 误导排产。"""
    assert live.pct(part, whole) is None


# --------------------------------------------------------------------------- avg
def test_avg_skips_none_and_rounds() -> None:
    assert live.avg([100, None, 201]) == 150.5
    assert live.avg([1]) == 1.0  # 单样本不放大
    assert live.avg([]) is None
    assert live.avg([None, None]) is None


# --------------------------------------------------------------------------- p90
@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([], None),
        ([720], 720.0),
        ([100, 200], 200.0),
        (list(range(1, 11)), 9.0),  # 最近秩法：round(0.9*(10-1)) = 8 → 第 9 个
        (list(range(1, 101)), 90.0),
    ],
)
def test_p90_nearest_rank(values, expected) -> None:
    """用最近秩法而不是插值：节拍是离散秒数，插值出来的 723.4 秒现场对不上账。"""
    assert live.p90(values) == expected


def test_p90_is_order_insensitive() -> None:
    assert live.p90([5, 1, 9, 3]) == live.p90([9, 3, 5, 1])


# ----------------------------------------------------------------------- level_of
def test_level_of_offline_needs_all_devices_offline() -> None:
    assert live.level_of(0, minutes=1440, devices=2, offline=2) == "offline"
    # 只要有一台在线，就不是离线，而是「有设备没活干」。
    assert live.level_of(0, minutes=1440, devices=2, offline=1) == "idle"
    # 名下没有设备时不能判离线（没有证据）。
    assert live.level_of(0, minutes=1440, devices=0, offline=0) == "idle"


@pytest.mark.parametrize(
    ("steps", "minutes", "expected"),
    [
        (0, 1440, "idle"),
        (1, 1440, "sparse"),   # 1 道/天 < 3
        (3, 1440, "normal"),   # 恰好 3 道/天
        (9, 1440, "normal"),
        (10, 1440, "busy"),    # 恰好 10 道/天
        (30, 4320, "busy"),    # 3 天 30 道 = 10 道/天
    ],
)
def test_level_of_thresholds(steps, minutes, expected) -> None:
    assert live.level_of(steps, minutes=minutes) == expected


@pytest.mark.parametrize("minutes", [480, 1440, 4320, 10080])
def test_level_of_is_window_invariant(minutes) -> None:
    """同一个日均强度，换窗口不该换灯 —— 否则用户切窗口会觉得数据在跳。"""
    steps = int(round(9 * minutes / 1440)) or 1  # 约 9 道/天
    assert live.level_of(steps, minutes=minutes) == "normal"


def test_level_of_tolerates_garbage() -> None:
    assert live.level_of(None, minutes=1440) == "idle"
    assert live.level_of("abc", minutes=1440) == "idle"
    # minutes 传 0 不能炸成 ZeroDivisionError。
    assert live.level_of(5, minutes=0) in {"busy", "normal", "sparse"}


# ------------------------------------------------------------------ normalize_*
@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (480, 480),
        (1440, 1440),
        (60, 480),        # 往上吸附到最小档，而不是往下变成 0
        (1000, 1440),
        (99999, 10080),
        (None, 1440),
        ("abc", 1440),
        ("4320", 4320),
    ],
)
def test_normalize_window(given, expected) -> None:
    assert live.normalize_window(given) == expected


@pytest.mark.parametrize(
    ("given", "expected"),
    [("auto", "auto"), ("AUTO", "auto"), ("now", "now"), (" Now ", "now"), ("", "auto"), (None, "auto"), (1, "auto")],
)
def test_normalize_anchor_mode(given, expected) -> None:
    assert live.normalize_anchor_mode(given) == expected


def test_normalize_parts() -> None:
    every = frozenset(live.PARTS)
    assert live.normalize_parts(None) == every
    assert live.normalize_parts("all") == every
    assert live.normalize_parts("") == every
    assert live.normalize_parts("kpis") == frozenset({"kpis"})
    assert live.normalize_parts("kpis, stations") == frozenset({"kpis", "stations"})
    assert live.normalize_parts(["series", "EVENTS"]) == frozenset({"series", "events"})
    # 全是无效值时退回「全要」，而不是把页面变成空白。
    assert live.normalize_parts("nope") == every


# ------------------------------------------------------------------ anchor_of
def test_anchor_of_auto_picks_the_latest_business_time() -> None:
    db_now = dt.datetime(2026, 11, 25, 8, 56, 14)
    anchor = live.anchor_of(
        {
            "process": dt.datetime(2026, 11, 22, 23, 54, 0),
            "cross": dt.datetime(2026, 11, 22, 22, 50, 8),
            "device": None,
        },
        db_now,
    )
    assert anchor["source"] == "process"
    assert anchor["at"] == "2026-11-22 23:54:00"
    assert anchor["db_now"] == "2026-11-25 08:56:14"
    assert anchor["data_lag_seconds"] == int((db_now - dt.datetime(2026, 11, 22, 23, 54, 0)).total_seconds())
    assert anchor["is_stale"] is True
    assert [c["key"] for c in anchor["candidates"]] == [key for key, _ in live.ANCHOR_CANDIDATES]


def test_anchor_of_now_mode_keeps_the_stale_flag() -> None:
    """``anchor=now`` 只改锚点，不假装数据是新的。"""
    anchor = live.anchor_of({"process": dt.datetime(2026, 11, 22, 23, 54, 0)}, dt.datetime(2026, 11, 25, 8, 0, 0), "now")
    assert anchor["source"] == "now"
    assert anchor["at"] == "2026-11-25 08:00:00"
    assert anchor["window_lag_seconds"] == 0
    assert anchor["data_lag_seconds"] > 0
    assert anchor["is_stale"] is True


def test_anchor_of_empty_database_falls_back_to_db_now() -> None:
    anchor = live.anchor_of({}, dt.datetime(2026, 11, 25, 8, 0, 0))
    assert anchor["source"] == "db_now"
    assert anchor["at"] == "2026-11-25 08:00:00"
    assert anchor["data_lag_seconds"] is None
    assert anchor["is_stale"] is True  # 不知道数据多旧 = 不可信


def test_anchor_of_fresh_data_is_not_stale() -> None:
    now = dt.datetime(2026, 11, 25, 8, 0, 0)
    anchor = live.anchor_of({"process": now - dt.timedelta(seconds=live.STALE_AFTER_SECONDS - 1)}, now)
    assert anchor["is_stale"] is False


# ------------------------------------------------------------ window / buckets
@pytest.mark.parametrize("minutes", live.WINDOW_MINUTES)
def test_window_of_covers_the_requested_span(minutes) -> None:
    anchor = {"at": "2026-11-22 23:54:00"}
    window = live.window_of(anchor, minutes)
    assert window["minutes"] == minutes
    assert window["end"] == "2026-11-22 23:54:00"
    assert window["start"] == (
        dt.datetime(2026, 11, 22, 23, 54, 0) - dt.timedelta(minutes=minutes)
    ).strftime("%Y-%m-%d %H:%M:%S")
    assert window["buckets"] == live.BUCKETS
    assert window["bucket_minutes"] >= 1
    # 分桶必须铺满整个窗口，否则最后一截数据会被吞掉。
    assert window["bucket_minutes"] * live.BUCKETS >= minutes


@pytest.mark.parametrize("minutes", live.WINDOW_MINUTES)
def test_bucket_labels_are_fixed_length(minutes) -> None:
    start = dt.datetime(2026, 11, 22, 0, 0, 0)
    labels = live.bucket_labels(start, minutes)
    assert len(labels) == live.BUCKETS
    assert labels[0] == "11-22 00:00"
    assert len(set(labels)) == live.BUCKETS  # 不许有重复桶（步长被取整成 0 时会出现）


# --------------------------------------------------------------------- SQL 静态
EXPECTED_SECTIONS = {"clocks", "lifecycle", "cross", "devices", "packs", "calls"}

BRACKET = re.compile(r"\[([A-Za-z_]\w*)\]")
AS_ALIAS = re.compile(r"\bAS\s+\[?([A-Za-z_]\w*)\]?", re.IGNORECASE)
FROM_REF = re.compile(r"\b(?:FROM|JOIN)\s+(?:\[?dbo\]?\.)?\[?([A-Za-z_]\w*)\]?", re.IGNORECASE)
CTE_DEF = re.compile(r"([A-Za-z_]\w*)\s+AS\s*\(\s*(?:SELECT|\()", re.IGNORECASE)
SELECT_STAR = re.compile(r"\bSELECT\s+\*", re.IGNORECASE)
WRITE_WORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|TRUNCATE|EXEC|EXECUTE|CREATE)\b", re.IGNORECASE
)

START = dt.datetime(2026, 11, 21, 23, 54, 0)
END = dt.datetime(2026, 11, 22, 23, 54, 0)


@pytest.fixture(scope="module")
def all_sql() -> dict[str, str]:
    return live.sections_sql(START, END)


def test_every_section_is_generated(all_sql) -> None:
    assert set(all_sql) == EXPECTED_SECTIONS
    for name, sql in all_sql.items():
        assert sql.strip(), f"{name} 是空 SQL"


def test_all_sql_passes_the_readonly_guard(all_sql) -> None:
    for name, sql in all_sql.items():
        result = dbkit.guard(sql)
        assert result.ok, f"{name} 未过守卫：{result.errors}"
        assert result.statements == 1, f"{name} 不是单语句（{result.statements}）"


def test_no_select_star_and_no_write_keywords(all_sql) -> None:
    for name, sql in all_sql.items():
        assert not SELECT_STAR.search(sql), f"{name} 有 SELECT *"
        hit = WRITE_WORDS.search(sql)
        assert hit is None, f"{name} 出现写操作关键字 {hit.group(0)!r}"


def test_every_bracketed_identifier_resolves(all_sql) -> None:
    """``[Starttime]`` 这种手滑只会得到「无效的列名」，而且往往只在某个窗口触发。"""
    known_tables = {t.lower(): t for t in dbkit.known_tables()}
    column_cache: dict[str, set[str]] = {}

    def columns_of(table: str) -> set[str]:
        if table not in column_cache:
            column_cache[table] = {c.lower() for c in dbkit.column_names(table)}
        return column_cache[table]

    problems: list[str] = []
    for name, sql in all_sql.items():
        aliases = {m.group(1).lower() for m in AS_ALIAS.finditer(sql)}
        aliases |= {m.group(1).lower() for m in CTE_DEF.finditer(sql)}
        tables = {
            known_tables[m.group(1).lower()]
            for m in FROM_REF.finditer(sql)
            if m.group(1).lower() in known_tables
        }
        columns: set[str] = set()
        for table in tables:
            columns |= columns_of(table)
        allowed = columns | aliases | {t.lower() for t in tables} | {"dbo"}
        for match in BRACKET.finditer(sql):
            if match.group(1).lower() not in allowed:
                problems.append(f"{name}: [{match.group(1)}]")
    assert not problems, "无法解析的标识符：" + ", ".join(problems)


def test_station_filter_is_pushed_into_sql() -> None:
    """单工位明细不能先拉全厂再在内存里过滤 —— 行数差两个数量级。"""
    sqls = live.sections_sql(START, END, station="ST001")
    for name in ("lifecycle", "cross", "calls"):
        assert "'ST001'" in sqls[name], f"{name} 没有带上工位过滤"
    # devices 是「每台设备最新一条」，与窗口无关，不该带工位条件。
    assert "'ST001'" not in sqls["devices"]


def test_offline_count_never_uses_packstatus() -> None:
    """`PackStatus=1` 在那张表里一条都没有，用它统计下线会永远得 0。"""
    sql = live.sections_sql(START, END)["packs"]
    assert "PackStatus" in sql
    assert "PackStatus = 1" not in sql and "PackStatus=1" not in sql


# --------------------------------------------------------------- 入参防御
@pytest.mark.parametrize("code", ["", None, "ST001'; DROP TABLE x--", "A" * 40, "工位一"])
def test_station_detail_rejects_bad_code(code) -> None:
    with pytest.raises(ApiError) as excinfo:
        live.station_detail(code)
    assert excinfo.value.code == ErrorCode.BAD_PARAM


def test_station_detail_normalizes_case(monkeypatch) -> None:
    """``st001`` 与 ``ST001`` 必须命中同一条缓存，否则缓存等于没有。"""
    live.cache_clear()
    seen: list[str] = []
    monkeypatch.setattr(live, "_build_detail", lambda code, mode, minutes: seen.append(code) or {})
    live.station_detail("st001")
    live.station_detail("ST001")
    assert seen == ["ST001"]


def test_snapshot_cache_is_single_flight(monkeypatch) -> None:
    """同一窗口 1.5 秒内只查一次库：轮询每 5 秒一次、多标签页会叠加。"""
    live.cache_clear()
    calls: list[str] = []
    payload = {
        "anchor": {},
        "window": {},
        "degraded": [],
        "kpis": {},
        "stations": [],
        "series": {},
        "events": [],
        "devices": [],
    }
    monkeypatch.setattr(
        live, "_build_snapshot", lambda mode, minutes, parts: calls.append(mode) or dict(payload)
    )
    for _ in range(5):
        live.snapshot(window_min=1440)
    assert len(calls) == 1
    live.snapshot(window_min=1440, bust=True)
    assert len(calls) == 2
