# -*- coding: utf-8 -*-
"""tests/test_ts_summary.py —— PdM 24h 测点汇总的桶聚合与空数据口径。

``summary_window`` 与 ``scan_window`` 的区别是**不把连续越限去重成一个状态**
（看板上要的是 24h 内越限点/异常段的密度），因此这里钉：

* 越限点按小时入桶，异常段按开始时间入桶；
* ``dataEnd`` 同时给出“最后运行样本”和“最后样本”，前端分别标注；
* 没有数据时返回空结构而不是抛 500。
"""
from __future__ import annotations

from services import ts_anomaly as T

HOUR = 3_600_000
STOP = 1_786_631_340_000  # 2026-08-13 22:30 附近
START = STOP - 2 * HOUR


class _FakeTd:
    @staticmethod
    def latest_ts(source, run_state=None):
        if run_state == 1:
            return STOP
        return STOP + 30 * 60_000

    @staticmethod
    def batch_raw_window(source, window, cols, **kwargs):
        return {
            "d_x": {
                "temp_c": [
                    {"tsMs": START + 10 * 60_000, "value": 80.0},
                    {"tsMs": START + HOUR + 5 * 60_000, "value": 81.0},
                ],
                "current_a": [],
            }
        }

    @staticmethod
    def hourly_window(source, window, cols, **kwargs):
        return {"d_x": {"temp_c": [{"tsMs": START - HOUR, "value": 60.0}]}}


def _fake_detect(ts, vals, *, metric=None, baseline_values=None, **kwargs):
    assert metric == "TMP"
    assert len(ts) == len(vals) == 2
    return {
        "points": [
            {"tsMs": START + 10 * 60_000, "value": 80.0, "type": "limit_high"},
            {"tsMs": START + HOUR + 5 * 60_000, "value": 81.0, "type": "limit_high"},
        ],
        "segments": [
            {
                "type": "limit_high", "level": "红灯", "startMs": START + 10 * 60_000,
                "endMs": START + 50 * 60_000, "peak": 81.0, "ruleCode": "TS-LIMIT-HIGH",
            },
            {
                "type": "drift", "level": "判异", "startMs": START + HOUR,
                "endMs": START + 2 * HOUR, "peak": 81.0, "ruleCode": "TS-DRIFT",
            },
        ],
        "summary": {"counts": {"limitPoints": 2, "limitSegments": 1}},
        "detectors": {"limit": {"mode": "absolute", "high": 70.0}},
    }


def _patch(monkeypatch, fake_td=None):
    monkeypatch.setattr(T, "td", fake_td or _FakeTd)
    monkeypatch.setattr(T, "entity_meta", lambda entity: {
        "entity": entity, "uid": "A/S/EAU1", "device_code": "EAU1",
        "device_name": "排风机 1", "area_name": "面漆喷房", "system_kind": "TQ",
    })
    monkeypatch.setattr(T, "_param_meta", lambda entity, col: {
        "label": "温度", "unit": "℃", "metric": "TMP", "device": {},
    })
    monkeypatch.setattr(T.jac_ts_anomaly, "detect_series", _fake_detect)


def test_summary_window_buckets_limit_points_and_anomaly_segments(monkeypatch):
    _patch(monkeypatch)
    data = T.summary_window({"hours": 2, "methods": ["limit"], "top": 5})
    assert data["window"]["hours"] == 2
    assert data["window"]["startMs"] == START
    assert data["dataEnd"]["lastRunSample"] and data["dataEnd"]["lastSample"]
    assert data["seriesScanned"] == 1
    assert data["summary"]["limit"]["segments"] == 1
    assert data["summary"]["limit"]["points"] == 2
    assert data["summary"]["limit"]["subjects"] == 1
    assert data["summary"]["limit"]["byLevel"] == {"红灯": 1}
    assert data["summary"]["anomaly"]["segments"] == 1
    assert data["summary"]["anomaly"]["byType"] == {"drift": 1}
    assert data["byMetric"] == [{
        "metric": "TMP", "series": 1, "limitSegments": 1,
        "limitPoints": 2, "outliers": 0, "anomalySegments": 1, "subjects": 1,
    }]
    # 第 1 个越限点落在第 0 小时，第 2 个落在第 1 小时；漂移段也在第 1 小时
    assert data["hourly"][0]["limitPoints"] == 1
    assert data["hourly"][1]["limitPoints"] == 1
    assert data["hourly"][1]["anomalySegments"] == 1
    top = data["topSeries"][0]
    assert top["entity"] == "d_x"
    assert top["limitPoints"] == 2
    assert top["anomalySegments"] == 1
    assert top["threshold"] == 70.0


def test_summary_window_without_tdengine_data_is_empty_not_500(monkeypatch):
    class Empty:
        @staticmethod
        def latest_ts(source, run_state=None):
            return None

    _patch(monkeypatch, Empty)
    data = T.summary_window({"hours": 24})
    assert data["window"] is None
    assert data["seriesScanned"] == 0
    assert data["topSeries"] == []
    assert "TDengine 无数据" in data["notes"][0]


def test_summary_window_event_mode_notes_short_baseline(monkeypatch):
    _patch(monkeypatch)
    data = T.summary_window({"hours": 2, "methods": ["limit", "outlier"]})
    assert data["window"]["baselineHours"] == 2
    assert any("最近 2h 原始点" in n for n in data["notes"])
