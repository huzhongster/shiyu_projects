# -*- coding: utf-8 -*-
"""tests/test_health_api.py —— /equipment/health 的 health-v1 评分契约。"""
from __future__ import annotations

from urllib.parse import quote

import pytest

WEIGHTS = {"margin": 0.6, "trend": 0.25, "window": 0.15}


def _data(payload: dict) -> dict:
    assert payload["code"] == 0, payload
    return payload["data"]


def test_health_exposes_model_breakdown(live):
    status, payload = live.get("/api/v1/equipment/health")
    assert status == 200, payload
    data = _data(payload)
    rows = data["latest"]
    assert len(rows) == 100
    assert data["freshness"]["ageDays"] >= 0
    assert data["freshness"]["stale"] is False
    assert data["source"] in ("health_snapshot", "mes")
    assert data["stats"]["bands"]["normal"] + data["stats"]["bands"]["watch"] \
        + data["stats"]["bands"]["warning"] + data["stats"]["bands"]["fault"] == 100

    top = rows[0]
    assert top["equipment"] == data["focus"]["equipment"]
    assert top["scoreVersion"] == "health-v1"
    assert top["scoreBand"] in ("normal", "watch", "warning", "fault")
    assert 1 <= len(top["scoreHistory"]) <= 7
    assert top["scoreDelta1d"] is None or isinstance(top["scoreDelta1d"], (int, float))

    # 覆盖率口径必须和「在线设备」一致：可评分台数不能超过台账台数
    cov = data["stats"]["coverage"]
    assert {"scored", "expected", "ratio"} <= set(cov)
    assert 0 <= cov["scored"] <= cov["expected"]
    assert 0 <= cov["ratio"] <= 1

    b = top["scoreBreakdown"]
    assert b and b["version"] == "health-v1"
    assert b["weights"] == WEIGHTS
    calc = (
        b["margin"]["score"] * WEIGHTS["margin"]
        + b["trend"]["score"] * WEIGHTS["trend"]
        + b["window"]["score"] * WEIGHTS["window"]
    )
    assert b["total"] == pytest.approx(calc, abs=0.06)
    assert top["score"] == pytest.approx(b["total"], abs=0.05)
    assert 0 <= top["score"] <= 100

    # 生产日历展示：最近 14 天逐日区分生产日/非生产日，并标注快照日状态
    cal = data["productionCalendar"]
    assert len(cal) == 14
    assert cal[-1]["date"] == data["snapshotDate"]
    assert all({"date", "productionDay", "known", "shifts", "hasSnapshot",
                "calendarSource", "manualOverride", "overrideCount"} <= set(x) for x in cal)
    assert data["snapshotProduction"]["date"] == data["snapshotDate"]
    assert data["snapshotProduction"]["productionDay"] is True


def test_health_eaU102_story_uses_predictive_window(live):
    status, payload = live.get("/api/v1/equipment/health")
    assert status == 200
    row = next(x for x in _data(payload)["latest"]
               if x["equipment"].endswith("EAU102FAN061_MA1"))
    assert row["score"] < 70
    assert row["scoreBand"] in ("warning", "fault")
    assert row["windowState"] == "predictive"
    assert row["scoreBreakdown"]["window"]["state"] == "predictive"
    assert row["scoreBreakdown"]["margin"]["ratio"] == pytest.approx(1.04, abs=0.001)


def test_health_filters_still_work(live):
    status, payload = live.get("/api/v1/equipment/health")
    assert status == 200, payload
    line = _data(payload)["stats"]["lines"][0]
    status, payload = live.get("/api/v1/equipment/health?line=" + quote(line))
    assert status == 200, payload
    data = _data(payload)
    assert data["latest"]
    assert all(x["line"] == line for x in data["latest"])
