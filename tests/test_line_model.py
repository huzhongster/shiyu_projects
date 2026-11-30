# -*- coding: utf-8 -*-
"""``tools/line_model.py`` 的配置加载与日历校验。

这里只测**声明式模型**：不跑仿真、不碰数据库，保证 ``mock_line_config.json``
写错时能第一时间在 CI 里炸掉。
"""
from __future__ import annotations

import copy
import datetime as dt
import json
from pathlib import Path

import pytest

from tools.line_model import (
    CONFIG_PATH,
    ConfigError,
    day_anchor,
    day_kind,
    day_serial,
    load_config,
    range_days,
    shift_of,
    work_minutes_of,
    work_windows,
    DAY_MINUTES,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture()
def raw_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def _write(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "mock_line_config.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# 静态结构
# --------------------------------------------------------------------------- #
def test_config_file_exists() -> None:
    assert CONFIG_PATH.is_file()
    assert CONFIG_PATH.parent.name == "conf"


def test_four_stations_are_balanced(cfg) -> None:
    assert [s.code for s in cfg.stations] == ["C0200A", "C0700A", "C1100A", "P0170A"]
    seconds = cfg.stations_seconds()
    for code, value in seconds.items():
        assert value == pytest.approx(700.0), f"{code} 占用时长应等于 700 秒"
    assert max(seconds.values()) <= cfg.takt.seconds


def test_process_codes_are_unique_and_sorted(cfg) -> None:
    codes = [p.code for p in cfg.all_processes()]
    assert len(codes) == len(set(codes))
    sorts = [p.sort for p in cfg.all_processes()]
    assert sorts == sorted(sorts)
    assert sorts == list(range(1, len(sorts) + 1))


def test_products_share_and_topology(cfg) -> None:
    assert sum(p.share for p in cfg.products) == pytest.approx(1.0)
    assert [p.code for p in cfg.products] == ["F51", "F64", "C64"]
    cells = {p.code: p.cells_per_pack for p in cfg.products}
    assert cells == {"F51": 48, "F64": 60, "C64": 72}
    for product in cfg.products:
        assert cfg.route(product.route_code).code == product.route_code


def test_every_station_has_operator_coverage_for_both_shifts(cfg) -> None:
    assert {s.name for s in cfg.shifts} == {"白班", "夜班"}
    for station in cfg.stations:
        for shift in cfg.shifts:
            assert cfg.operators_of(station.code, shift.name), (
                f"{station.code} 缺 {shift.name} 操作员"
            )


def test_defects_and_causes_cover_every_process(cfg) -> None:
    assert len(cfg.defects) >= 40
    assert len(cfg.causes) >= 20
    for process in cfg.all_processes():
        if process.ng_rate > 0:
            assert process.ng_codes, f"{process.code} 配置了 ng_rate 却没有 ng_codes"
            for code in process.ng_codes:
                assert code in cfg.defects, f"{process.code} 引用了不存在的缺陷码 {code}"
    for station in cfg.stations:
        assert cfg.causes_for(station.code), f"{station.code} 没有任何停机根因"


def test_table_counts_expand_module_placeholder(cfg) -> None:
    welding = cfg.process("P140")
    f51 = cfg.product("F51")
    c64 = cfg.product("C64")
    assert welding.table_counts(f51) == {"Pack_Welding": 8, "Pack_WeldingTest": 8}
    into_box = cfg.process("P130")
    assert into_box.table_counts(c64)["Pack_BlockIntoBoxData"] == c64.modules == 6


# --------------------------------------------------------------------------- #
# 日历
# --------------------------------------------------------------------------- #
def test_day_kind_priority(cfg) -> None:
    holiday = cfg.calendar.holidays[0]
    assert day_kind(cfg, holiday) == "holiday"
    stocktake = dt.date(2026, 10, 25)  # 周日 + 盘点日 → 盘点优先
    assert day_kind(cfg, stocktake) == "stocktake"
    assert day_kind(cfg, dt.date(2026, 10, 18)) == "rest"  # 周日
    assert day_kind(cfg, dt.date(2026, 10, 20)) == "normal"


def test_work_windows_follow_calendar(cfg) -> None:
    assert work_windows(cfg, dt.date(2026, 10, 20)) == cfg.work_minutes
    assert work_windows(cfg, dt.date(2026, 10, 18)) == cfg.calendar.rest_work_minutes
    assert work_windows(cfg, dt.date(2026, 10, 25)) == cfg.calendar.stocktake_work_minutes
    assert work_windows(cfg, cfg.calendar.holidays[0]) == cfg.calendar.holiday_work_minutes


def test_work_minutes_never_overlap_breaks(cfg) -> None:
    breaks = cfg.break_minutes
    for day in (dt.date(2026, 10, 20), dt.date(2026, 10, 25)):
        work = work_windows(cfg, day)
        for lo, hi in work:
            for b_lo, b_hi in breaks:
                assert hi <= b_lo or lo >= b_hi, f"{day} 工作区间 {lo}-{hi} 与休息 {b_lo}-{b_hi} 重叠"


def test_work_minutes_of_matches_windows(cfg) -> None:
    day = dt.date(2026, 10, 20)
    expected = sum(hi - lo for lo, hi in work_windows(cfg, day))
    assert work_minutes_of(cfg, day) == expected == 1290


def test_shift_of_covers_full_day(cfg) -> None:
    assert shift_of(cfg, 0).name == "白班"
    assert shift_of(cfg, 719).name == "白班"
    assert shift_of(cfg, 720).name == "夜班"
    assert shift_of(cfg, DAY_MINUTES - 1).name == "夜班"


def test_day_anchor_is_eight_am(cfg) -> None:
    assert day_anchor(dt.date(2026, 10, 20)) == dt.datetime(2026, 10, 20, 8, 0)


def test_range_days_is_ascending_and_inclusive() -> None:
    end = dt.datetime(2026, 11, 25, 11, 7)
    days = range_days(end, 5)
    assert days == [dt.date(2026, 11, 21) + dt.timedelta(days=i) for i in range(5)]
    assert days[-1] == dt.date(2026, 11, 25)
    assert day_serial(days[0]) < day_serial(days[-1])


# --------------------------------------------------------------------------- #
# 校验失败路径
# --------------------------------------------------------------------------- #
def test_rejects_sub_step_that_does_not_fit(tmp_path: Path, raw_config: dict) -> None:
    broken = copy.deepcopy(raw_config)
    process = broken["stations"][0]["processes"][0]
    process["sub"] = {"count": 10, "seconds": 200, "name": "点位{index}"}
    with pytest.raises(ConfigError, match="装不下"):
        load_config(_write(tmp_path, broken))


def test_rejects_unknown_ng_code(tmp_path: Path, raw_config: dict) -> None:
    broken = copy.deepcopy(raw_config)
    broken["stations"][1]["processes"][0]["ng_codes"] = ["NOT_A_REAL_CODE"]
    with pytest.raises(ConfigError, match="NOT_A_REAL_CODE"):
        load_config(_write(tmp_path, broken))


def test_rejects_product_share_not_one(tmp_path: Path, raw_config: dict) -> None:
    broken = copy.deepcopy(raw_config)
    broken["products"][0]["share"] = 0.9
    with pytest.raises(ConfigError, match="share"):
        load_config(_write(tmp_path, broken))


def test_rejects_missing_operator(tmp_path: Path, raw_config: dict) -> None:
    broken = copy.deepcopy(raw_config)
    broken["operators"] = [o for o in broken["operators"] if o["station"] != "P0170A"]
    with pytest.raises(ConfigError, match="P0170A"):
        load_config(_write(tmp_path, broken))


def test_rejects_station_slower_than_takt(tmp_path: Path, raw_config: dict) -> None:
    broken = copy.deepcopy(raw_config)
    broken["takt"]["seconds"] = 600
    with pytest.raises(ConfigError, match="节拍"):
        load_config(_write(tmp_path, broken))
