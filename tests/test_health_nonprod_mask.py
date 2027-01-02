# -*- coding: utf-8 -*-
"""PF-01 接入健康 ETL / 巡检 / TS / 快照读路径的回归测试（不连库）。"""
from __future__ import annotations

from datetime import date

from services import equipment as EQ
from services import health_daily_etl as E
from services import health_snapshot as HS
from services import inspect_scanners as S
from services import production_mask as pm
from services import ts_anomaly as T


def _device(**over):
    base = {
        "physical_key": "AREA|SYS|DEV1",
        "subtable_name": "d_dev1",
        "system_kind": "EXHAUST",
        "columns": ["vib_mm_s", "bearing_temp_c"],
        "device_code": "DEV1",
        "device_name": "测试设备",
        "area_name": "测试区域",
    }
    base.update(over)
    return base


def _rules():
    return {
        "metric_columns": {"VIB": "vib_mm_s", "BRG": "bearing_temp_c", "TMP": "temp_c"},
        "defaults": {
            "VIB": {"unit": "mm/s", "limit": {"mode": "absolute", "high": 4.5}},
            "BRG": {"unit": "℃", "limit": {"mode": "absolute", "high": 70}},
            "TMP": {"unit": "℃", "limit": {"mode": "absolute", "high": 75}},
        },
        "system_kind_overrides": {},
        "device_overrides": {},
    }


def _aggs(value: float):
    days = {f"2026-08-{d:02d}": value for d in range(6, 13)}
    by_day = {day: {"d_dev1": {"value": val, "n": 960}} for day, val in days.items()}
    return {"VIB": by_day}


def test_load_aggregates_disables_idle_fallback_when_mask_enabled():
    sqls: list[str] = []

    def fake(sql: str):
        sqls.append(sql)
        if "tbname IN" in sql:
            return [{"tbname": "d_idle", "v": 40.0, "n": 10}]
        return [{"tbname": "d_run", "v": 3.0, "n": 10}]

    out, notes = E._load_aggregates(
        ["TMP"], [date(2026, 8, 12)], {"idle_metrics": ["TMP"]},
        td_query=fake, subtables=["d_run", "d_idle"], nonprod_enabled=True,
    )
    assert all("tbname IN" not in sql for sql in sqls)
    assert "d_idle" not in out["TMP"]["2026-08-12"]
    assert any("跳过停机样本回退" in n for n in notes)


def test_plan_skips_nonproduction_device_and_reports_observability(monkeypatch):
    monkeypatch.setattr(pm, "day_decision", lambda *a, **k: {
        "mode": "enforce", "is_production": False, "status": "non_production",
        "mask_reason": "scheduled_nonprod", "mask_source": "calendar",
        "mask_confidence": 0.95, "would_exclude": True,
        "transition_buffer": False, "calendar_known": True,
    })
    monkeypatch.setattr(pm, "load_windows_in_range", lambda *a, **k: [])
    out = E.plan(
        {"target_date": "2026-08-12", "nonprod_mask": True},
        devices=[_device()], rules=_rules(), aggregates=_aggs(3.0),
    )
    assert out["rows"] == []
    assert out["nonProductionDevices"] == ["AREA/SYS/DEV1"]
    assert out["nonProductionCount"] == 1
    assert out["skipped"][0]["reason"] == "非生产时段已排除"
    assert out["skipped"][0]["mask_reason"] == "scheduled_nonprod"
    assert out["maskEnabled"] is True


def test_plan_sustained_exceedance_probe_controls_alarm(monkeypatch):
    monkeypatch.setattr(pm, "day_decision", lambda *a, **k: {
        "mode": "enforce", "is_production": True, "status": "production",
        "mask_reason": None, "mask_source": None, "mask_confidence": None,
        "would_exclude": False, "transition_buffer": False, "calendar_known": True,
    })
    monkeypatch.setattr(pm, "load_windows_in_range", lambda *a, **k: [])

    # 单点毛刺：max > threshold 但持续时间不足 → 不写 active 故障窗口
    spike = lambda sub, metric, col, target, threshold, params: {
        "exceeded": False, "duration_minutes": 0.0, "exceeded_samples": 1,
    }
    out = E.plan(
        {"target_date": "2026-08-12", "nonprod_mask": True},
        devices=[_device()], rules=_rules(), aggregates=_aggs(5.0),
        exceedance_probe=spike,
    )
    row = out["rows"][0]
    assert row["failure_window"] == "暂不预警"
    assert row["mask_meta"]["sustainedExceeded"] is False
    assert row["mask_meta"]["evaluationVersion"] == "health-v1-mask-v1"

    # 持续超阈值 → 保留故障窗口
    sustained = lambda sub, metric, col, target, threshold, params: {
        "exceeded": True, "duration_minutes": 12.0, "exceeded_samples": 13,
    }
    out2 = E.plan(
        {"target_date": "2026-08-12", "nonprod_mask": True},
        devices=[_device()], rules=_rules(), aggregates=_aggs(5.0),
        exceedance_probe=sustained,
    )
    row2 = out2["rows"][0]
    assert row2["failure_window"].startswith("2026-08-12")
    assert row2["mask_meta"]["sustainedExceeded"] is True


def test_scan_equipment_skips_nonproduction_and_exposes_mask_payload():
    base = {
        "equipment": "D1", "name": "设备1", "line": "涂装车间", "station": "区域",
        "score": 95.0, "current": 50.0, "threshold": 45.0, "unit": "℃",
        "metric": "温度", "cause": "磨损",
    }
    res = S.scan_equipment({}, health={
        "snapshotDate": "2026-08-13",
        "latest": [
            {**base, "equipment": "NONPROD", "exceeded": True,
             "productionStatus": "non_production", "maskReason": "scheduled_nonprod"},
            {**base, "equipment": "PROD", "exceeded": True,
             "productionStatus": "production", "maskReason": "transition_buffer",
             "maskSource": "calendar", "activeSamples": 800, "excludedSamples": 20,
             "usedFallbackMetric": True, "maskVersion": "nonprod-mask-v1",
             "calendarSource": "manual_override",
             "manualOverride": {"id": 5, "productionDay": True}}, 
        ],
    })
    assert res["nonProductionSkipped"] == 1
    assert [f["subject"] for f in res["findings"]] == ["PROD"]
    payload = res["findings"][0]["payload"]
    assert payload["maskReason"] == "transition_buffer"
    assert payload["activeSamples"] == 800
    assert payload["usedFallbackMetric"] is True
    assert payload["calendarSource"] == "manual_override"
    assert payload["manualOverride"]["id"] == 5


def test_snapshot_breakdown_roundtrip_exposes_mask_fields():
    data = {
        "snapshotDate": "2026-08-13",
        "latest": [{
            "equipment": "E1", "score": 88.0, "metric": "振动 mm/s",
            "current": 2.0, "threshold": 4.5, "window": "暂不预警",
            "maintain": "计划保养", "cause": "设备磨损", "confidence": 0.9,
            "scoreVersion": "health-v1", "scoreLegacy": None,
            "scoreBreakdown": {
                "version": "health-v1", "weights": {},
                "margin": {"score": 100.0, "weighted": 60.0},
                "trend": {"score": 80.0, "weighted": 20.0},
                "window": {"score": 100.0, "weighted": 15.0},
                "total": 88.0,
            },
        }],
    }
    mask = {
        "maskVersion": "nonprod-mask-v1",
        "evaluationVersion": "health-v1-mask-v1",
        "productionStatus": "production",
        "maskReason": "transition_buffer",
        "maskSource": "calendar",
        "maskConfidence": 0.75,
        "transitionBuffer": True,
        "usedFallbackMetric": False,
        "activeSamples": 800,
        "excludedSamples": 25,
    }
    rows = HS._rows_from_health(data, mask_meta={"E1": mask})
    assert "mask" in rows[0]["breakdown"]
    encoded = EQ._encode({
        "equipment_id": "E1", "health_score": 88.0, "score_margin": 100.0,
        "score_trend": 80.0, "score_window": 100.0, "score_version": "health-v1",
        "degrade_metric": "振动 mm/s", "current_value": 2.0, "threshold_value": 4.5,
        "failure_window": "暂不预警", "maintain_window": "计划保养",
        "root_cause_cat": "设备磨损", "confidence": 0.9,
        "snapshot_date": "2026-08-13",
        "breakdown": rows[0]["breakdown"],
    }, {})
    assert encoded["productionStatus"] == "production"
    assert encoded["maskReason"] == "transition_buffer"
    assert encoded["transitionBuffer"] is True
    assert encoded["activeSamples"] == 800 and encoded["excludedSamples"] == 25
    assert encoded["evaluationVersion"] == "health-v1-mask-v1"


class _FakeTd:
    @staticmethod
    def latest_ts(source, run_state=None):
        return 1_786_583_400_000

    @staticmethod
    def batch_raw_window(source, window, cols, **kwargs):
        # 6 个分钟点，run_state=0（停机段）→ dwell=5 分钟应整段排除
        start = 1_786_583_000_000
        return {"d_x": {"temp_c": [
            {"tsMs": start + i * 60_000, "value": 35.0,
             "ctx": {"run_state": 0, "speed_rpm": 0.0, "current_a": 0.4,
                     "vib_mm_s": 0.15, "temp_c": 35.0}}
            for i in range(6)
        ]}}

    @staticmethod
    def hourly_window(source, window, cols, **kwargs):
        return {}


def test_ts_scan_skips_window_when_all_rows_nonproduction(monkeypatch):
    monkeypatch.setattr(T, "td", _FakeTd)
    monkeypatch.setattr(T, "entity_meta", lambda entity: {
        "entity": entity, "uid": "A/S/EAU1", "device_code": "EAU1",
        "device_name": "排风机", "area_name": "面漆喷房", "system_kind": "EXHAUST",
    })
    monkeypatch.setattr(T, "_param_meta", lambda entity, col: {
        "label": "温度", "unit": "℃", "metric": "TMP", "device": {},
    })
    monkeypatch.setattr(pm, "load_windows_in_range", lambda *a, **k: [])
    monkeypatch.setattr(pm, "calendar_view", lambda *a, **k: {"known": False})
    called = {"detect": 0}

    def fake_detect(*a, **k):
        called["detect"] += 1
        return {"summary": {"counts": {}}, "segments": [], "points": []}

    monkeypatch.setattr(T.jac_ts_anomaly, "detect_series", fake_detect)
    res = T.scan_window({
        "start": "2026-08-13 02:00:00", "end": "2026-08-13 03:00:00",
        "window_minutes": 60, "baseline_hours": 24, "metrics": ["TMP"],
        "methods": ["limit"], "nonprod_mask": True,
    })
    assert called["detect"] == 0
    assert res["findings"] == []
    assert res["mask"]["skippedNonProduction"] == 1
    assert res["mask"]["maskedSamples"] >= 0
