# -*- coding: utf-8 -*-
"""
/api/quality/line/health 整线实时健康总览接口测试
=================================================
纯 Mock 数据库层（不依赖真实 MySQL / InfluxDB），验证：

  1. 响应结构与 /overview 兼容（summary + devices[].metrics）
  2. 每个指标新增 latest（最新实测值 + 时间）与 health（实时判异状态）
  3. health.tier 判定：
     - 超 3σ → red（red_3sigma_3，同点可能附带 WE8 beyond_ucl）
     - 连续 2 点超 2σ → yellow
     - 无违规 → ok；无控制限 / 无数据 → unknown
  4. 设备级 health_tier 取最差（red > yellow > we8 > ok > unknown）
  5. summary.health_by_tier 计数
  6. InfluxDB 查询失败时容错（不 500，health=unknown）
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

# 模块级打桩前的原始引用（用于测试后恢复，避免污染其他测试文件）
_ORIG_MODULE = {name: getattr(quality_routes, name) for name in
                ("_resolve_line_cfg", "get_topo", "get_device_query")}
_ORIG_REPO = {name: getattr(quality_routes.quality_repo, name) for name in
              ("list_specifications", "list_capability_dashboard",
               "list_spc_alarms", "get_latest_spc_control_limit")}


@pytest.fixture(autouse=True)
def _restore_after():
    yield
    for name, val in _ORIG_MODULE.items():
        setattr(quality_routes, name, val)
    for name, val in _ORIG_REPO.items():
        setattr(quality_routes.quality_repo, name, val)


def _record(field: str, value: float, idx: int) -> dict:
    """构造一条 InfluxDB 记录（_extract_points 所需字段）。"""
    return {"_field": field, "_value": value,
            "_time": f"2026-08-07T01:{idx % 60:02d}:00Z"}


# cl=0 / ucl=3 / lcl=-3 → sigma=1
# 最后 3 点 >3σ：red_3sigma_3（red）+ beyond_ucl（we8）
RED_VALUES = [0.1, -0.2, 0.4, -0.3, 0.2, 0.5, -0.1, 0.3, 3.5, 3.6, 3.7]
# 最后 2 点 >2σ：yellow_2sigma_2（yellow）+ zone_a_2of3（we8）
YELLOW_VALUES = [0.1, -0.2, 0.4, -0.3, 0.2, 0.5, -0.1, 0.3, 2.5, 2.6]
# 全部在限内：ok
OK_VALUES = [0.1, -0.2, 0.4, -0.3, 0.2, 0.5, -0.1, 0.3, 0.2, -0.1]

SPECS = [
    {"device_id": "FS02", "metric_field": "weld_current_a",
     "metric_label": "焊接电流A", "unit": "A",
     "usl": 3.0, "lsl": -3.0, "target_value": 0.0, "enabled": 1},
    {"device_id": "FS02", "metric_field": "weld_pressure",
     "metric_label": "焊接压力", "unit": "MPa",
     "usl": 10.0, "lsl": 0.0, "target_value": 5.0, "enabled": 1},
    {"device_id": "FS03", "metric_field": "rail_force",
     "metric_label": "滑轨力", "unit": "N",
     "usl": 200.0, "lsl": 100.0, "target_value": 150.0, "enabled": 1},
]

DASH_ROWS = [
    {"device_id": "FS02", "metric_field": "weld_current_a",
     "cpk_value": 1.72, "cp_value": 1.85, "mean": 0.1, "sigma": 1.0,
     "sample_size": 100, "capability_level": "excellent",
     "calculated_at": "2026-08-07 03:00:00"},
]

ALARMS = [
    {"device_id": "FS02", "metric_field": "weld_current_a",
     "alarm_type": "red_run_8", "severity": "severe",
     "detail": "连续8点位于中心线同侧", "actual_value": 3.7,
     "limit_value": 3.0, "event_time": "2026-08-07 02:01:27",
     "acknowledged": 0},
]

LIMIT_FS02_CURRENT = {
    "cl": 0.0, "ucl": 3.0, "lcl": -3.0, "sigma": 1.0,
    "sample_size": 100, "calculated_at": "2026-08-07 02:00:00",
}


def _make_fake_query(records_by_device: dict, raise_error: bool = False):
    class FakeQuery:
        def query_device_timerange(self, device_id, start="", end=None,
                                   fields=None, limit=5000):
            if raise_error:
                raise RuntimeError("influx down")
            return records_by_device.get(device_id, [])

    return FakeQuery()


def _make_app(records_by_device: dict, raise_error: bool = False):
    """构造带打桩依赖的测试应用。"""
    app = FastAPI()
    app.include_router(quality_routes.router)
    quality_routes._resolve_line_cfg = lambda line: {
        "bucket": "seat_line_data", "topology_path": "", "description": "",
    }
    quality_routes.get_topo = lambda line: type("T", (), {
        "normalize_device_id": lambda self, d: d.upper(),
        "get_name": lambda self, d: f"{d} 焊装工位",
    })()
    quality_routes.get_device_query = lambda line: _make_fake_query(
        records_by_device, raise_error=raise_error
    )
    quality_routes.quality_repo.list_specifications = (
        lambda **k: (list(SPECS), len(SPECS))
    )
    quality_routes.quality_repo.list_capability_dashboard = (
        lambda **k: list(DASH_ROWS)
    )
    quality_routes.quality_repo.list_spc_alarms = (
        lambda **k: (list(ALARMS), len(ALARMS))
    )
    quality_routes.quality_repo.get_latest_spc_control_limit = (
        lambda did, mf, bucket: dict(LIMIT_FS02_CURRENT)
        if (did == "FS02" and mf == "weld_current_a") else None
    )
    return TestClient(app)


def _base_records():
    return {
        "FS02": [_record("weld_current_a", v, i)
                 for i, v in enumerate(RED_VALUES)],
        "FS03": [],
    }


class TestLineHealthStructure:
    def test_response_shape(self):
        client = _make_app(_base_records())
        resp = client.get("/api/quality/line/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["line"] == "seat_line"
        assert data["bucket"] == "seat_line_data"
        assert data["index_type"] == "CPK"
        assert data["phase"] == "production"
        assert data["window"] == "-24h"
        assert data["generated_at"]
        # summary
        s = data["summary"]
        assert s["device_count"] == 2
        assert s["spec_count"] == 3
        assert s["capability_count"] == 1
        assert s["avg_cpk"] == pytest.approx(1.72, abs=0.001)
        assert s["open_alarm_count"] == 1
        assert set(s["health_by_tier"]) == {"red", "yellow", "we8", "ok", "unknown"}
        assert s["red_count"] == s["health_by_tier"]["red"]
        assert s["yellow_count"] == s["health_by_tier"]["yellow"]
        # devices
        assert [d["device_id"] for d in data["devices"]] == ["FS02", "FS03"]
        assert data["tier_labels"]["red"] == "红灯"
        assert data["tier_colors"]["red"] == "#F44336"

    def test_metric_has_latest_and_health(self):
        client = _make_app(_base_records())
        data = client.get("/api/quality/line/health").json()
        fs02 = next(d for d in data["devices"] if d["device_id"] == "FS02")
        m = next(x for x in fs02["metrics"] if x["metric_field"] == "weld_current_a")
        # latest：最新实测值 + 时间
        assert m["latest"]["value"] == pytest.approx(RED_VALUES[-1], abs=1e-6)
        assert m["latest"]["time"].startswith("2026-08-07T")
        # 快照字段与 /overview 兼容
        assert m["spec"]["usl"] == 3.0
        assert m["control_limit"]["ucl"] == 3.0
        assert m["capability"]["level"] == "excellent"
        assert m["recent_alarm_count"] == 1
        # health 结构
        h = m["health"]
        assert set(h) == {"tier", "severity", "violation_count", "violations"}


class TestLineHealthTier:
    def test_red_on_3sigma_breach(self):
        client = _make_app(_base_records())
        data = client.get("/api/quality/line/health").json()
        fs02 = next(d for d in data["devices"] if d["device_id"] == "FS02")
        m = next(x for x in fs02["metrics"] if x["metric_field"] == "weld_current_a")
        h = m["health"]
        assert h["tier"] == "red"
        assert h["severity"] == "severe"
        types = {v["alarm_type"] for v in h["violations"]}
        assert "red_3sigma_3" in types        # 红灯业务规则
        assert "beyond_ucl" in types          # WE8 规则并行命中
        assert h["violation_count"] >= 2
        # 设备级取最差 → red
        assert fs02["health_tier"] == "red"
        assert fs02["health_color"] == "#F44336"

    def test_yellow_on_2sigma(self):
        records = {"FS02": [_record("weld_current_a", v, i)
                            for i, v in enumerate(YELLOW_VALUES)]}
        client = _make_app(records)
        data = client.get("/api/quality/line/health").json()
        fs02 = next(d for d in data["devices"] if d["device_id"] == "FS02")
        m = next(x for x in fs02["metrics"] if x["metric_field"] == "weld_current_a")
        h = m["health"]
        assert h["tier"] == "yellow"
        assert "yellow_2sigma_2" in {v["alarm_type"] for v in h["violations"]}
        assert fs02["health_tier"] == "yellow"
        assert fs02["health_color"] == "#FFC107"

    def test_ok_when_in_limits(self):
        records = {"FS02": [_record("weld_current_a", v, i)
                            for i, v in enumerate(OK_VALUES)]}
        client = _make_app(records)
        data = client.get("/api/quality/line/health").json()
        fs02 = next(d for d in data["devices"] if d["device_id"] == "FS02")
        m = next(x for x in fs02["metrics"] if x["metric_field"] == "weld_current_a")
        assert m["health"]["tier"] == "ok"
        assert m["health"]["violations"] == []
        assert fs02["health_tier"] == "ok"
        assert fs02["health_color"] == "#4CAF50"

    def test_unknown_without_control_limit_or_data(self):
        client = _make_app(_base_records())
        data = client.get("/api/quality/line/health").json()
        fs02 = next(d for d in data["devices"] if d["device_id"] == "FS02")
        # weld_pressure：无控制限 → unknown
        mp = next(x for x in fs02["metrics"] if x["metric_field"] == "weld_pressure")
        assert mp["health"]["tier"] == "unknown"
        assert mp["latest"] is None
        # FS03：无数据也无控制限 → unknown
        fs03 = next(d for d in data["devices"] if d["device_id"] == "FS03")
        m3 = fs03["metrics"][0]
        assert m3["health"]["tier"] == "unknown"
        assert fs03["health_tier"] == "unknown"

    def test_summary_health_by_tier_count(self):
        client = _make_app(_base_records())
        data = client.get("/api/quality/line/health").json()
        # FS02.weld_current_a=red, FS02.weld_pressure=unknown, FS03.rail_force=unknown
        assert data["summary"]["health_by_tier"] == {
            "red": 1, "yellow": 0, "we8": 0, "ok": 0, "unknown": 2,
        }
        assert data["summary"]["red_count"] == 1
        assert data["summary"]["yellow_count"] == 0


class TestLineHealthResilience:
    def test_influx_error_degrades_gracefully(self):
        """InfluxDB 查询失败 → 端点仍 200，health=unknown / latest=None。"""
        client = _make_app({}, raise_error=True)
        resp = client.get("/api/quality/line/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["summary"]["device_count"] == 2
        for dev in data["devices"]:
            for m in dev["metrics"]:
                assert m["latest"] is None
                assert m["health"]["tier"] == "unknown"
        # MySQL 快照部分不受影响
        assert data["summary"]["capability_count"] == 1

    def test_custom_window_param(self):
        client = _make_app(_base_records())
        data = client.get("/api/quality/line/health?start=-1h").json()
        assert data["window"] == "-1h"
