# -*- coding: utf-8 -*-
"""tests/test_pdm_overview.py —— PdM 车间健康总览的窗口解析与聚合排序。

重点不是 SQL，而是三个容易把运营看板说错的口径：

* ``暂不预警`` 不是故障窗口；``已处置(...)`` 也不能算活跃窗口；
* 提前量只对**预测型**窗口计算（窗口开始日 − 首次预警快照日）；
* TopN 必须先排活跃窗口，再排健康分/越限/置信度；区域矩阵取区域最低分。
"""
from __future__ import annotations

from datetime import date

from services import pdm


def _row(eq: str, day: str, score: float, window: str = "暂不预警",
         current: float = 60.0, threshold: float = 70.0) -> dict:
    return {
        "equipment_id": eq, "health_score": score, "degrade_metric": "轴承温度 ℃",
        "current_value": current, "threshold_value": threshold,
        "failure_window": window, "maintain_window": "2026-11-13 白班",
        "root_cause_cat": "设备故障", "confidence": 0.82, "snapshot_date": day,
    }


# ============================================================
# 1) 窗口文本解析
# ============================================================
def test_failure_window_none_and_resolved_are_not_active():
    asof = date(2026, 11, 12)
    assert pdm._parse_failure_window("暂不预警", asof)["state"] == "none"
    assert pdm._parse_failure_window("", asof)["state"] == "unknown"
    resolved = pdm._parse_failure_window("已处置(10-27)", asof)
    assert resolved["state"] == "resolved"
    assert resolved["predictive"] is False


def test_failure_window_parses_predictive_and_duration():
    asof = date(2026, 11, 12)
    w = pdm._parse_failure_window("2026-11-13 ~ 11-19", asof)
    assert w["state"] == "window"
    assert w["start"] == "2026-11-13"
    assert w["end"] == "2026-11-19"
    assert w["days"] == 7
    assert w["predictive"] is True

    active = pdm._parse_failure_window("2026-11-01 ~ 2026-11-08", asof)
    assert active["predictive"] is False


def test_failure_window_bad_text_is_unknown_not_active():
    w = pdm._parse_failure_window("下周三看情况", date(2026, 11, 12))
    assert w["state"] == "unknown"
    assert w["predictive"] is False


def test_health_band_thresholds():
    assert pdm._band(90) == "normal"
    assert pdm._band(85) == "normal"
    assert pdm._band(84.9) == "watch"
    assert pdm._band(70) == "watch"
    assert pdm._band(69.9) == "warning"
    assert pdm._band(55) == "warning"
    assert pdm._band(54.9) == "fault"
    assert pdm._band(None) == "unknown"


# ============================================================
# 2) overview 聚合：KPI / 区域矩阵 / TopN / 提前量
# ============================================================
def _fake_health(**_kwargs):
    latest = [
        {
            "equipment": "A/EAU1", "name": "排风机 1", "line": "涂装车间",
            "type": "设备", "station": "面漆喷房", "status": "在用",
            "score": 60.0, "metric": "轴承温度 ℃", "unit": "℃",
            "current": 75.0, "threshold": 70.0, "ratio": 1.07, "exceeded": True,
            "window": "2026-11-13 ~ 11-19", "maintain": "2026-11-13 白班",
            "cause": "设备故障", "confidence": 0.82, "date": "2026-11-12",
        },
        {
            "equipment": "B/EAU2", "name": "送风机 2", "line": "涂装车间",
            "type": "设备", "station": "中涂喷房", "status": "在用",
            "score": 80.0, "metric": "振动 mm/s", "unit": "mm/s",
            "current": 6.0, "threshold": 9.0, "ratio": 0.67, "exceeded": False,
            "window": "暂不预警", "maintain": "计划保养",
            "cause": "来料问题", "confidence": 0.6, "date": "2026-11-12",
        },
        {
            "equipment": "B/EAU3", "name": "送风机 3", "line": "涂装车间",
            "type": "设备", "station": "中涂喷房", "status": "在用",
            "score": 90.0, "metric": "振动 mm/s", "unit": "mm/s",
            "current": 3.0, "threshold": 9.0, "ratio": 0.33, "exceeded": False,
            "window": "已处置(10-27)", "maintain": "",
            "cause": "工艺问题", "confidence": 0.5, "date": "2026-11-12",
        },
    ]
    return {
        "snapshotDate": "2026-11-12", "dates": ["2026-11-10", "2026-11-11", "2026-11-12"],
        "latest": latest, "stats": {"lines": ["涂装车间"]},
    }


def _fake_history():
    return {
        "2026-11-10": [
            _row("A/EAU1", "2026-11-10", 62.0, "2026-11-13 ~ 11-19"),
            _row("B/EAU2", "2026-11-10", 82.0),
            _row("B/EAU3", "2026-11-10", 90.0, "暂不预警"),
        ],
        "2026-11-11": [
            _row("A/EAU1", "2026-11-11", 61.0, "2026-11-13 ~ 11-19"),
            _row("B/EAU2", "2026-11-11", 81.0),
            _row("B/EAU3", "2026-11-11", 90.0),
        ],
        "2026-11-12": [
            _row("A/EAU1", "2026-11-12", 60.0, "2026-11-13 ~ 11-19", 75.0, 70.0),
            _row("B/EAU2", "2026-11-12", 80.0),
            _row("B/EAU3", "2026-11-12", 90.0),
        ],
    }


def _patch(monkeypatch):
    monkeypatch.setattr(pdm.equipment_service, "health", _fake_health)
    monkeypatch.setattr(pdm.equipment_service, "snapshot_map", _fake_history)
    monkeypatch.setattr(pdm.equipment_service, "ledger_stats", lambda: {
        "ledgerActive": 13, "monitoredDevices": 3, "stations": 10, "unmonitoredStations": 10,
    })
    monkeypatch.setattr(pdm, "_alarms", lambda: {
        "totalOpen": 7, "inspectOpen": 4, "inspectPending": 2, "byLevel": {"红灯": 2},
    })
    monkeypatch.setattr(pdm, "_work_orders", lambda: {"openPdM": 1, "overduePdM": 0})


def test_overview_kpis_matrix_top_risk_and_lead(monkeypatch):
    _patch(monkeypatch)
    data = pdm.overview(asof="2026-11-12", top=8)
    k = data["kpis"]
    assert k["online"] == {
        "value": 3, "totalDevices": 3, "ledgerActive": 13,
        "unmonitoredStations": 10, "basis": "有最新健康快照的设备",
    }
    assert k["avgHealth"] == 76.7
    assert k["needDisposal"] == 1
    assert k["failureWindows"] == 1
    assert k["openAlarms"] == 7
    assert k["avgLeadDays"] == 3.0, "11-13 减首次预警 11-10 = 3 天"
    assert k["leadSampleN"] == 1

    assert [m["area"] for m in data["matrix"]] == ["面漆喷房", "中涂喷房"]
    assert data["matrix"][0]["band"] == "warning"
    assert data["matrix"][0]["failureWindows"] == 1
    assert data["topRisks"][0]["equipment"] == "A/EAU1"
    assert data["topRisks"][0]["riskLevel"] == "high"
    assert data["topRisks"][0]["leadDays"] == 3
    assert data["topRisks"][0]["firstAlert"] == "2026-11-10"
    assert data["topRisks"][1]["equipment"] == "B/EAU2", "越限/活跃窗口优先于健康分"
    assert data["dates"][-1] == "2026-11-12"
    assert data["options"]["areas"] == ["中涂喷房", "面漆喷房"]


def test_overview_area_filter_scopes_kpis_and_matrix(monkeypatch):
    _patch(monkeypatch)
    data = pdm.overview(asof="2026-11-12", area="中涂喷房", top=8)
    assert data["scope"]["equipmentCount"] == 2
    assert data["kpis"]["online"]["value"] == 2
    assert data["kpis"]["failureWindows"] == 0
    # 区域矩阵保持全车间，供用户继续切换区域；仅 KPI/TopN 收窄
    assert [m["area"] for m in data["matrix"]] == ["面漆喷房", "中涂喷房"]
    assert data["options"]["areas"] == ["中涂喷房", "面漆喷房"]
    assert all("中涂喷房" == r["station"] for r in data["topRisks"])


def test_overview_no_matching_area_is_explicit(monkeypatch):
    _patch(monkeypatch)
    data = pdm.overview(asof="2026-11-12", area="不存在的区域")
    assert data["scope"]["equipmentCount"] == 0
    assert data["kpis"]["online"]["value"] == 0
    assert data["topRisks"] == []
    # 矩阵保留全车间，用户能从错误筛选里直接改选
    assert len(data["matrix"]) == 2
    assert any("没有匹配设备" in n for n in data["notes"])
