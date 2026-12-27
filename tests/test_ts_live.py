# -*- coding: utf-8 -*-
"""tests/test_ts_live.py —— /ts/live/scan 编排层（离线，mock scan_window）。"""
from __future__ import annotations

from datetime import datetime

import pytest

from core.api_errors import ApiError
from routes.api_v1.envelope import TZ
from services import ts_live


def _ms(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=TZ).timestamp() * 1000)


WATERMARK = _ms("2026-08-13 22:29:00")

WINDOW = {
    "startMs": _ms("2026-08-13 21:29:00"),
    "stopMs": WATERMARK,
    "start": "2026-08-13 21:29:00",
    "stop": "2026-08-13 22:29:00",
    "minutes": 60,
    "baselineHours": 2,
}

FINDING = {
    "kind": "ts_anomaly",
    "level": "红灯",
    "source": "设备时序",
    "subject": "d_eau102|bearing_temp_c",
    "title": "EAU102 轴承温度 趋势漂移",
    "detail": "窗口内持续上升",
    "metric": "BRG",
    "value": 81.2,
    "threshold": None,
    "rule_code": "TS-DRIFT",
    "rule_name": "趋势漂移",
    "bucket": "2026-08-13 22",
    "occurred_at": "2026-08-13 22:00:00",
    "payload": {
        "entity": "d_eau102",
        "deviceCode": "EAU102",
        "deviceName": "EAU102FAN061_MA1",
        "metric": "BRG",
        "param": "bearing_temp_c",
        "unit": "℃",
    },
}


def _payload(findings=None, *, scanned=1, watermark=WATERMARK, series=None):
    return {
        "findings": list(findings if findings is not None else [FINDING]),
        "scanned": scanned,
        "watermark": watermark,
        "note": "",
        "window": WINDOW,
        "series": list(series or []),
    }


@pytest.fixture(autouse=True)
def _clean():
    ts_live.reset_cache()
    yield
    ts_live.reset_cache()


def _patch(monkeypatch, payload):
    calls: list[tuple[dict, str]] = []

    def fake(params, *, anchor="data_end"):
        calls.append((dict(params), anchor))
        return payload

    monkeypatch.setattr(ts_live.ts_anomaly_service, "scan_window", fake)
    monkeypatch.setattr(ts_live.ts_anomaly_service, "resolve_entities", lambda code: [code])
    monkeypatch.setattr(
        ts_live.ts_anomaly_service,
        "rule_catalog",
        lambda: {"rules": [{"metrics": {"TMP": {}, "BRG": {}}}]},
    )
    return calls


def test_shapes_findings_and_aggregates(monkeypatch):
    _patch(monkeypatch, _payload(series=[{"entity": "d_eau102", "param": "bearing_temp_c"}]))
    out = ts_live.scan_fleet(metrics="BRG", entities="EAU102", include_series=True)

    assert out["available"] is True
    assert out["scanned"] == 1
    assert out["cursor"] == "2026-08-13 22:29:00"
    assert out["dataEnd"] == "2026-08-13 22:29:00"
    assert out["windowMinutes"] == 60
    assert out["baselineHours"] == 2
    assert out["series"] == [{"entity": "d_eau102", "param": "bearing_temp_c"}]

    finding = out["findings"][0]
    assert finding["occurredMs"] == _ms("2026-08-13 22:00:00")
    assert finding["deviceCode"] == "EAU102"
    assert finding["ruleCode"] == "TS-DRIFT"
    assert out["counts"]["total"] == 1
    assert out["counts"]["byLevel"] == {"预警": 0, "判异": 0, "红灯": 1}
    assert out["counts"]["byRule"] == {"TS-DRIFT": 1}
    assert out["topDevices"][0]["deviceCode"] == "EAU102"
    assert out["topDevices"][0]["count"] == 1


def test_cache_and_refresh(monkeypatch):
    calls = _patch(monkeypatch, _payload())
    ts_live.scan_fleet()
    cached = ts_live.scan_fleet()
    assert cached["cached"] is True
    assert len(calls) == 1

    ts_live.scan_fleet(refresh=True)
    assert len(calls) == 2


def test_cursor_builds_explicit_window(monkeypatch):
    calls = _patch(monkeypatch, _payload())
    ts_live.scan_fleet(cursor="2026-08-13 12:00:00", window_minutes=30)

    params, _anchor = calls[0]
    assert params["start"] == "2026-08-13 11:30:00"
    assert params["end"] == "2026-08-13 12:00:00"


def test_cursor_is_bucketed_for_cache(monkeypatch):
    calls = _patch(monkeypatch, _payload())
    ts_live.scan_fleet(cursor="2026-08-13 12:00:00")
    ts_live.scan_fleet(cursor="2026-08-13 12:00:10")  # 同一 30s 桶
    assert len(calls) == 1


def test_include_series_flag_passed_through(monkeypatch):
    calls = _patch(monkeypatch, _payload())
    ts_live.scan_fleet(include_series=False)
    assert calls[0][0]["include_series"] == 0
    ts_live.scan_fleet(include_series=True, refresh=True)
    assert calls[1][0]["include_series"] == 1


def test_invalid_arguments(monkeypatch):
    _patch(monkeypatch, _payload())
    with pytest.raises(ApiError):
        ts_live.scan_fleet(anchor="yesterday")
    with pytest.raises(ApiError):
        ts_live.scan_fleet(metrics="NOPE")
    with pytest.raises(ApiError):
        ts_live.scan_fleet(methods="nope")
    with pytest.raises(ApiError):
        ts_live.scan_fleet(cursor="not-a-time")
    monkeypatch.setattr(ts_live.ts_anomaly_service, "resolve_entities", lambda code: [])
    with pytest.raises(ApiError):
        ts_live.scan_fleet(entities="missing-device")


def test_failure_returns_last_good(monkeypatch):
    _patch(monkeypatch, _payload())

    def boom(params, *, anchor="data_end"):
        raise RuntimeError("tdengine down")

    ts_live.scan_fleet()
    monkeypatch.setattr(ts_live.ts_anomaly_service, "scan_window", boom)
    out = ts_live.scan_fleet(refresh=True)

    assert out["available"] is False
    assert out["stale"] is True
    assert out["cached"] is True
    assert len(out["findings"]) == 1
    assert "tdengine down" in out["reason"]


def test_no_data_is_unavailable(monkeypatch):
    _patch(monkeypatch, {"findings": [], "scanned": 0, "watermark": None,
                         "note": "TDengine 无数据", "window": None})
    out = ts_live.scan_fleet()
    assert out["available"] is False
    assert out["findings"] == []
    assert out["reason"] == "TDengine 无数据"


def test_now_anchor_without_samples_is_unavailable(monkeypatch):
    _patch(monkeypatch, {"findings": [], "scanned": 0, "watermark": WATERMARK,
                         "note": "", "window": WINDOW})
    out = ts_live.scan_fleet(anchor="now")
    assert out["available"] is False
    assert out["reason"] == "当前时间窗内无数据"
