# -*- coding: utf-8 -*-
"""tests/test_ts_snapshot.py —— 例行化快照写入/读取。

使用归档库的独立测试 entity，不依赖 TDengine；验证正常系列、异常段、
幂等快照键、最新快照读取和 24h 汇总快照。
"""
from __future__ import annotations

from dao import base as dao_base
from services import ts_snapshot


ENTITY = "d_test_snapshot_curve"
PARAM = "temp_c"
START = 1_786_622_400_000
STOP = 1_786_626_000_000


def _result():
    return {
        "window": {"startMs": START, "stopMs": STOP,
                   "start": "2026-08-13 20:00:00", "stop": "2026-08-13 21:00:00",
                   "minutes": 60, "baselineHours": 2},
        "dataEnd": {"lastSample": "2026-08-13 23:59:00", "lastRunSample": "2026-08-13 22:29:00"},
        "methodsApplied": ["limit", "outlier"],
        "algorithmVersion": "ts-v1",
        "rulesVersion": "1.0.1",
        "series": [{
            "entity": ENTITY, "param": PARAM, "metric": "TMP",
            "uid": "TEST/AREA/DEVICE", "deviceCode": "TEST_DEVICE",
            "deviceName": "测试设备", "area": "测试区域", "unit": "℃",
            "verdict": "warning", "insufficient": False, "n": 60,
            "counts": {"limitPoints": 1, "segments": 1},
            "summary": {"verdict": "warning", "n": 60, "counts": {"limitPoints": 1, "segments": 1}},
            "baseline": {"mean": 60}, "detectors": {"limit": {"mode": "absolute", "high": 70}},
            "segments": [{"type": "limit_high", "level": "红灯", "ruleCode": "TS-LIMIT-HIGH",
                          "startMs": START + 600_000, "endMs": START + 900_000,
                          "minutes": 5, "peak": 72.1, "n": 5, "detail": "测试越限"}],
            "points": [{"type": "outlier", "tsMs": START + 1_200_000, "value": 88.0, "robustZ": 6.0}],
            "window": {"startMs": START, "stopMs": STOP,
                       "start": "2026-08-13 20:00:00", "stop": "2026-08-13 21:00:00"},
        }],
    }


def _clean():
    dao_base.execute("DELETE FROM jac_ts_anomaly_segment WHERE entity=%s", [ENTITY])
    dao_base.execute("DELETE FROM jac_ts_anomaly_snapshot WHERE entity=%s", [ENTITY])


def test_snapshot_write_is_idempotent_and_readable():
    _clean()
    try:
        first = ts_snapshot.write_snapshot(
            "TEST-RUN-1", _result(), params={"run_state": 1, "methods": ["limit", "outlier"]},
            snapshot_at="2026-08-13 21:00:00", source="manual",
        )
        assert first["written"] == 1
        second = ts_snapshot.write_snapshot(
            "TEST-RUN-1", _result(), params={"run_state": 1, "methods": ["limit", "outlier"]},
            snapshot_at="2026-08-13 21:00:00", source="manual",
        )
        assert second["written"] == 1
        rows = dao_base.query(
            "SELECT * FROM jac_ts_anomaly_snapshot WHERE entity=%s", [ENTITY]
        )
        assert len(rows) == 1, "同一窗口/方法重复写入必须 upsert，不新增行"
        segs = dao_base.query(
            "SELECT * FROM jac_ts_anomaly_segment WHERE entity=%s", [ENTITY]
        )
        assert len(segs) == 2, "一个越限段 + 一个野值点"

        data = ts_snapshot.read_point(
            ENTITY, PARAM, start="2026-08-13 20:00:00", end="2026-08-13 21:00:00",
            methods=["limit", "outlier"], run_state=1,
        )
        assert data is not None
        assert data["source"] == "snapshot"
        assert data["summary"]["counts"]["limitSegments"] == 1
        assert data["summary"]["counts"]["outliers"] == 1
        assert any(s["type"] == "limit_high" for s in data["segments"])
        assert any(p["type"] == "outlier" for p in data["points"])
    finally:
        _clean()


def test_snapshot_missing_returns_none():
    assert ts_snapshot.read_point("d_does_not_exist", "temp_c", days=1) is None


def test_summary_snapshot_roundtrip():
    payload = {
        "window": {"startMs": 1_786_511_400_000, "stopMs": 1_786_597_800_000,
                   "start": "2026-08-12 22:30:00", "stop": "2026-08-13 22:30:00"},
        "dataEnd": {"lastSample": "2026-08-13 23:59:00", "lastRunSample": "2026-08-13 22:29:00"},
        "seriesScanned": 637,
        "summary": {"limit": {"points": 2, "segments": 1, "subjects": 1},
                     "anomaly": {"segments": 0, "outliers": 0}},
        "byMetric": [], "hourly": [], "topSeries": [], "notes": [],
        "algorithmVersion": "ts-v1", "rulesVersion": "1.0.1",
    }
    out = ts_snapshot.write_summary("TEST-SUM-1", payload, hours=25, methods="limit,outlier",
                                    snapshot_at="2026-08-13 22:30:00")
    assert out["written"] == 1
    got = ts_snapshot.read_summary(25, "limit,outlier")
    assert got and got["source"] == "snapshot"
    assert got["summary"]["limit"]["points"] == 2
