# -*- coding: utf-8 -*-
"""PF-01 生产上下文掩码单元测试（不连库）。"""
from __future__ import annotations

import importlib.util
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import production_mask as pm  # noqa: E402


def _ms(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=pm.TZ).timestamp() * 1000)


def _device(uid: str = "AREA/SYS/DEV1", **over):
    return {
        "uid": uid, "subtable": "d_dev1", "area_name": "测试区域",
        "line_name": "涂装车间", "system_kind": "EXHAUST", "device_class": "EAU",
        **over,
    }


def _work_order_query(rows=None):
    rows = rows if rows is not None else [
        {"plan_date": "2026-08-13", "shift": "A", "line_name": "涂装车间", "status": "已完成"},
        {"plan_date": "2026-08-13", "shift": "B", "line_name": "涂装车间", "status": "已完成"},
    ]

    def fake(sql, params=None):
        return rows

    return fake


def test_stop_like_classification_explicit_and_multi_signal():
    assert pm.stop_like_classification({"run_state": 0})["stop_like"] is True
    assert pm.stop_like_classification({"run_state": 1})["stop_like"] is False
    # 历史/实时 NULL：至少两个停机信号才判 stop_like，单信号只标 suspected
    multi = pm.stop_like_classification({
        "run_state": None, "speed_rpm": 0.0, "current_a": 0.4, "vib_mm_s": 0.15,
    })
    assert multi["stop_like"] is True and multi["explicit"] is False
    weak = pm.stop_like_classification({"run_state": None, "speed_rpm": 0.0})
    assert weak["stop_like"] is False and weak["suspected"] is True


def test_sustained_exceedance_uses_time_span_not_sample_count():
    # 11 个分钟点跨 10 分钟 → 持续越限
    pts = [{"tsMs": i * 60000, "value": 5.0} for i in range(11)]
    out = pm.sustained_exceedance(pts, 4.5, dwell_minutes=10, gap_minutes=3)
    assert out["exceeded"] is True
    assert out["duration_minutes"] == 10.0

    # 只有 1 个尖峰 → 不构成持续越限
    spike = [{"tsMs": 0, "value": 5.0}, {"tsMs": 60000, "value": 4.0}]
    assert pm.sustained_exceedance(spike, 4.5, dwell_minutes=10)["exceeded"] is False

    # 两个相隔 10 分钟的点中间断流超过 gap → 不能拼成持续段
    gap = [{"tsMs": 0, "value": 5.0}, {"tsMs": 10 * 60000, "value": 5.0}]
    assert pm.sustained_exceedance(gap, 4.5, dwell_minutes=10, gap_minutes=3)["exceeded"] is False

    # 乱序输入应排序后判断
    unordered = list(reversed(pts))
    assert pm.sustained_exceedance(unordered, 4.5, dwell_minutes=10)["exceeded"] is True


def test_evaluate_series_explicit_stop_dwell_and_shadow():
    rows = [
        {"tsMs": _ms(f"2026-08-13 02:{m:02d}:00"), "value": 0.15,
         "ctx": {"run_state": 0}}
        for m in range(0, 6)
    ]
    res = pm.evaluate_series(rows, _device(), metric="VIB", mode_override="enforce")
    assert len(res["kept"]) == 0
    assert res["excluded"] and res["excluded"][0]["mask"]["mask_reason"] == "run_state_stop"
    assert res["meta"]["maskReasonCounts"].get("run_state_stop") == 6

    shadow = pm.evaluate_series(rows, _device(), metric="VIB", mode_override="shadow")
    assert len(shadow["kept"]) == 6
    assert shadow["meta"]["wouldExclude"] == 6
    assert shadow["meta"]["mode"] == "shadow"


def test_evaluate_series_short_stop_is_suspected_not_excluded():
    rows = [
        {"tsMs": _ms(f"2026-08-13 02:{m:02d}:00"), "value": 0.15,
         "ctx": {"run_state": 0}}
        for m in range(0, 4)  # 跨度 3 分钟 < dwell 5 分钟
    ]
    res = pm.evaluate_series(rows, _device(), metric="VIB", mode_override="enforce")
    assert len(res["kept"]) == 4
    assert res["meta"]["excluded"] == 0
    assert res["meta"]["suspectedCount"] == 4


def test_evaluate_series_legacy_null_stop_like_excluded():
    rows = [
        {"tsMs": _ms(f"2026-08-13 03:{m:02d}:00"), "value": 0.15,
         "ctx": {"run_state": None, "speed_rpm": 0.0, "current_a": 0.4,
                 "vib_mm_s": 0.15, "temp_c": 38.0}}
        for m in range(0, 6)
    ]
    res = pm.evaluate_series(rows, _device(), metric="VIB", mode_override="enforce")
    assert len(res["kept"]) == 0
    assert res["excluded"][0]["mask"]["mask_reason"] == "legacy_null_stop_like"
    assert res["excluded"][0]["mask"]["mask_source"] == "stop_like"


def test_calendar_coarse_decision_buffer_and_fail_open():
    dev = _device()
    fake = _work_order_query()
    view = pm.calendar_view(
        dev, date(2026, 8, 13), mes_query=fake, device_map={dev["uid"]: dev},
        use_cache=False,
    )
    assert view["known"] is True and view["production_day"] is True
    assert view["shifts"] == ["A", "B"]

    # 生产时段内正常生产
    prod = pm.evaluate_timestamp(_ms("2026-08-13 09:00:00"), dev, calendar=view)
    assert prod["is_production"] is True and prod["status"] == "production"
    # 班次边界工艺缓冲：只降置信度/标注，不硬排除
    buf = pm.evaluate_timestamp(_ms("2026-08-13 06:00:00"), dev, calendar=view)
    assert buf["is_production"] is True and buf["transition_buffer"] is True
    assert buf["status"] == "transition_buffer"
    # 非排产时段硬排除
    night = pm.evaluate_timestamp(_ms("2026-08-13 23:00:00"), dev, calendar=view)
    assert night["is_production"] is False and night["mask_reason"] == "scheduled_nonprod"

    # 非生产日（无工单）整体非生产
    sunday = pm.calendar_view(
        dev, date(2026, 8, 16), mes_query=lambda sql, params=None: [],
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    assert sunday["known"] is True and sunday["production_day"] is False
    dec = pm.evaluate_timestamp(_ms("2026-08-16 09:00:00"), dev, calendar=sunday)
    assert dec["is_production"] is False

    # 日历查询失败 → fail-open，不误屏蔽
    def boom(sql, params=None):
        raise RuntimeError("mes down")

    unknown = pm.calendar_view(
        dev, date(2026, 8, 13), mes_query=boom,
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    assert unknown["known"] is False
    safe = pm.evaluate_timestamp(_ms("2026-08-13 09:00:00"), dev, calendar=unknown)
    assert safe["is_production"] is True


def test_calendar_default_weekday_rule_without_mes():
    dev = _device()
    # 2026-12-04 周五、12-05 周六、12-06 周日；不传 mes_query 时走默认工作日规则
    fri = pm.calendar_view(dev, date(2026, 12, 4), overrides=[], use_cache=False)
    sat = pm.calendar_view(dev, date(2026, 12, 5), overrides=[], use_cache=False)
    sun = pm.calendar_view(dev, date(2026, 12, 6), overrides=[], use_cache=False)
    assert fri["known"] is True and fri["production_day"] is True
    assert fri["calendar_source"] == "weekday_rule"
    assert fri["shifts"] == [] and fri["windows"] == []
    assert sat["production_day"] is False and sun["production_day"] is False
    assert pm.day_decision(dev, date(2026, 12, 4), calendar=fri,
                           device_map={dev["uid"]: dev})["is_production"] is True
    assert pm.day_decision(dev, date(2026, 12, 5), calendar=sat,
                           device_map={dev["uid"]: dev})["is_production"] is False


def test_day_decision_production_day_is_production():
    dev = _device()
    view = pm.calendar_view(
        dev, date(2026, 8, 13), mes_query=_work_order_query(),
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    dec = pm.day_decision(dev, date(2026, 8, 13), calendar=view)
    assert dec["is_production"] is True
    assert dec["status"] == "production"


def test_calendar_device_line_unknown_fail_open():
    dev = _device(line_name="")
    view = pm.calendar_view(
        dev, date(2026, 8, 13), mes_query=_work_order_query(), device_map={},
        use_cache=False,
    )
    assert view["known"] is False and view["reason"] == "device_line_unknown"
    assert pm.evaluate_timestamp(_ms("2026-08-13 09:00:00"), dev, calendar=view)["is_production"] is True


def test_windows_override_calendar_and_day_decision_full_day_mask():
    dev = _device()
    day_win = {
        "scope": "device", "equipment_id": dev["uid"], "area_name": "测试区域",
        "start_ms": _ms("2026-08-13 00:00:00"), "end_ms": _ms("2026-08-13 23:59:59"),
        "reason_code": "maintenance", "source": "manual",
    }
    view = pm.calendar_view(
        dev, date(2026, 8, 13), mes_query=_work_order_query(),
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    dec = pm.evaluate_timestamp(
        _ms("2026-08-13 09:00:00"), dev, calendar=view, windows=[day_win],
    )
    assert dec["is_production"] is False
    assert dec["mask_reason"] == "device_window" and dec["mask_source"] == "manual"

    day = pm.day_decision(
        dev, date(2026, 8, 13), calendar=view, windows=[day_win],
        device_map={dev["uid"]: dev}, mode_override="enforce",
    )
    assert day["is_production"] is False and day["mask_reason"] == "device_window"

    # 区域窗口只匹配同区域，不会误伤其它区域设备
    other = _device(uid="AREA/SYS/OTHER", area_name="其他区域")
    area_win = dict(day_win, scope="area", equipment_id="")
    assert pm.evaluate_timestamp(
        _ms("2026-08-13 09:00:00"), other, calendar=view, windows=[area_win],
    )["is_production"] is True


def test_day_decision_shadow_does_not_exclude():
    dev = _device()
    view = {"known": True, "production_day": False, "shifts": [], "windows": [],
            "use_shift_windows": False, "date": "2026-08-16"}
    dec = pm.day_decision(
        dev, date(2026, 8, 16), calendar=view, mode_override="shadow",
    )
    assert dec["is_production"] is True
    assert dec["would_exclude"] is True
    assert dec["shadow_mask_reason"] == "scheduled_nonprod"


def test_mqtt_build_row_inherits_run_state_for_temp_only_row():
    path = ROOT / "poc_demo_data" / "mqtt_to_tdengine.py"
    spec = importlib.util.spec_from_file_location("_test_mqtt_mod", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    idx = mod.COLUMN_NAMES.index("run_state")
    row = mod.build_row(1000, {"temp_c": 30.0}, {"温度"}, inherited_run_state=1)
    cells = row[1:-1].split(",")
    assert cells[idx] == "1"
    row0 = mod.build_row(1000, {"temp_c": 30.0}, {"温度"}, inherited_run_state=0)
    assert row0[1:-1].split(",")[idx] == "0"
    row_none = mod.build_row(1000, {"temp_c": 30.0}, {"温度"})
    assert row_none[1:-1].split(",")[idx] == "NULL"
