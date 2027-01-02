# -*- coding: utf-8 -*-
"""技能层统一生产日历测试（离线，不连库）。"""
from __future__ import annotations

from datetime import date, datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "skills" / "_shared"
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))

import jac_prep  # noqa: E402
import jac_production_calendar as jpc  # noqa: E402


def _ctx(*, overrides=None, silences=None, windows=None, work_orders=None,
         line="涂装车间", area="", eq="", code=""):
    return jpc.CalendarContext(
        date(2026, 8, 13), date(2026, 11, 12),
        line_name=line, area_name=area, equipment_id=eq, device_code=code,
        overrides=overrides or [], silences=silences or [], windows=windows or [],
        work_orders=work_orders or [
            {"plan_date": "2026-08-13", "shift": "A", "line_name": "涂装车间", "status": "已完成"},
            {"plan_date": "2026-08-16", "shift": "A", "line_name": "涂装车间", "status": "已完成"},
        ],
        mes_known=True,
    )


def _ov(scope, day, production_day, **extra):
    row = {
        "id": extra.pop("id", 1), "day": day, "scope": scope,
        "target_key": extra.pop("target_key", "*"), "line_name": "",
        "area_name": "", "equipment_id": "", "production_day": production_day,
        "reason_code": "manual_adjust", "note": None, "status": "active",
        "updated_by_name": "tester",
    }
    row.update(extra)
    return row


def test_fallback_production_day_weekday_baseline_66():
    # 不连 DB：按工作日规则（周一至周五生产）共 66 个生产日
    ctx = jpc.load_calendar("2026-08-13", "2026-11-12", use_db=False)
    days = []
    cur = date(2026, 8, 13)
    while cur <= date(2026, 11, 12):
        days.append(cur)
        cur = date.fromordinal(cur.toordinal() + 1)
    assert sum(1 for d in days if jac_prep.is_production_day(d, calendar=ctx)) == 66
    assert ctx.meta()["fallback"] is True
    # 周五生产，周六、周日非生产
    assert jac_prep.is_production_day(date(2026, 12, 4), calendar=ctx) is True
    assert jac_prep.is_production_day(date(2026, 12, 5), calendar=ctx) is False
    assert jac_prep.is_production_day(date(2026, 12, 6), calendar=ctx) is False


def test_override_priority_device_area_line_global_and_mes():
    ovs = [
        _ov("global", "2026-08-16", 0, id=1, target_key="*"),
        _ov("line", "2026-08-16", 1, id=2, line_name="涂装车间", target_key="涂装车间"),
        _ov("area", "2026-08-16", 0, id=3, area_name="区域A", target_key="区域A"),
        _ov("device", "2026-08-16", 1, id=4, equipment_id="EQ1", target_key="EQ1"),
    ]
    ctx = _ctx(overrides=ovs, eq="EQ1", area="区域A")
    info = ctx.day_info(date(2026, 8, 16), equipment_id="EQ1", area_name="区域A")
    assert info["production_day"] is True and info["calendar_source"] == "manual_override"
    assert info["override"]["id"] == 4
    # 去设备级 -> 区域级
    info2 = ctx.day_info(date(2026, 8, 16), equipment_id="EQ2", area_name="区域A")
    assert info2["production_day"] is False and info2["override"]["id"] == 3
    # 无区域/设备上下文 -> 产线级
    ctx_noeq = _ctx(overrides=ovs)
    info3 = ctx_noeq.day_info(date(2026, 8, 16))
    assert info3["production_day"] is True and info3["override"]["id"] == 2
    # 非涂装产线 -> 全厂级
    info4 = ctx_noeq.day_info(date(2026, 8, 16), line_name="其他产线")
    assert info4["production_day"] is False and info4["override"]["id"] == 1
    # 没有覆盖的日期走 MES 排产
    info5 = ctx.day_info(date(2026, 8, 13))
    assert info5["production_day"] is True and info5["calendar_source"] == "mes_calendar"
    # MES 无工单 -> 非生产
    info6 = ctx.day_info(date(2026, 8, 17))
    assert info6["production_day"] is False and info6["mask_reason"] == "scheduled_nonprod"


def test_in_window_matches_area_silence_and_device_window():
    silences = [{
        "id": 9, "area_name": "区域A", "start_at": "2026-08-13 08:00:00",
        "end_at": "2026-08-13 12:00:00", "reason_code": "planned_stop",
        "source": "manual", "status": "active",
    }]
    windows = [{
        "id": 10, "scope": "device", "equipment_id": "EQ1", "area_name": "区域A",
        "window_start_at": "2026-08-13 14:00:00", "window_end_at": "2026-08-13 16:00:00",
        "reason_code": "maintenance", "source": "manual", "status": "confirmed",
    }]
    ctx = _ctx(silences=silences, windows=windows, eq="EQ1", area="区域A")
    assert ctx.in_window("2026-08-13 09:00:00", area_name="区域A")["type"] == "area_silence"
    assert ctx.in_window("2026-08-13 09:00:00", area_name="其他") is None
    assert ctx.in_window("2026-08-13 15:00:00", equipment_id="EQ1", area_name="区域A")["type"] == "device_window"
    assert ctx.in_window("2026-08-13 15:00:00", equipment_id="EQ2", area_name="区域A") is None
    assert ctx.in_window("2026-08-13 13:00:00", equipment_id="EQ1", area_name="区域A") is None


def test_jac_prep_filter_samples_uses_override_and_windows():
    ovs = [
        _ov("global", "2026-08-16", 1, id=1, target_key="*"),
        _ov("device", "2026-08-17", 0, id=2, equipment_id="EQ1", target_key="EQ1"),
    ]
    windows = [{
        "id": 3, "scope": "device", "equipment_id": "EQ1", "area_name": "区域A",
        "window_start_at": "2026-08-16 10:00:00", "window_end_at": "2026-08-16 11:00:00",
        "reason_code": "maintenance", "source": "manual", "status": "confirmed",
    }]
    ctx = _ctx(overrides=ovs, windows=windows, eq="EQ1", area="区域A")
    rows = [
        {"ts": datetime(2026, 8, 16, 9, 0), "equipment_id": "EQ1", "area_name": "区域A", "v": 1},
        {"ts": datetime(2026, 8, 16, 10, 30), "equipment_id": "EQ1", "area_name": "区域A", "v": 2},
        {"ts": datetime(2026, 8, 17, 9, 0), "equipment_id": "EQ1", "area_name": "区域A", "v": 3},
        {"ts": datetime(2026, 8, 13, 9, 0), "equipment_id": "EQ1", "area_name": "区域A", "v": 4},
    ]
    kept = jac_prep.filter_production_samples(rows, "ts", calendar=ctx)
    # 8/16 手动生产日：9:00 保留，10:30 落在设备窗口剔除；
    # 8/17 设备级非生产日剔除；8/13 是 MES 生产日，保留
    assert [r["v"] for r in kept] == [1, 4]
    assert jac_prep.is_production_day("2026-08-16", calendar=ctx) is True
    assert jac_prep.is_production_day("2026-08-17", equipment_id="EQ1", calendar=ctx) is False


def test_load_calendar_db_failure_falls_back_with_caveat(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")
    ctx = jpc.load_calendar("2026-08-13", "2026-08-14", archive_query=boom, mes_query=boom)
    assert ctx.mes_known is False and ctx.fallback is True
    assert any("fallback" in c or "不可用" in c for c in ctx.caveats)
    info = ctx.day_info(date(2026, 8, 16))
    assert info["calendar_source"] == "fallback_weekday"
    assert info["production_day"] is False


def test_shared_calendar_matches_production_mask_service():
    from services import production_mask as pm

    dev = {"uid": "AREA/SYS/DEV1", "device_code": "DEV1", "line_name": "涂装车间",
           "area_name": "区域A", "system_kind": "EXHAUST", "device_class": "EAU"}
    overrides = [
        {"id": 1, "day": date(2026, 8, 16), "scope": "global", "target_key": "*",
         "line_name": "", "area_name": "", "equipment_id": "",
         "production_day": 1, "status": "active", "reason_code": "production"},
        {"id": 2, "day": date(2026, 8, 17), "scope": "device", "target_key": dev["uid"],
         "line_name": "", "area_name": "", "equipment_id": dev["uid"],
         "production_day": 0, "status": "active", "reason_code": "maintenance"},
    ]
    ctx = _ctx(overrides=overrides, eq=dev["uid"], code="DEV1", area="区域A")
    pm.clear_cache()
    try:
        for d in (date(2026, 8, 16), date(2026, 8, 17)):
            view = pm.calendar_view(
                dev, d, overrides=overrides, device_map={dev["uid"]: dev},
                use_cache=False,
            )
            assert ctx.day_info(d, equipment_id=dev["uid"], device_code="DEV1",
                                area_name="区域A")["production_day"] == bool(view["production_day"])
            dec = pm.day_decision(
                dev, d, calendar=view, device_map={dev["uid"]: dev},
                mode_override="enforce",
            )
            assert (not dec["is_production"]) == (not ctx.day_info(
                d, equipment_id=dev["uid"], device_code="DEV1", area_name="区域A"
            )["production_day"])
    finally:
        pm.clear_cache()
