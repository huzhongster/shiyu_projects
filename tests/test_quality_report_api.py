# -*- coding: utf-8 -*-
"""
/api/quality/report/{device_id}/{metric_field} 综合报告接口回归测试
====================================================================
覆盖缺陷：quality_report 调用 quality_repo.list_capability_trend 时传了
bucket 参数，但 repo 函数签名无 bucket → TypeError → 500
（seat_rail 线全部 report 请求 500，chart-data 正常）。

验证：
  1. report 端点返回 200（不再 TypeError）
  2. list_capability_trend 收到 bucket 过滤参数（seat_line/seat_rail 共用
     process_capability_index 表，必须按 bucket 隔离，否则趋势混线）
  3. 响应结构完整（specification / control_limit / capability /
     capability_trend / recent_alarms / alarm_total / distribution）
"""
from __future__ import annotations

from pathlib import Path
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(PROJECT_ROOT), str(PROJECT_ROOT) + "/skills/_shared",
           str(PROJECT_ROOT) + "/skills/seat-device-query/scripts",
           str(PROJECT_ROOT) + "/skills/influxdb-skill/scripts"):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from routes import quality_routes  # noqa: E402


def _record(field: str, value: float, idx: int) -> dict:
    return {"_field": field, "_value": value,
            "_time": f"2026-07-{1 + idx % 28:02d}T02:{idx % 60:02d}:00Z"}


VALUES = [280.0 + (i % 7) * 0.5 for i in range(120)]
RECORDS = [_record("weld_current_a", v, i) for i, v in enumerate(VALUES)]

SPEC = {
    "id": 1, "device_id": "ST20", "metric_field": "weld_current_a",
    "metric_label": "焊接电流A", "bucket": "seat_rail_line_data",
    "usl": 300.0, "lsl": 260.0, "target_value": 280.0, "unit": "A",
    "enabled": 1,
}
CONTROL_LIMIT = {
    "id": 12, "cl": 283.0, "ucl": 286.0, "lcl": 280.0, "sigma": 1.0,
    "sample_size": 100, "calculated_at": "2026-08-11 02:00:00",
}
CAPABILITY = {
    "id": 36, "device_id": "ST20", "metric_field": "weld_current_a",
    "bucket": "seat_rail_line_data", "index_type": "CPK", "phase": "production",
    "cpk_value": 1.72, "cp_value": 1.85, "mean": 283.5, "sigma": 1.1,
    "capability_level": "excellent", "sample_size": 100,
    "calculated_at": "2026-08-11 03:00:00",
}
TREND_ROWS = [
    {"id": 10, "device_id": "ST20", "metric_field": "weld_current_a",
     "bucket": "seat_rail_line_data", "cpk_value": 1.88,
     "calculated_at": "2026-07-28 03:00:00"},
    {"id": 15, "device_id": "ST20", "metric_field": "weld_current_a",
     "bucket": "seat_rail_line_data", "cpk_value": 1.52,
     "calculated_at": "2026-08-11 03:00:00"},
]
ALARMS = [
    {"id": 21, "device_id": "ST20", "metric_field": "weld_current_a",
     "alarm_type": "yellow_2sigma_2", "severity": "warning",
     "detail": "连续2点超出同侧2σ（黄灯预警）",
     "event_time": "2026-08-11 02:01:27", "acknowledged": 0},
]


class _FakeQuery:
    def __init__(self, records):
        self._records = records

    def query_device_timerange(self, device_id, start="", end=None,
                               fields=None, limit=5000):
        assert start == "-30d"
        assert fields == ["weld_current_a"]
        return list(self._records)


@pytest.fixture()
def client(monkeypatch):
    """打桩全部 DB / InfluxDB 依赖，并记录 list_capability_trend 的调用参数。"""
    calls = {}

    monkeypatch.setattr(
        quality_routes, "_resolve_line_cfg",
        lambda line: {"bucket": "seat_rail_line_data",
                      "topology_path": "", "description": ""},
    )
    monkeypatch.setattr(
        quality_routes, "get_topo",
        lambda line: type("T", (), {
            "normalize_device_id": lambda self, d: d.upper(),
            "get_name": lambda self, d: "ST20 滑轨焊接工位",
        })(),
    )
    monkeypatch.setattr(
        quality_routes, "get_device_query",
        lambda line: _FakeQuery(RECORDS),
    )
    monkeypatch.setattr(
        quality_routes.quality_repo, "get_specification_for_calc",
        lambda did, mf, bucket: dict(SPEC),
    )
    monkeypatch.setattr(
        quality_routes.quality_repo, "get_latest_spc_control_limit",
        lambda did, mf, bucket: dict(CONTROL_LIMIT),
    )
    monkeypatch.setattr(
        quality_routes.quality_repo, "get_latest_capability_index",
        lambda did, mf, index_type="CPK", phase=None, bucket=None: dict(CAPABILITY),
    )

    def fake_trend(device_id, metric_field, index_type="CPK", phase=None,
                   start=None, end=None, limit=90, bucket=None):
        calls["bucket"] = bucket
        calls["index_type"] = index_type
        return [dict(r) for r in TREND_ROWS]

    monkeypatch.setattr(quality_routes.quality_repo, "list_capability_trend",
                        fake_trend)
    monkeypatch.setattr(
        quality_routes.quality_repo, "list_spc_alarms",
        lambda **k: (list(ALARMS), len(ALARMS)),
    )

    app = FastAPI()
    app.include_router(quality_routes.router)
    test_client = TestClient(app)
    test_client.calls = calls
    return test_client


class TestQualityReport:
    def test_report_returns_200_and_full_shape(self, client):
        """修复回归：report 不再 500，返回完整报告结构。"""
        resp = client.get(
            "/api/quality/report/ST20/weld_current_a?line=seat_rail&index_type=CPK"
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["device_id"] == "ST20"
        assert data["device_name"] == "ST20 滑轨焊接工位"
        assert data["metric_field"] == "weld_current_a"
        assert data["bucket"] == "seat_rail_line_data"
        assert data["specification"]["usl"] == 300.0
        assert data["control_limit"]["ucl"] == 286.0
        assert data["capability"]["capability_level"] == "excellent"
        # 派生字段：level/level_label 必须与 /overview 一致（否则前端兜底"未计算"）
        assert data["capability"]["level"] == "excellent"
        assert data["capability"]["level_label"] == "优秀"
        assert len(data["capability_trend"]) == 2
        assert data["alarm_total"] == 1
        assert data["recent_alarms"][0]["alarm_type"] == "yellow_2sigma_2"
        # distribution 正常计算（样本 >= 3 且有规格）
        assert data["distribution"] is not None
        assert data["distribution"]["statistics"]["cpk"] is not None
        assert data["distribution"]["histogram"]["counts"]

    def test_trend_called_with_bucket_filter(self, client):
        """趋势查询必须按 bucket 过滤，避免两条产线数据混线。"""
        client.get(
            "/api/quality/report/ST20/weld_current_a?line=seat_rail&index_type=CPK"
        )
        assert client.calls["bucket"] == "seat_rail_line_data"
        assert client.calls["index_type"] == "CPK"

    def test_capability_trend_endpoint_passes_bucket(self, monkeypatch):
        """capability/trend 端点也应把 bucket 传给 repo（防趋势混线）。"""
        calls = {}
        monkeypatch.setattr(
            quality_routes, "_resolve_line_cfg",
            lambda line: {"bucket": "seat_rail_line_data",
                          "topology_path": "", "description": ""},
        )
        monkeypatch.setattr(
            quality_routes, "get_topo",
            lambda line: type("T", (), {
                "normalize_device_id": lambda self, d: d.upper(),
                "get_name": lambda self, d: "ST20 滑轨焊接工位",
            })(),
        )

        def fake_trend(device_id, metric_field, index_type="CPK", phase=None,
                       start=None, end=None, limit=90, bucket=None):
            calls["bucket"] = bucket
            return []

        monkeypatch.setattr(quality_routes.quality_repo, "list_capability_trend",
                            fake_trend)

        app = FastAPI()
        app.include_router(quality_routes.router)
        resp = TestClient(app).get(
            "/api/quality/capability/trend/ST20/weld_current_a?line=seat_rail"
        )
        assert resp.status_code == 200
        assert calls["bucket"] == "seat_rail_line_data"
