# -*- coding: utf-8 -*-
"""PF-01 P1 非生产候选池/确认驳回（纯影子）单元测试。"""
from __future__ import annotations

from pathlib import Path

from services import nonprod_learning as L

ACTOR = {
    "uid": "qa-1", "name": "质量工程", "role": "quality",
    "permissions": ["warning:silence", "warning:confirm", "warning:dispatch"],
}


def test_score_candidate_is_explainable_and_bounded():
    conf, features = L._score_candidate(
        reason_code="non_production", repeat_count=3,
        manual_silence_overlap=True, out_of_shift=1.0,
        weights={},
    )
    assert 0.0 <= conf <= 1.0 and conf > 0.8
    names = {f["name"] for f in features}
    assert names == {
        "reason_non_production", "repeat_false_positive",
        "manual_silence_overlap", "out_of_shift_pattern",
    }
    for f in features:
        assert {"name", "value", "raw", "weight", "contribution", "note"} <= set(f)
    low, _ = L._score_candidate(
        reason_code="sensor_fault", repeat_count=0,
        manual_silence_overlap=False, out_of_shift=0.0, weights={},
    )
    assert low < conf


def test_build_candidates_creates_shadow_open_candidate(monkeypatch):
    inserted: list[tuple] = []

    monkeypatch.setattr(L.dao_base, "query", lambda *a, **k: [])
    monkeypatch.setattr(L.dao_base, "execute", lambda sql, params=None: inserted.append((sql, params)) or 1)
    monkeypatch.setattr(L, "_manual_silence_overlap", lambda *a, **k: [])
    monkeypatch.setattr(L.pm, "normalize_device", lambda *a, **k: {"line_name": "涂装车间"})
    disposition = {
        "ticketNo": "WT-1", "alarmId": "ALM-1", "kind": "equipment",
        "deviceCode": "D1", "areaName": "面漆喷房排风",
        "windowStart": "2026-08-13 02:00:00", "windowEnd": "2026-08-13 03:00:00",
        "closeType": "误报", "reasonCode": "non_production", "note": "夜里停机",
        "closedByName": "张三", "closedAt": "2026-08-13 08:00:00",
        "isLegacy": False, "evidence": {"equipment": "D1"},
    }
    res = L.build_candidates(
        dispositions=[disposition], calendar_eval=lambda *a: 1.0,
        now_at="2026-08-14 00:00:00",
    )
    assert res["shadowOnly"] is True
    assert res["scanned"] == 1 and res["created"] == 1 and res["errors"] == 0
    assert inserted
    sql, params = inserted[0]
    assert "INSERT INTO jac_equipment_nonprod_window" in sql
    assert "'open'" in sql and "'ai_candidate'" in sql
    assert params[0] == "device" and params[1] == "D1"
    assert params[8] and "reason_non_production" in params[8]
    assert params[9] and "WT-1" in params[9]
    assert 0 < float(params[7]) <= 1


def _row(status="open", scope="device"):
    return {
        "id": 7, "scope": scope, "equipment_id": "D1" if scope == "device" else "",
        "area_name": "面漆喷房排风", "line_name": "涂装车间",
        "window_start_at": "2026-08-13 02:00:00",
        "window_end_at": "2026-08-13 03:00:00",
        "source": "ai_candidate", "reason_code": "non_production",
        "confidence": 0.8, "features_json": "{}", "evidence_json": "{}",
        "status": status, "model_version": "nonprod-shadow-v1",
        "silence_id": None, "reviewed_by_uid": None, "reviewed_by_name": None,
        "reviewed_at": None, "created_at": "2026-08-14 00:00:00",
        "updated_at": "2026-08-14 00:00:00",
    }


def test_confirm_device_candidate_updates_window_only(monkeypatch):
    row = _row("open", "device")
    calls: list[tuple] = []
    monkeypatch.setattr(L.dao_base, "query_one", lambda *a, **k: row)
    monkeypatch.setattr(L.dao_base, "execute", lambda sql, params=None: calls.append((sql, params)) or 1)
    monkeypatch.setattr(L, "get_candidate", lambda cid: {
        **L._candidate_dto(row), "status": "confirmed",
        "reviewedByName": ACTOR["name"], "silenceId": None,
    })
    out = L.confirm_candidate(7, ACTOR)
    assert out["status"] == "confirmed"
    assert out["silenceId"] is None
    assert any("status='confirmed'" in sql and "silence_id=%s" in sql for sql, _ in calls)
    assert all("jac_area_silence" not in sql for sql, _ in calls), "设备级确认不得写区域静默"


def test_confirm_area_candidate_creates_ai_silence(monkeypatch):
    row = _row("open", "area")
    calls: list[tuple] = []
    silence_calls: list[dict] = []
    monkeypatch.setattr(L.dao_base, "query_one", lambda *a, **k: row)
    monkeypatch.setattr(L.dao_base, "execute", lambda sql, params=None: calls.append((sql, params)) or 1)
    monkeypatch.setattr(L, "get_candidate", lambda cid: {
        **L._candidate_dto(row), "status": "confirmed", "silenceId": 99,
    })

    def fake_create(area, actor, **kwargs):
        silence_calls.append({"area": area, "actor": actor, **kwargs})
        return {"id": 99, "affected": 2}

    monkeypatch.setattr(
        "services.warning_silence.create_silence", fake_create,
    )
    out = L.confirm_candidate(7, ACTOR, request_id="req-1")
    assert out["silenceId"] == 99
    assert silence_calls and silence_calls[0]["source"] == "ai_candidate"
    assert silence_calls[0]["area"] == "面漆喷房排风"
    assert silence_calls[0]["reason_code"] == "planned_stop"
    assert any("status='confirmed'" in sql and params and params[0] == 99 for sql, params in calls)


def test_reject_candidate_keeps_negative_sample(monkeypatch):
    row = _row("open", "device")
    calls: list[tuple] = []
    monkeypatch.setattr(L.dao_base, "query_one", lambda *a, **k: row)
    monkeypatch.setattr(L.dao_base, "execute", lambda sql, params=None: calls.append((sql, params)) or 1)
    monkeypatch.setattr(L, "get_candidate", lambda cid: {
        **L._candidate_dto(row), "status": "rejected",
        "evidence": {"rejectReason": "不是停机"},
    })
    out = L.reject_candidate(7, ACTOR, reason="不是停机")
    assert out["status"] == "rejected"
    assert any("status='rejected'" in sql for sql, _ in calls)
    assert calls[0][1][0] and "rejectReason" in calls[0][1][0]
