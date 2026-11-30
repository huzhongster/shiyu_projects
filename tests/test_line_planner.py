# -*- coding: utf-8 -*-
"""``tools/line_planner.py`` 的行为约束。

这几个用例守住的是「数据能用」的底线：时间单调、工序时长等于配置、返修链路闭合、
结果枚举合法、产量落在节拍算得出来的范围里。任何一条挂了，灌进库里的数据都会让
驾驶舱指标变成噪声。
"""
from __future__ import annotations

import dataclasses
import datetime as dt

import pytest

from tools.line_model import day_anchor, load_config, work_windows
from tools.line_planner import (
    EXEC_NORMAL,
    EXEC_RETEST,
    EXEC_REWORK,
    LEVEL_PROCESS,
    LEVEL_STEP,
    PACK_FINISHED,
    PACK_IN_PROGRESS,
    PACK_REWORKING,
    PACK_SCRAPPED,
    RESULT_NG,
    RESULT_OK,
    RESULT_SKIP,
    RESULT_TIMEOUT,
    STEP_DONE,
    STEP_RUNNING,
    LinePlanner,
)

AS_OF = dt.datetime(2026, 11, 25, 11, 7, 0)
VALID_RESULTS = {RESULT_OK, RESULT_NG, RESULT_SKIP, RESULT_TIMEOUT, None}


@pytest.fixture(scope="module")
def cfg():
    base = load_config()
    # 只跑 4 个生产日，让用例保持秒级
    return dataclasses.replace(base, days=4)


@pytest.fixture(scope="module")
def plan(cfg):
    return LinePlanner(cfg, as_of=AS_OF).plan()


def _windows(cfg, day: dt.date) -> list[tuple[dt.datetime, dt.datetime]]:
    anchor = day_anchor(day)
    return [
        (anchor + dt.timedelta(minutes=lo), anchor + dt.timedelta(minutes=hi))
        for lo, hi in work_windows(cfg, day)
    ]


# --------------------------------------------------------------------------- #
# 结构与确定性
# --------------------------------------------------------------------------- #
def test_plan_covers_requested_window(plan, cfg) -> None:
    assert len(plan.days) == cfg.days == 4
    assert plan.days[-1] == AS_OF.date()
    assert plan.packs, "没有产出任何电池包"
    assert plan.day_plans, "没有生成生产日计划"


def test_pack_codes_are_unique(plan) -> None:
    codes = [p.code for p in plan.packs]
    assert len(codes) == len(set(codes))
    run_codes = [p.run_code for p in plan.packs]
    assert len(run_codes) == len(set(run_codes))


def test_plan_is_deterministic(cfg, plan) -> None:
    again = LinePlanner(cfg, as_of=AS_OF).plan()
    assert [p.code for p in again.packs] == [p.code for p in plan.packs]
    assert [len(p.top_steps) for p in again.packs] == [len(p.top_steps) for p in plan.packs]
    assert [s.cause.code for s in again.stops] == [s.cause.code for s in plan.stops]
    assert [(s.station_code, s.start) for s in again.stops] == [
        (s.station_code, s.start) for s in plan.stops
    ]


def test_pack_status_matches_end_time(plan) -> None:
    for pack in plan.packs:
        if pack.pack_status == PACK_FINISHED:
            assert pack.end_at is not None, f"{pack.code} 已完成但没有下线时间"
            assert pack.end_at <= AS_OF
        elif pack.pack_status in (PACK_IN_PROGRESS, PACK_REWORKING):
            assert pack.repair_area or pack.visits[-1].out_at is None
        elif pack.pack_status == PACK_SCRAPPED:
            assert pack.end_at is not None
        else:  # pragma: no cover
            pytest.fail(f"非法 PackStatus {pack.pack_status}")


def test_no_pack_status_is_missing(plan) -> None:
    statuses = {p.pack_status for p in plan.packs}
    assert PACK_FINISHED in statuses
    assert statuses <= {PACK_FINISHED, PACK_IN_PROGRESS, PACK_REWORKING, PACK_SCRAPPED}


# --------------------------------------------------------------------------- #
# 时间线
# --------------------------------------------------------------------------- #
def test_times_are_monotonic_within_pack(plan) -> None:
    for pack in plan.packs:
        previous = pack.release_at
        for visit in pack.visits:
            assert visit.in_at >= previous - dt.timedelta(seconds=1), pack.code
            assert visit.out_at is None or visit.out_at >= visit.in_at
            for step in visit.steps:
                assert step.start >= visit.in_at - dt.timedelta(seconds=1)
                if step.end is not None:
                    assert step.end >= step.start
                previous = step.end or step.start
            if visit.out_at is not None:
                previous = visit.out_at


def test_every_step_starts_inside_a_work_window(plan, cfg) -> None:
    windows = {day: _windows(cfg, day) for day in plan.days}
    for pack in plan.packs:
        for visit in pack.visits:
            for step in visit.steps:
                day = (step.start - dt.timedelta(hours=8)).date()
                candidates = windows.get(day) or _windows(cfg, day)
                assert any(
                    lo <= step.start < hi for lo, hi in candidates
                ), f"{pack.code} {step.process.code} 开始于非工作时间 {step.start}"


def test_nothing_after_as_of(plan) -> None:
    for pack in plan.packs:
        assert pack.release_at <= AS_OF
        for visit in pack.visits:
            for step in visit.steps:
                assert step.start <= AS_OF
                assert step.end is None or step.end <= AS_OF


# --------------------------------------------------------------------------- #
# 工序与子工步
# --------------------------------------------------------------------------- #
def test_top_level_cycle_matches_config(plan, cfg) -> None:
    for pack in plan.packs:
        for step in pack.top_steps:
            if step.result == RESULT_SKIP or step.attempt != 1 or step.end is None:
                continue
            expected = step.process.seconds
            assert 0.7 * expected <= step.cycle_seconds <= 1.35 * expected + 5, (
                f"{pack.code} {step.process.code} 工时 {step.cycle_seconds}s 偏离配置 {expected}s"
            )


def test_sub_steps_stay_inside_parent(plan) -> None:
    for pack in plan.packs:
        for step in pack.top_steps:
            if not step.sub_steps:
                continue
            assert step.sub_steps[0].start >= step.start
            assert step.sub_steps[-1].end <= step.end + dt.timedelta(seconds=1)
            for index, child in enumerate(step.sub_steps):
                assert child.level == LEVEL_STEP
                assert child.step_order == index + 1
                assert child.end >= child.start
                if index:
                    assert child.start >= step.sub_steps[index - 1].end - dt.timedelta(
                        seconds=1
                    )


def test_sub_step_count_matches_config(plan, cfg) -> None:
    for pack in plan.packs:
        for step in pack.top_steps:
            sub = step.process.sub
            expected = sub.count if sub else 0
            assert len(step.sub_steps) == expected, step.process.code


# --------------------------------------------------------------------------- #
# 质量与返修
# --------------------------------------------------------------------------- #
def test_results_are_legal(plan) -> None:
    for pack in plan.packs:
        for visit in pack.visits:
            for step in visit.steps:
                assert step.level == LEVEL_PROCESS
                assert step.result in VALID_RESULTS
                assert step.status in (STEP_DONE, STEP_RUNNING)
                if step.status == STEP_RUNNING:
                    assert step.end is None and step.result is None
                assert 0 <= step.ng_count <= 1


def test_ng_steps_carry_a_configured_defect(plan, cfg) -> None:
    ng = 0
    for pack in plan.packs:
        for step in pack.top_steps:
            if step.result != RESULT_NG:
                continue
            ng += 1
            assert step.error_code in step.process.ng_codes, (
                f"{step.process.code} 产生了未配置的缺陷码 {step.error_code}"
            )
            assert step.error_code in cfg.defects
            assert step.ng_count == 1
    assert ng > 0, "4 个生产日里一个 NG 都没有，质量控制参数可能失效"


def test_skip_only_for_sampled_processes(plan) -> None:
    for pack in plan.packs:
        for step in pack.top_steps:
            if step.result != RESULT_SKIP:
                continue
            assert step.process.sample_every > 1
            assert step.cycle_seconds == 0


def test_rework_and_retest_are_linked(plan) -> None:
    reworks = 0
    for pack in plan.packs:
        for step in pack.top_steps:
            if step.attempt == 1:
                assert step.execution_type == EXEC_NORMAL
                continue
            assert step.execution_type in (EXEC_REWORK, EXEC_RETEST)
            assert step.previous is not None, "返修/复测记录缺少 PreviousLifeCycleId"
            assert step.previous.end is not None
            assert step.start >= step.previous.end - dt.timedelta(seconds=1)
            if step.execution_type == EXEC_REWORK:
                reworks += 1
                assert step.result == RESULT_OK
    assert reworks > 0, "4 个生产日里一次返修都没有"


def test_scrapped_packs_stop_at_the_ng_process(plan) -> None:
    for pack in plan.packs:
        if pack.pack_status != PACK_SCRAPPED:
            continue
        last = pack.visits[-1].steps[-1]
        assert last.result in (RESULT_NG, RESULT_OK)
        assert "报废" in last.remark or any(
            s.result == RESULT_NG for s in pack.top_steps
        )


# --------------------------------------------------------------------------- #
# 停机 / 安灯 / 产量
# --------------------------------------------------------------------------- #
def test_stops_are_well_formed(plan, cfg) -> None:
    codes = {c.code for c in cfg.causes}
    stations = {s.code for s in cfg.stations}
    assert plan.stops
    for stop in plan.stops:
        assert stop.cause.code in codes
        assert stop.station_code in stations
        assert stop.end > stop.start
        assert stop.minutes >= 0.9
        assert stop.start <= AS_OF


def test_calls_reference_real_stations(plan, cfg) -> None:
    stations = {s.code for s in cfg.stations}
    assert plan.calls
    for call in plan.calls:
        assert call.station_code in stations
        assert call.close_at is None or call.close_at >= call.call_at
        assert 1 <= call.call_type <= 4


def test_daily_output_is_near_target(plan) -> None:
    # 最后一天被 as_of 截断在中班，产出必然远小于投放量，不参与比率断言
    for day in plan.day_plans[:-1]:
        if day.released == 0:
            continue
        assert day.produced_qty <= day.released
        assert day.produced_qty >= day.released * 0.7, (
            f"{day.day} 只产出 {day.produced_qty}/{day.released}"
        )
        assert day.scrapped <= day.released * 0.2


def test_packs_are_balanced_across_products(plan, cfg) -> None:
    counts: dict[str, int] = {}
    for pack in plan.packs:
        counts[pack.product.code] = counts.get(pack.product.code, 0) + 1
    total = sum(counts.values())
    assert set(counts) == {p.code for p in cfg.products}
    for product in cfg.products:
        share = counts[product.code] / total
        assert abs(share - product.share) < 0.12, f"{product.code} 占比 {share:.2f}"


def test_module_and_cell_genealogy(plan) -> None:
    for pack in plan.packs[:50]:
        assert len(pack.modules) == pack.product.modules
        for index, module in enumerate(pack.modules, start=1):
            assert module.index == index
            assert module.barcode.startswith(pack.code)
            assert len(module.cells) == pack.product.cells_per_module
            assert len({c.barcode for c in module.cells}) == len(module.cells)
