# -*- coding: utf-8 -*-
"""
/api/quality/spc/chart-data 三种控制图模式集成测试
====================================================
验证 chart_type 参数（individual / xbar_r / stabilized）与
/spc/alarms 的 tier 派生字段（纯 Mock 数据库层）。

覆盖：
  1. individual: 兼容原有响应 + 判异 violations 附 tier
  2. xbar_r: 子组序列 + 双控制限
  3. stabilized: Z 值序列 + 恒定 ±3/±2 限
  4. 非法 chart_type → 400
  5. /spc/alarms: tier 派生 + tier 筛选参数透传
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
def records():
    """10 个时间正序的 InfluxDB 记录（weld_current_a）。"""
    return [
        {"_field": "weld_current_a", "_value": float(v), "_time": f"2026-07-01T00:{i:02d}:00Z"}
        for i, v in enumerate([280.0, 282.0, 285.0, 281.0, 284.0,
                               286.0, 288.0, 283.0, 287.0, 289.0], start=0)
    ]


@pytest.fixture()
def limit_row():
    return {
        "id": 1, "device_id": "FS02", "metric_field": "weld_current_a",
        "bucket": "seat_line_data", "cl": 284.0, "ucl": 287.0, "lcl": 281.0,
        "sigma": 1.0, "sample_size": 100, "calculated_at": "2026-07-01 02:00:00",
    }


@pytest.fixture(autouse=True)
def _patch_deps(monkeypatch, records, limit_row):
    """打桩：line 解析、拓扑、InfluxDB 查询、控制限查询。"""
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
        quality_routes, "get_device_query",
        lambda line: type("Q", (), {
            "query_device_timerange": lambda self, *a, **k: list(records),
        })(),
    )
    monkeypatch.setattr(
        quality_routes.quality_repo, "get_latest_spc_control_limit",
        lambda *a, **k: dict(limit_row),
    )


class TestChartDataIndividual:
    def test_default_chart_type(self, client, limit_row):
        resp = client.get("/api/quality/spc/chart-data/fs02/weld_current_a")
        assert resp.status_code == 200
        data = resp.json()
        assert data["chart_type"] == "individual"
        assert data["sample_count"] == 10
        assert len(data["points"]) == 10
        assert data["control_limits"]["ucl"] == 287.0

    def test_violations_with_tier(self, client):
        # 值 288/289 超 UCL=287 → beyond_ucl；最后 2 点 287.5+ 超 +2σ(286) → yellow_2sigma_2
        data = client.get("/api/quality/spc/chart-data/fs02/weld_current_a").json()
        types = {v["alarm_type"]: v for v in data["violations"]}
        assert "beyond_ucl" in types
        assert "yellow_2sigma_2" in types
        assert types["yellow_2sigma_2"]["tier"] == "yellow"
        # WE8 规则 tier 为 None
        assert types["beyond_ucl"]["tier"] is None

    def test_invalid_chart_type(self, client):
        resp = client.get(
            "/api/quality/spc/chart-data/fs02/weld_current_a?chart_type=bogus"
        )
        assert resp.status_code == 400


class TestChartDataXbarR:
    def test_subgroups_and_limits(self, client, monkeypatch):
        # 模拟"尚无落库的 Xbar-R 控制限"场景（conftest 全局 mock 在 reset 后
        # 会返回不可控 MagicMock，因此路由层显式打桩为 None）
        monkeypatch.setattr(
            quality_routes.quality_repo, "get_latest_spc_xbar_r_limit",
            lambda *a, **k: None,
        )
        resp = client.get(
            "/api/quality/spc/chart-data/fs02/weld_current_a?chart_type=xbar_r"
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["chart_type"] == "xbar_r"
        assert len(data["subgroups"]) == 2
        # 前 5 点均值 282.4，极差 5；后 5 点均值 286.6，极差 6
        assert data["subgroups"][0]["xbar"] == pytest.approx(282.4, abs=1e-4)
        assert data["subgroups"][0]["r"] == pytest.approx(5.0, abs=1e-4)
        assert data["subgroups"][1]["xbar"] == pytest.approx(286.6, abs=1e-4)
        assert data["subgroups"][1]["r"] == pytest.approx(6.0, abs=1e-4)
        # 单值限值仍附带（供对比）
        assert data["control_limits"]["cl"] == 284.0
        # xbar_limits 来自最新落库（默认 mock 返回 None）
        assert data["xbar_limits"] is None

    def test_xbar_limits_from_repo(self, client, monkeypatch):
        monkeypatch.setattr(
            quality_routes.quality_repo, "get_latest_spc_xbar_r_limit",
            lambda *a, **k: {
                "xbar_cl": 284.0, "xbar_ucl": 286.5, "xbar_lcl": 281.5,
                "r_cl": 5.0, "r_ucl": 10.57, "r_lcl": 0.0,
                "subgroup_size": 5, "subgroup_count": 2,
            },
        )
        data = client.get(
            "/api/quality/spc/chart-data/fs02/weld_current_a?chart_type=xbar_r"
        ).json()
        assert data["xbar_limits"]["xbar_ucl"] == 286.5
        assert data["xbar_limits"]["r_ucl"] == 10.57


class TestChartDataStabilized:
    def test_stabilized_passthrough(self, client, monkeypatch):
        fake = {
            "success": True,
            "points": [{"t": "2026-07-01T00:00:00Z", "z": 1.2, "n": 5, "xbar": 285.0}],
            "limits": {"ucl": 3.0, "cl": 0.0, "lcl": -3.0},
            "limits_2sigma": {"ucl": 2.0, "cl": 0.0, "lcl": -2.0},
            "baseline": {"cl": 284.0, "sigma": 1.0, "source": "control_limit"},
            "subgroup_size": 5,
            "error": None,
        }
        monkeypatch.setattr(quality_routes, "_build_stabilized_series", lambda *a, **k: dict(fake))
        data = client.get(
            "/api/quality/spc/chart-data/fs02/weld_current_a?chart_type=stabilized&subgroup_size=5"
        ).json()
        assert data["chart_type"] == "stabilized"
        assert data["points"][0]["z"] == 1.2
        assert data["limits"]["ucl"] == 3.0
        assert data["baseline"]["sigma"] == 1.0

    def test_subgroup_size_param_passthrough(self, client, monkeypatch):
        captured = {}

        def fake_builder(*a, **k):
            captured.update(k)
            return {"success": True, "points": [], "limits": {}, "limits_2sigma": {},
                    "baseline": None, "subgroup_size": k.get("subgroup_size"), "error": None}

        monkeypatch.setattr(quality_routes, "_build_stabilized_series", fake_builder)
        client.get(
            "/api/quality/spc/chart-data/fs02/weld_current_a?chart_type=stabilized&subgroup_size=3"
        )
        assert captured["subgroup_size"] == 3


class TestAlarmsTier:
    @pytest.fixture()
    def alarm_rows(self):
        return [
            {"id": 1, "device_id": "FS02", "metric_field": "weld_current_a",
             "alarm_type": "yellow_2sigma_2", "severity": "warning",
             "detail": "连续2点超出同侧2σ（黄灯预警）", "event_time": "2026-07-01 03:00:00",
             "acknowledged": 0},
            {"id": 2, "device_id": "FS02", "metric_field": "weld_current_a",
             "alarm_type": "red_run_8", "severity": "severe",
             "detail": "连续8点位于中心线同侧（红灯行动）", "event_time": "2026-07-01 04:00:00",
             "acknowledged": 0},
            {"id": 3, "device_id": "FS02", "metric_field": "weld_current_a",
             "alarm_type": "beyond_ucl", "severity": "severe",
             "detail": "单点超出上控制限", "event_time": "2026-07-01 05:00:00",
             "acknowledged": 1},
        ]

    def test_tier_derived(self, client, monkeypatch, alarm_rows):
        monkeypatch.setattr(
            quality_routes.quality_repo, "list_spc_alarms",
            lambda **k: (list(alarm_rows), 3),
        )
        data = client.get("/api/quality/spc/alarms").json()
        tiers = {r["alarm_type"]: r["tier"] for r in data["items"]}
        assert tiers["yellow_2sigma_2"] == "yellow"
        assert tiers["red_run_8"] == "red"
        assert tiers["beyond_ucl"] is None

    def test_tier_filter_passthrough(self, client, monkeypatch):
        captured = {}

        def fake_list(**k):
            captured.update(k)
            return ([], 0)

        monkeypatch.setattr(quality_routes.quality_repo, "list_spc_alarms", fake_list)
        client.get("/api/quality/spc/alarms?tier=red")
        assert captured["alarm_types"] == ["red_3sigma_3", "red_run_8"]
        assert captured["exclude_alarm_types"] is None

    def test_tier_we8_excludes(self, client, monkeypatch):
        captured = {}

        def fake_list(**k):
            captured.update(k)
            return ([], 0)

        monkeypatch.setattr(quality_routes.quality_repo, "list_spc_alarms", fake_list)
        client.get("/api/quality/spc/alarms?tier=we8")
        assert captured["alarm_types"] is None
        assert sorted(captured["exclude_alarm_types"]) == sorted(
            ["yellow_2sigma_2", "yellow_trend_7", "red_3sigma_3", "red_run_8"]
        )
