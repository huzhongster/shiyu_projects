# -*- coding: utf-8 -*-
"""tests/test_ts_chart.py —— AI 问答图表 DTO 的有界性与元数据提取。"""
from __future__ import annotations

import json

from services import ts_chart


def _fake_detect(*args, **kwargs):
    samples = [{"tsMs": 1_786_000_000_000 + i * 60_000, "value": 50.0 + i * 0.01}
               for i in range(2500)]
    points = [
        {"tsMs": 1_786_000_000_000 + i * 60_000, "value": 60.0, "type": "limit_high",
         "level": "红灯", "ruleCode": "TS-LIMIT-HIGH", "time": "2026-08-07 00:00:00"}
        for i in range(300)
    ]
    segments = [
        {"type": "limit_high", "startMs": 1_786_000_000_000, "endMs": 1_786_000_600_000,
         "minutes": 1.0, "peak": 60.0, "level": "红灯", "ruleCode": "TS-LIMIT-HIGH",
         "start": "2026-08-07 00:00:00", "end": "2026-08-07 00:01:00", "detail": "x"}
        for _ in range(120)
    ]
    return {
        "entity": "d_x", "param": "bearing_temp_c", "label": "轴承温度", "unit": "℃",
        "window": {"startMs": 1_786_000_000_000, "stopMs": 1_786_150_000_000,
                   "start": "2026-08-07 00:00:00", "stop": "2026-08-08 17:46:40",
                   "spanHours": 41.67},
        "dataWindow": {"firstTsMs": 1_786_000_000_000, "lastTsMs": 1_786_150_000_000,
                       "firstAt": "2026-08-07 00:00:00", "lastAt": "2026-08-08 17:46:40"},
        "coarse": False,
        "summary": {"n": 2500, "effectiveN": 2500, "insufficient": False,
                    "verdict": "warning", "minSamples": 30,
                    "counts": {"limitPoints": 300, "outliers": 0, "limitSegments": 120,
                               "jitterSegments": 0, "abnormalJitterSegments": 0,
                               "driftSegments": 0, "stuckSegments": 0,
                               "missingSegments": 0, "shiftSegments": 0}},
        "baseline": {"n": 100, "median": 50.0},
        "detectors": {"limit": {"mode": "absolute", "high": 70}},
        "rulesNature": "建议",
        "notes": ["note-1", "note-2"],
        "device": {"entity": "d_x", "device_code": "X1", "device_name": None},
        "samples": samples,
        "points": points,
        "segments": segments,
    }


def test_build_chart_bounds_series_and_anomalies(monkeypatch):
    monkeypatch.setattr(ts_chart.ts_anomaly_service, "detect_point", _fake_detect)
    out = ts_chart.build_chart("d_x", "bearing_temp_c", days=2, max_points=100)
    assert out["specVersion"] == "1"
    assert out["kind"] == "ts_line"
    assert out["query"]["entity"] == "d_x"
    assert out["query"]["start"] == "2026-08-07 00:00:00"
    assert out["query"]["end"] == "2026-08-08 17:46:40"
    assert out["profile"] == "decimated"
    assert out["bucketMs"] > 0
    assert out["totalCount"] == 2500
    assert 1 <= len(out["series"]) <= 105
    assert len(out["points"]) <= 200
    assert len(out["segments"]) <= 100
    assert out["truncated"] is True
    assert out["stats"]["n"] == 2500
    assert out["coarse"] is False


def test_describe_chart_is_compact_and_has_exact_window(monkeypatch):
    monkeypatch.setattr(ts_chart.ts_anomaly_service, "detect_point", _fake_detect)
    out = ts_chart.describe_chart("d_x", "bearing_temp_c", days=2)
    assert "series" not in out
    assert out["n"] == 2500
    assert out["insufficient"] is False
    assert out["query"]["start"] == "2026-08-07 00:00:00"
    assert out["query"]["end"] == "2026-08-08 17:46:40"


def test_chart_artifact_extracts_compact_metadata_only():
    payload = {
        "ok": True,
        "chart": {
            "id": "chart_abc", "specVersion": "1",
            "title": "EAU102 轴承温度", "entity": "d_x", "param": "bearing_temp_c",
            "label": "轴承温度", "unit": "℃", "runState": 1,
            "query": {"entity": "d_x", "param": "bearing_temp_c",
                      "start": "2026-08-07 00:00:00", "end": "2026-08-08 00:00:00",
                      "methods": ["drift"], "runState": 1, "maxPoints": 800},
            "summary": {"verdict": "warning", "n": 100},
            "window": {}, "dataWindow": {}, "notes": [],
        },
    }
    art = ts_chart.chart_artifact("render_ts_chart", json.dumps(payload, ensure_ascii=False))
    assert art["kind"] == "chart"
    assert art["id"] == "chart_abc"
    assert art["query"]["methods"] == ["drift"]
    assert art["status"] == "ready"
    assert "series" not in art
    assert ts_chart.chart_artifact("ts_query", json.dumps(payload)) is None


def test_chart_artifact_rejects_malformed_payload():
    assert ts_chart.chart_artifact("render_ts_chart", "not-json") is None
    assert ts_chart.chart_artifact("render_ts_chart", json.dumps({"ok": True, "chart": {}})) is None
