# -*- coding: utf-8 -*-
"""
/api/quality/capability/trend 扩展接口集成测试
===============================================
验证扩展后响应（纯 Mock 数据库层，不依赖真实 MySQL / InfluxDB）：

  1. 向后兼容：items 保留原始字段（id/cpk_value/calculated_at/...）
  2. 新增字段：
     - reference.safety_threshold = 1.67 / qualified_threshold = 1.33
     - items[].gap（cpk − 1.67，可为负）
     - items[].level / level_label / color
     - summary（latest/min/max/avg/points_below_safety/consecutive_below/trend）
  3. 空数据时的 summary 兜底
"""
from __future__ import annotations

from pathlib import Path
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(PROJECT_ROOT), str(PROJECT_ROOT / "skills" / "_shared"),
           str(PROJECT_ROOT / "skills" / "seat-device-query" / "scripts"),
           str(PROJECT_ROOT / "skills" / "influxdb-skill" / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from routes import quality_routes  # noqa: E402


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(quality_routes.router)
    return TestClient(app)


@pytest.fixture()
def fake_rows():
    """三条时间升序的能力指数行（模拟 quality_repo.list_capability_trend）。"""
    return [
        {"id": 1, "device_id": "FS02", "metric_field": "weld_current",
         "bucket": "seat_line_data", "index_type": "CPK", "phase": "production",
         "cpk_value": 1.42, "cp_value": 1.5, "mean": 128.0, "sigma": 2.1,
         "sample_size": 120, "capability_level": "qualified",
         "calculated_at": "2026-07-01 03:00:00", "source": "scheduler"},
        {"id": 2, "device_id": "FS02", "metric_field": "weld_current",
         "bucket": "seat_line_data", "index_type": "CPK", "phase": "production",
         "cpk_value": 1.58, "cp_value": 1.6, "mean": 128.3, "sigma": 2.0,
         "sample_size": 130, "capability_level": "qualified",
         "calculated_at": "2026-07-02 03:00:00", "source": "scheduler"},
        {"id": 3, "device_id": "FS02", "metric_field": "weld_current",
         "bucket": "seat_line_data", "index_type": "CPK", "phase": "production",
         "cpk_value": 1.79, "cp_value": 1.85, "mean": 128.5, "sigma": 1.9,
         "sample_size": 140, "capability_level": "excellent",
         "calculated_at": "2026-07-03 03:00:00", "source": "scheduler"},
    ]


@pytest.fixture(autouse=True)
def _patch_deps(monkeypatch, fake_rows):
    """打桩：line 解析、拓扑、取数（不依赖真实 DB）。"""
    monkeypatch.setattr(
        quality_routes, "_resolve_line_cfg",
        lambda line: {"bucket": "seat_line_data", "topology_path": "", "description": ""},
    )
    monkeypatch.setattr(
        quality_routes, "get_topo",
        lambda line: type("T", (), {
            "normalize_device_id": lambda self, d: d.upper(),
            "get_name": lambda self, d: "FS02 焊接工位",
        })(),
    )
    monkeypatch.setattr(
        quality_routes.quality_repo, "list_capability_trend",
        lambda *a, **k: list(fake_rows),
    )


class TestCapabilityTrendExtended:
    def test_backward_compatible_items(self, client):
        resp = client.get("/api/quality/capability/trend/fs02/weld_current")
        assert resp.status_code == 200
        data = resp.json()
        # 原有字段保持
        assert data["device_id"] == "FS02"
        assert data["metric_field"] == "weld_current"
        assert data["index_type"] == "CPK"
        assert len(data["items"]) == 3
        for item in data["items"]:
            for key in ("id", "cpk_value", "calculated_at", "capability_level"):
                assert key in item

    def test_reference_thresholds(self, client):
        data = client.get("/api/quality/capability/trend/fs02/weld_current").json()
        assert data["reference"]["safety_threshold"] == 1.67
        assert data["reference"]["qualified_threshold"] == 1.33

    def test_items_gap_and_level(self, client):
        data = client.get("/api/quality/capability/trend/fs02/weld_current").json()
        items = data["items"]
        # 1.42 → gap -0.25, qualified
        assert items[0]["gap"] == pytest.approx(-0.25, abs=0.001)
        assert items[0]["level"] == "qualified"
        assert items[0]["level_label"] == "合格"
        assert items[0]["color"] == "#FF9800"
        # 1.79 → gap +0.12, excellent
        assert items[2]["gap"] == pytest.approx(0.12, abs=0.001)
        assert items[2]["level"] == "excellent"
        assert items[2]["color"] == "#4CAF50"

    def test_summary_fields(self, client):
        data = client.get("/api/quality/capability/trend/fs02/weld_current").json()
        s = data["summary"]
        assert s["count"] == 3
        assert s["latest"]["cpk"] == pytest.approx(1.79, abs=0.001)
        assert s["latest"]["gap"] == pytest.approx(0.12, abs=0.001)
        assert s["min_cpk"] == pytest.approx(1.42, abs=0.001)
        assert s["max_cpk"] == pytest.approx(1.79, abs=0.001)
        assert s["points_below_safety"] == 2
        assert s["consecutive_below"] == 0
        assert s["trend"] == "up"
        assert s["current_level"] == "excellent"

    def test_empty_items_summary(self, client, monkeypatch):
        monkeypatch.setattr(
            quality_routes.quality_repo, "list_capability_trend",
            lambda *a, **k: [],
        )
        data = client.get("/api/quality/capability/trend/fs02/weld_current").json()
        assert data["items"] == []
        assert data["summary"]["count"] == 0
        assert data["summary"]["latest"] is None
        assert data["summary"]["current_level"] == "unknown"

    def test_limit_param_passthrough(self, client, monkeypatch):
        captured = {}

        def fake_trend(*a, **k):
            captured.update(k)
            return []

        monkeypatch.setattr(quality_routes.quality_repo, "list_capability_trend", fake_trend)
        client.get("/api/quality/capability/trend/fs02/weld_current?limit=30")
        assert captured["limit"] == 30
