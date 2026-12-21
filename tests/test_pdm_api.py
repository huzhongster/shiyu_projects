# -*- coding: utf-8 -*-
"""tests/test_pdm_api.py —— PdM 两个只读 HTTP 端点的契约与真实数据形状。"""
from __future__ import annotations

from urllib.parse import urlencode


def _data(payload: dict) -> dict:
    assert payload["code"] == 0, payload
    return payload["data"]


def test_pdm_overview_http(live):
    status, payload = live.get("/api/v1/equipment/pdm/overview?top=8")
    assert status == 200, payload
    data = _data(payload)
    assert set(data) >= {
        "asOf", "freshness", "scope", "kpis", "dates", "options",
        "matrix", "topRisks", "alarms", "workOrders", "notes",
    }
    assert data["scope"]["equipmentCount"] == 100
    assert len(data["matrix"]) >= 10
    assert data["topRisks"], "最新快照至少有一台需关注设备"
    assert len(data["topRisks"]) <= 8
    top = data["topRisks"][0]
    assert {"equipment", "score", "failureWindow", "scoreHistory", "riskLevel"} <= set(top)
    assert 0 <= top["score"] <= 100


def test_pdm_overview_area_filter_http(live):
    status, payload = live.get("/api/v1/equipment/pdm/overview?" + urlencode({"area": "面漆喷房排风"}))
    assert status == 200, payload
    data = _data(payload)
    assert data["scope"]["area"] == "面漆喷房排风"
    assert data["scope"]["equipmentCount"] > 0
    assert len(data["matrix"]) == 17, "区域矩阵保持全车间，供继续切换"
    assert all(r["station"] == "面漆喷房排风" for r in data["topRisks"])


def test_pdm_ts_summary_http(live):
    status, payload = live.get(
        "/api/v1/equipment/pdm/ts-summary?"
        + urlencode({"hours": 1, "anchor": "data_end", "methods": "limit", "top": 3, "mode": "live"})
    )
    assert status == 200, payload
    data = _data(payload)
    assert data["window"]["hours"] == 1
    assert len(data["hourly"]) == 1
    assert data["seriesScanned"] > 0
    assert {"limit", "anomaly"} <= set(data["summary"])
    assert "lastRunSample" in data["dataEnd"]
