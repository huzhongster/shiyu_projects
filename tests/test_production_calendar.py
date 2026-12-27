# -*- coding: utf-8 -*-
"""生产日/非生产日手动覆盖：规则优先级、CRUD、重算与全链路元数据。"""
from __future__ import annotations

from datetime import date, datetime
from contextlib import contextmanager

import pytest

from core.api_errors import ApiError
from services import production_calendar as PC
from services import production_mask as PM
from services import equipment as EQ
from services import health_daily_etl as E
from services import ts_anomaly as T

ACTOR = {
    "uid": "qa-cal", "name": "质量工程", "role": "quality",
    "permissions": ["warning:silence", "warning:confirm", "warning:dispatch"],
}
NO_PERM_ACTOR = {"uid": "viewer", "name": "只读", "role": "supplier", "permissions": []}


def _device(uid="AREA/SYS/DEV1", **over):
    base = {
        "uid": uid, "device_code": "DEV1", "area_name": "区域A",
        "line_name": "涂装车间", "system_kind": "EXHAUST", "device_class": "EAU",
    }
    base.update(over)
    return base


def _ov(scope, day="2026-08-16", **over):
    row = {
        "id": 1, "day": day, "scope": scope, "status": "active",
        "production_day": 0, "reason_code": "manual_adjust",
        "target_key": "*", "line_name": "", "area_name": "", "equipment_id": "",
        "created_by_name": "tester", "updated_by_name": "tester",
        "updated_at": datetime(2026, 8, 16, 10, 0, 0),
        "created_at": datetime(2026, 8, 16, 10, 0, 0),
    }
    row.update(over)
    return row


# ============================================================
# 纯规则：粒度优先级 / 日期 / 窗口优先级
# ============================================================
def test_resolve_override_priority_device_area_line_global():
    dev = _device()
    rows = [
        _ov("global", id=1, production_day=0),
        _ov("line", id=2, target_key="涂装车间", line_name="涂装车间", production_day=1),
        _ov("area", id=3, target_key="区域A", area_name="区域A", production_day=0),
        _ov("device", id=4, target_key=dev["uid"], equipment_id=dev["uid"], production_day=1),
    ]
    got = PC.resolve_override(dev, date(2026, 8, 16), rows)
    assert got and got["id"] == 4 and got["productionDay"] is True
    # 去掉设备级 → 区域级
    got = PC.resolve_override(dev, date(2026, 8, 16), rows[:3])
    assert got and got["id"] == 3 and got["productionDay"] is False
    # 去掉区域级 → 产线级
    got = PC.resolve_override(dev, date(2026, 8, 16), [rows[0], rows[1]])
    assert got and got["id"] == 2 and got["productionDay"] is True
    # 只有全厂 → 全厂
    got = PC.resolve_override(dev, date(2026, 8, 16), [rows[0]])
    assert got and got["id"] == 1 and got["productionDay"] is False


def test_resolve_override_ignores_revoked_other_day_and_unknown_target_scope():
    dev = _device()
    rows = [
        _ov("global", id=1, status="revoked"),
        _ov("global", id=2, day="2026-08-15"),
        _ov("line", id=3, target_key="其他产线", line_name="其他产线", production_day=1),
    ]
    assert PC.resolve_override(dev, date(2026, 8, 16), rows) is None
    # 无产线设备仍可命中设备级/全厂级，跳过产线级
    dev_no_line = _device(uid="X/Y/Z", line_name="")
    rows.append(_ov("line", id=4, target_key="涂装车间", line_name="涂装车间", production_day=1))
    assert PC.resolve_override(dev_no_line, date(2026, 8, 16), rows) is None
    rows.append(_ov("device", id=5, equipment_id="X/Y/Z", target_key="X/Y/Z", production_day=0))
    assert PC.resolve_override(dev_no_line, date(2026, 8, 16), rows)["id"] == 5


def test_calendar_view_manual_override_overrides_mes_and_works_without_line():
    dev = _device()
    ovs = [_ov("device", id=7, equipment_id=dev["uid"], target_key=dev["uid"])]
    view = PM.calendar_view(
        dev, date(2026, 8, 16), overrides=ovs,
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    assert view["calendar_source"] == "manual_override"
    assert view["production_day"] is False and view["known"] is True
    assert view["shifts"] == [] and view["windows"] == []
    assert view["override"]["id"] == 7

    # MES 不可用也已被覆盖为已知
    def boom(sql, params=None):
        raise RuntimeError("mes down")

    view2 = PM.calendar_view(
        dev, date(2026, 8, 16), mes_query=boom, overrides=ovs,
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    assert view2["known"] is True and view2["calendar_source"] == "manual_override"

    # 设备产线未知也能命中全厂覆盖
    dev_no_line = _device(line_name="")
    view3 = PM.calendar_view(
        dev_no_line, date(2026, 8, 16), overrides=[_ov("global", id=8)],
        device_map={dev_no_line["uid"]: dev_no_line}, use_cache=False,
    )
    assert view3["known"] is True and view3["production_day"] is False

    dec = PM.day_decision(dev, date(2026, 8, 16), calendar=view,
                          device_map={dev["uid"]: dev}, mode_override="enforce")
    assert dec["is_production"] is False
    assert dec["mask_reason"] == "manual_nonprod"
    assert dec["mask_source"] == "manual_override"
    assert dec["mask_confidence"] == 1.0
    assert dec["calendar_source"] == "manual_override"
    assert dec["override"]["id"] == 7

    # 手动生产日：全天生产、metadata 透出，不被 MES 无工单影响
    view_prod = PM.calendar_view(
        dev, date(2026, 8, 16),
        overrides=[_ov("global", id=9, production_day=1, reason_code="production")],
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    dec_prod = PM.evaluate_timestamp(
        PM._local_to_ms(PM._local_dt("2026-08-16 23:00:00")), dev, calendar=view_prod,
    )
    assert dec_prod["is_production"] is True
    assert dec_prod["calendar_source"] == "manual_override"
    assert dec_prod["override"]["id"] == 9


def test_explicit_window_still_beats_manual_production_override():
    dev = _device()
    view = PM.calendar_view(
        dev, date(2026, 8, 16),
        overrides=[_ov("global", id=1, production_day=1, reason_code="production")],
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    day_win = {
        "scope": "area", "area_name": dev["area_name"],
        "start_ms": PM._local_to_ms(PM._local_dt("2026-08-16 00:00:00")),
        "end_ms": PM._local_to_ms(PM._local_dt("2026-08-16 23:59:59")),
        "source": "manual",
    }
    dec = PM.evaluate_timestamp(
        PM._local_to_ms(PM._local_dt("2026-08-16 10:00:00")),
        dev, calendar=view, windows=[day_win],
    )
    assert dec["is_production"] is False
    assert dec["mask_reason"] == "area_silence"
    day = PM.day_decision(
        dev, date(2026, 8, 16), calendar=view, windows=[day_win],
        device_map={dev["uid"]: dev}, mode_override="enforce",
    )
    assert day["is_production"] is False and day["mask_reason"] == "area_silence"


def test_manual_nonprod_preserved_in_series_and_shadow_mode():
    rows = [
        {"tsMs": PM._local_to_ms(PM._local_dt(f"2026-08-16 02:{m:02d}:00")),
         "value": 0.1, "ctx": {"run_state": 0}}
        for m in range(0, 6)
    ]
    dev = _device()
    view = PM.calendar_view(
        dev, date(2026, 8, 16),
        overrides=[_ov("global", id=1)],
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    res = PM.evaluate_series(
        rows, dev, metric="VIB", calendar=view, mode_override="enforce",
    )
    assert res["meta"]["maskReasonCounts"].get("manual_nonprod") == 6
    assert all(x["mask"]["mask_reason"] == "manual_nonprod" for x in res["excluded"])
    assert res["meta"]["manualOverrides"][0]["id"] == 1

    shadow = PM.evaluate_series(
        rows, dev, metric="VIB", calendar=view, mode_override="shadow",
    )
    assert len(shadow["kept"]) == 6
    assert shadow["meta"]["wouldExclude"] == 6


def test_off_mode_disables_manual_override(monkeypatch):
    dev = _device()
    view = PM.calendar_view(
        dev, date(2026, 8, 16), overrides=[_ov("global", id=1)],
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    dec = PM.day_decision(dev, date(2026, 8, 16), calendar=view,
                          device_map={dev["uid"]: dev}, mode_override="off")
    assert dec["is_production"] is True and dec["status"] == "production"


def test_override_cache_cleared_on_write(monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr(PC, "load_active_overrides",
                        lambda *a, **k: calls.__setitem__("n", calls["n"] + 1) or [])
    PM.clear_cache()
    cfg = PM.load_rules()
    PM._day_overrides(date(2026, 8, 16), cfg)
    PM._day_overrides(date(2026, 8, 16), cfg)
    assert calls["n"] == 1
    PM.clear_cache()
    PM._day_overrides(date(2026, 8, 16), cfg)
    assert calls["n"] == 2


# ============================================================
# 服务 CRUD / 预览（假 DAO）
# ============================================================
class FakeCursor:
    def __init__(self, db):
        self.db = db
        self._one = None
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        s = " ".join(str(sql).split())
        low = s.lower()
        params = tuple(params or ())
        if low.startswith("update") and "set status='revoked'" in low:
            oid = int(params[-1])
            row = self.db.rows.get(oid)
            if row:
                row.update({
                    "status": "revoked",
                    "revoked_by_uid": params[0], "revoked_by_name": params[1],
                    "revoked_at": params[2], "revoke_reason": params[3],
                    "updated_by_uid": params[4], "updated_by_name": params[5],
                    "updated_at": params[6],
                })
                self.rowcount = 1
        elif low.startswith("update") and "production_day=%s" in low:
            oid = int(params[7]) if len(params) > 7 else None
            row = self.db.rows.get(oid)
            if row:
                row.update({
                    "production_day": params[0], "reason_code": params[1],
                    "note": params[2], "request_id": params[3],
                    "updated_by_uid": params[4], "updated_by_name": params[5],
                    "updated_at": params[6], "status": "active",
                    "revoked_at": None, "revoke_reason": None,
                })
                self.rowcount = 1
        elif "where request_id=%s" in low:
            rid = params[0]
            self._one = next((r for r in self.db.rows.values() if r.get("request_id") == rid), None)
        elif "where day=%s and scope=%s and target_key=%s" in low:
            day, scope, key = params[:3]
            self._one = next((
                r for r in self.db.rows.values()
                if str(r.get("day")) == str(day) and r.get("scope") == scope
                and r.get("target_key") == key
            ), None)
        elif "where id=%s" in low:
            self._one = self.db.rows.get(int(params[0]))
        return self.rowcount

    def fetchone(self):
        return self._one


class FakeDB:
    def __init__(self):
        self.rows: dict[int, dict] = {}
        self.next_id = 1
        self.audits: list[tuple] = []

    def query(self, sql, params=None, limit=None):
        s = " ".join(str(sql).split()).lower()
        rows = list(self.rows.values())
        if "where day >= %s" in s:
            start, end = params[0], params[1]
            rows = [r for r in rows if start <= str(r["day"]) <= end]
        if "where day=%s" in s and "scope" not in s:
            rows = [r for r in rows if str(r["day"]) == str(params[0])]
        if "and status=%s" in s:
            st = params[-1] if "target_key" not in s else None
            if st:
                rows = [r for r in rows if r.get("status") == st]
        if "where scope=%s" in s:
            scope = params[-1]
            rows = [r for r in rows if r.get("scope") == scope]
        return [dict(r) for r in rows]

    @contextmanager
    def transaction(self):
        yield FakeCursor(self)

    def insert_id(self, cur, sql, params, dialect=None):
        oid = self.next_id
        self.next_id += 1
        row = {
            "id": oid, "day": date.fromisoformat(params[0]), "scope": params[1],
            "target_key": params[2], "line_name": params[3], "area_name": params[4],
            "equipment_id": params[5], "production_day": bool(params[6]),
            "reason_code": params[7], "note": params[8], "status": "active",
            "source": "manual", "request_id": params[9],
            "created_by_uid": params[10], "created_by_name": params[11],
            "updated_by_uid": params[12], "updated_by_name": params[13],
            "created_at": params[14], "updated_at": params[15],
            "revoked_at": None, "revoked_by_name": None, "revoke_reason": None,
        }
        self.rows[oid] = row
        return oid


@pytest.fixture
def fake_env(monkeypatch):
    db = FakeDB()
    devices = {
        "AREA/SYS/DEV1": _device(),
        "AREA/SYS/DEV2": _device("AREA/SYS/DEV2", device_code="DEV2",
                                 area_name="区域B", line_name="涂装车间"),
    }
    monkeypatch.setattr(PC, "dao_base", db)
    monkeypatch.setattr(PC, "_devices", lambda: devices)
    monkeypatch.setattr(PC, "_equipment_names", lambda: {"AREA/SYS/DEV1": "设备一"})
    monkeypatch.setattr(PC, "_mes_rows_for_day", lambda day: [])
    monkeypatch.setattr(PC, "_archive_rows_for_day", lambda day: [])
    monkeypatch.setattr(PC, "_clear_runtime_caches", lambda: None)
    monkeypatch.setattr(PC, "audit_log", type("A", (), {
        "emit": staticmethod(lambda *a, **k: db.audits.append((a, k))),
    }))
    monkeypatch.setattr(PM, "load_rules", lambda *a, **k: {})
    monkeypatch.setattr(PM, "calendar_view", lambda *a, **k: {
        "known": True, "production_day": True, "shifts": ["A"],
    })
    import core.db_driver as drv
    monkeypatch.setattr(drv, "insert_id", db.insert_id)
    return db, devices


def test_create_update_idempotent_and_revoke(fake_env):
    db, _ = fake_env
    p1 = PC.create_or_update_override(
        ACTOR, {"day": "2026-08-16", "scope": "global",
                "productionDay": False, "reasonCode": "planned_stop", "note": "停产"},
        request_id="req-1",
    )
    assert p1["idempotent"] is False and p1["changed"] == ["created"]
    assert p1["override"]["productionDay"] is False
    assert p1["override"]["status"] == "active"
    assert db.audits and db.audits[-1][1]["target"].startswith(
        "production_calendar_override:")

    # 相同 requestId 重试 → 幂等，不新增行
    p1b = PC.create_or_update_override(
        ACTOR, {"day": "2026-08-16", "scope": "global",
                "productionDay": False, "reasonCode": "planned_stop", "note": "停产"},
        request_id="req-1",
    )
    assert p1b["idempotent"] is True
    assert len(db.rows) == 1

    # 同目标更新为生产日 → 更新原记录，不新增
    p2 = PC.create_or_update_override(
        ACTOR, {"day": "2026-08-16", "scope": "global",
                "productionDay": True, "reasonCode": "production", "note": "加班"},
        request_id="req-2",
    )
    assert p2["idempotent"] is False
    assert p2["override"]["id"] == p1["override"]["id"]
    assert p2["override"]["productionDay"] is True
    assert "productionDay" in p2["changed"]
    assert len(db.rows) == 1

    rev = PC.revoke_override(p2["override"]["id"], ACTOR, reason="恢复日历")
    assert rev["override"]["status"] == "revoked"
    assert rev["idempotent"] is False
    rev2 = PC.revoke_override(p2["override"]["id"], ACTOR)
    assert rev2["idempotent"] is True


def test_create_validation_device_alias_and_permission(fake_env):
    db, _ = fake_env
    out = PC.create_or_update_override(
        ACTOR, {"day": "2026-08-16", "scope": "device",
                "equipmentId": "DEV1", "productionDay": False},
        request_id="req-dev",
    )
    assert out["override"]["equipmentId"] == "AREA/SYS/DEV1"
    assert out["override"]["lineName"] == "涂装车间"
    with pytest.raises(ApiError) as ei:
        PC.create_or_update_override(
            NO_PERM_ACTOR, {"day": "2026-08-16", "scope": "global",
                            "productionDay": False},
            request_id="req-noperm",
        )
    assert int(ei.value.code) == 40302
    with pytest.raises(ApiError):
        PC.create_or_update_override(
            ACTOR, {"day": "2026-08-16", "scope": "device",
                    "equipmentId": "UNKNOWN", "productionDay": False},
            request_id="req-bad-dev",
        )
    with pytest.raises(ApiError):
        PC.create_or_update_override(
            ACTOR, {"day": "2026-08-16", "scope": "line",
                    "lineName": "不存在产线", "productionDay": True},
            request_id="req-bad-line",
        )


def test_preview_impact_and_needs_recalc(fake_env, monkeypatch):
    db, _ = fake_env
    monkeypatch.setattr(PC, "_mes_rows_for_day", lambda day: ["AREA/SYS/DEV1", "AREA/SYS/DEV2"])
    monkeypatch.setattr(PC, "_archive_rows_for_day",
                        lambda day: ["AREA/SYS/DEV1", "AREA/SYS/DEV2"])
    prev = PC.preview_override(
        {"day": "2026-08-16", "scope": "global", "productionDay": False},
        today=date(2026, 8, 17),
    )
    assert prev["affectedDeviceCount"] == 2
    assert prev["existingRows"] == 2 and prev["existingArchiveRows"] == 2
    assert prev["needsRecalc"] is True and prev["wouldClearEmpty"] is True
    assert prev["calendarAfter"]["calendarSource"] == "manual_override"

    prev_scoped = PC.preview_override(
        {"day": "2026-08-16", "scope": "line", "lineName": "涂装车间",
         "productionDay": False},
        today=date(2026, 8, 17),
    )
    assert prev_scoped["affectedDeviceCount"] == 2
    # 未来日期不需要重算
    prev_future = PC.preview_override(
        {"day": "2026-08-20", "scope": "global", "productionDay": False},
        today=date(2026, 8, 17),
    )
    assert prev_future["needsRecalc"] is False


def test_recalculate_empty_requires_confirmation_and_clears(monkeypatch):
    import services.health_daily_etl as etl_mod
    import services.health_snapshot as hs_mod

    calls = {}
    monkeypatch.setattr(PC, "_clear_runtime_caches", lambda: None)
    monkeypatch.setattr(PC, "audit_log", type("A", (), {
        "emit": staticmethod(lambda *a, **k: calls.setdefault("audit", (a, k))),
    }))
    monkeypatch.setattr(PC, "_mes_rows_for_day", lambda day: ["D1"])
    monkeypatch.setattr(PC, "_archive_rows_for_day", lambda day: ["D1"])
    monkeypatch.setattr(etl_mod, "plan", lambda params: {
        "targetDate": params.get("target_date"), "rows": [], "skipped": [{"reason": "非生产时段已排除"}],
        "nonProductionCount": 1, "wouldExcludeCount": 0, "skipReasonCounts": {"非生产时段已排除": 1},
        "maskVersion": "nonprod-mask-v1",
    })
    def fake_persist(rows, **kw):
        calls["persist"] = (rows, kw)
        return {"written": 0, "deleted": 1, "skipped": False}

    def fake_clear(day):
        calls["clear"] = day
        return {"written": 0, "deleted": 1, "date": str(day)}

    monkeypatch.setattr(etl_mod, "persist", fake_persist)
    monkeypatch.setattr(hs_mod, "clear_date", fake_clear)

    first = PC.recalculate_health_day(
        ACTOR, {"day": "2026-08-16", "requestId": "r1", "confirmEmptyClear": False},
        now_at=datetime(2026, 8, 17, 9, 0, 0),
    )
    assert first["needsConfirmEmptyClear"] is True
    assert "persist" not in calls and "clear" not in calls

    second = PC.recalculate_health_day(
        ACTOR, {"day": "2026-08-16", "requestId": "r2", "confirmEmptyClear": True},
        now_at=datetime(2026, 8, 17, 9, 0, 0),
    )
    assert second["needsConfirmEmptyClear"] is False
    assert calls["persist"][1]["allow_empty_clear"] is True
    assert calls["persist"][1]["allow_shrink"] is True
    assert str(calls["clear"]) == "2026-08-16"
    assert calls["audit"][0][0] == "equipment.production_calendar.recalculated"


def test_recalculate_nonempty_archives_with_replace(monkeypatch):
    import services.health_daily_etl as etl_mod

    calls = {}
    monkeypatch.setattr(PC, "_clear_runtime_caches", lambda: None)
    monkeypatch.setattr(PC, "audit_log", type("A", (), {"emit": staticmethod(lambda *a, **k: None)}))
    monkeypatch.setattr(PC, "_mes_rows_for_day", lambda day: ["D1"])
    monkeypatch.setattr(PC, "_archive_rows_for_day", lambda day: ["D1"])
    monkeypatch.setattr(etl_mod, "plan", lambda params: {
        "targetDate": params.get("target_date"), "rows": [{"equipment_id": "D1"}],
        "skipped": [], "nonProductionCount": 0, "wouldExcludeCount": 0,
        "skipReasonCounts": {}, "maskVersion": "nonprod-mask-v1",
    })
    monkeypatch.setattr(etl_mod, "persist", lambda rows, **kw: {
        "written": 1, "deleted": 1, "skipped": False,
    })
    def fake_archive(day, **kw):
        calls["archive"] = (day, kw)
        return {"written": 1, "date": day}

    monkeypatch.setattr(etl_mod, "archive", fake_archive)
    out = PC.recalculate_health_day(
        ACTOR, {"day": "2026-08-16", "requestId": "r3"},
        now_at=datetime(2026, 8, 17, 9, 0, 0),
    )
    assert out["written"] == 1 and out["archiveWritten"] == 1
    assert calls["archive"][0] == date(2026, 8, 16) or str(calls["archive"][0]) == "2026-08-16"
    assert calls["archive"][1]["replace"] is True
    with pytest.raises(ApiError):
        PC.recalculate_health_day(
            ACTOR, {"day": "2026-08-20", "requestId": "r4"},
            now_at=datetime(2026, 8, 17, 9, 0, 0),
        )


# ============================================================
# 展示 / 下传：equipment / ETL / TS
# ============================================================
def test_equipment_production_calendar_marks_manual_override(monkeypatch):
    rules = {"calendar": {"enabled": True}}
    ov = _ov("global", id=5, day="2026-08-16", production_day=0, reason_code="planned_stop")
    monkeypatch.setattr(PC, "load_active_overrides", lambda *a, **k: [ov])
    monkeypatch.setattr(PM, "load_rules", lambda *a, **k: rules)
    monkeypatch.setattr(PM, "_device_lookup", lambda *a, **k: {})
    cal, snap = EQ._production_calendar(
        "2026-08-16", {"2026-08-15": [{"equipment_id": "D1"}]},
        {"D1": {"line": "涂装车间"}}, days=3,
    )
    assert cal[-1]["date"] == "2026-08-16"
    assert cal[-1]["productionDay"] is False
    assert cal[-1]["maskReason"] == "manual_nonprod"
    assert cal[-1]["calendarSource"] == "manual_override"
    assert cal[-1]["manualOverride"]["id"] == 5
    assert cal[-1]["overrideCount"] == 1
    assert snap and snap["manualOverride"]["id"] == 5


def test_etl_plan_propagates_manual_override_metadata(monkeypatch):
    monkeypatch.setattr(PM, "day_decision", lambda *a, **k: {
        "mode": "enforce", "is_production": False, "status": "non_production",
        "mask_reason": "manual_nonprod", "mask_source": "manual_override",
        "mask_confidence": 1.0, "would_exclude": True,
        "transition_buffer": False, "calendar_known": True,
        "calendar_source": "manual_override",
        "override": {"id": 3, "scope": "global", "productionDay": False,
                     "reasonCode": "planned_stop", "updatedBy": "qa"},
    })
    monkeypatch.setattr(PM, "load_windows_in_range", lambda *a, **k: [])
    out = E.plan(
        {"target_date": "2026-08-12", "nonprod_mask": True},
        devices=[{
            "physical_key": "AREA|SYS|DEV1", "subtable_name": "d_dev1",
            "system_kind": "EXHAUST", "columns": ["vib_mm_s", "bearing_temp_c"],
            "device_code": "DEV1", "device_name": "测试设备", "area_name": "测试区域",
        }],
        rules={
            "metric_columns": {"VIB": "vib_mm_s", "BRG": "bearing_temp_c", "TMP": "temp_c"},
            "defaults": {
                "VIB": {"unit": "mm/s", "limit": {"mode": "absolute", "high": 4.5}},
                "BRG": {"unit": "℃", "limit": {"mode": "absolute", "high": 70}},
                "TMP": {"unit": "℃", "limit": {"mode": "absolute", "high": 75}},
            },
            "system_kind_overrides": {}, "device_overrides": {},
        },
        aggregates={"VIB": {"2026-08-12": {"d_dev1": {"value": 3.0, "n": 960}}}},
    )
    assert out["rows"] == []
    assert out["skipped"][0]["mask_reason"] == "manual_nonprod"
    assert out["skipped"][0]["calendar_source"] == "manual_override"
    assert out["skipped"][0]["manual_override"]["id"] == 3


def test_ts_scan_mask_stats_include_manual_overrides(monkeypatch):
    # 只验证 evaluate_series → meta.manualOverrides 已传入；scan_window 的聚合逻辑简单复用
    rows = [
        {"tsMs": PM._local_to_ms(PM._local_dt(f"2026-08-16 02:{m:02d}:00")),
         "value": 3.0}
        for m in range(0, 5)
    ]
    dev = _device()
    view = PM.calendar_view(
        dev, date(2026, 8, 16),
        overrides=[_ov("global", id=11)],
        device_map={dev["uid"]: dev}, use_cache=False,
    )
    res = PM.evaluate_series(rows, dev, metric="VIB", calendar=view,
                             mode_override="enforce")
    assert res["meta"]["manualOverrides"]
    assert res["meta"]["manualOverrides"][0]["id"] == 11
    assert "manual_nonprod" in res["meta"]["maskReasonCounts"]


def test_schema_registers_override_table():
    from db_schema import expected_tables
    from dao import base as dao_base
    assert "jac_production_calendar_override" in expected_tables()
    assert "jac_production_calendar_override" in dao_base.ALLOWED_TABLES


def test_health_snapshot_replace_and_clear_date(monkeypatch):
    from contextlib import contextmanager
    from services import health_snapshot as HS

    calls: list[tuple] = []

    class Cur:
        rowcount = 2
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
        def execute(self, sql, params=None):
            calls.append(("exec", " ".join(str(sql).split()), params))
            self.rowcount = 2
        def executemany(self, sql, rows):
            calls.append(("many", " ".join(str(sql).split()), list(rows)))

    @contextmanager
    def fake_tx():
        yield Cur()

    monkeypatch.setattr(HS.dao_base, "transaction", fake_tx)
    monkeypatch.setattr(HS, "clear_prefix", lambda *a: None)
    out = HS._insert_rows(
        [{"snapshot_date": "2026-08-16", "equipment_id": "D1"}],
        run_id="R1", replace_date="2026-08-16",
    )
    assert out == 1
    assert calls[0][0] == "exec" and "DELETE FROM jac_health_score_snapshot" in calls[0][1]
    assert calls[1][0] == "many"
    calls.clear()
    cleared = HS.clear_date("2026-08-16")
    assert cleared["deleted"] == 2 and cleared["written"] == 0
    assert calls[0][1].lower().startswith("delete from jac_health_score_snapshot")


def test_equipment_calendar_keeps_cleared_latest_day_visible(monkeypatch):
    from datetime import datetime as dt
    monkeypatch.setattr(PC, "load_active_overrides", lambda *a, **k: [])
    monkeypatch.setattr(PM, "load_rules", lambda *a, **k: {"calendar": {"enabled": True}})
    monkeypatch.setattr(PM, "_device_lookup", lambda *a, **k: {})
    monkeypatch.setattr(EQ, "now", lambda: dt(2026, 8, 17, 10, 0, 0))
    cal, snap = EQ._production_calendar(
        "2026-08-15", {"2026-08-15": [{"equipment_id": "D1"}]},
        {"D1": {"line": "涂装车间"}}, days=3,
    )
    assert cal[-1]["date"] == "2026-08-17"
    assert [x["date"] for x in cal] == ["2026-08-15", "2026-08-16", "2026-08-17"]
    assert snap and snap["date"] == "2026-08-15"


def test_production_calendar_routes_registered(openapi):
    paths = openapi.get("paths", {})
    assert "/api/v1/equipment/production-calendar/options" in paths
    assert {"get", "post"} <= set(paths.get("/api/v1/equipment/production-calendar/overrides", {}))
    assert "post" in paths.get("/api/v1/equipment/production-calendar/overrides/preview", {})
    assert "post" in paths.get("/api/v1/equipment/production-calendar/overrides/{override_id}/revoke", {})
    assert "post" in paths.get("/api/v1/equipment/production-calendar/recalculate", {})
