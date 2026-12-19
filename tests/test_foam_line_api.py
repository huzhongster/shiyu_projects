# -*- coding: utf-8 -*-
"""
延锋座椅发泡线 API 回归测试
===========================
纯 Mock 数据层（不依赖真实 InfluxDB / MQTT），验证：

  1. 拓扑端点（/topology /devices）：真实泡沫线拓扑 JSON 读取 + 过滤/字段选择
  2. 时序端点（/devices/{id}/latest /data）：最新值归一化 / 字段统计 / 502 容错
  3. 整线总览（/overview）：浇筑计数 / 空浇率 / 重量偏差 / 报警状态聚合
  4. 产线专项（/molds/temps /pouring/weight-deviation /mixhead/temps /alarms）
  5. 整线统计（/stats）：复用 SeatStatsCalculator（打桩）
  6. 未知设备 404 / 跨产线解析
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

from routes import foam_line_routes as fr  # noqa: E402

# 模块级打桩前的原始引用（用于测试后恢复，避免污染其他测试文件）
_ORIG_MODULE = {name: getattr(fr, name) for name in
                ("_resolve_line_cfg", "get_topo", "get_device_query", "get_stats")}


@pytest.fixture(autouse=True)
def _restore_after():
    yield
    for name, val in _ORIG_MODULE.items():
        setattr(fr, name, val)


# ============================================================
# Mock 数据
# ============================================================

def _rec(field: str, value, idx: int = 0, **tags) -> dict:
    """构造一条 InfluxDB 记录。"""
    r = {"_field": field, "_value": value, "_time": f"2026-08-21T08:{idx % 60:02d}:00+08:00"}
    r.update(tags)
    return r


HK1_LATEST = [
    _rec("power_on", 1.0, 0, status="RUNNING", alarm_code=0),
    _rec("fill_complete", 1.0, 0, status="RUNNING", alarm_code=0),
    _rec("pour_count", 8123.0, 0, status="RUNNING", alarm_code=0),
    _rec("recipe_no", 101.0, 0, status="RUNNING", alarm_code=0),
    _rec("pour_set_weight_kg", 2.8, 0, status="RUNNING", alarm_code=0),
    _rec("pour_actual_weight_kg", 2.812, 0, status="RUNNING", alarm_code=0),
    _rec("weight_deviation_g", 12.0, 0, status="RUNNING", alarm_code=0),
    _rec("pour_actual_time_s", 4.6, 0, status="RUNNING", alarm_code=0),
    _rec("cycle_time_s", 45.2, 0, status="RUNNING", alarm_code=0),
    _rec("iso1_mixhead_temp_c", 28.1, 0, status="RUNNING", alarm_code=0),
    _rec("iso2_mixhead_temp_c", 28.0, 0, status="RUNNING", alarm_code=0),
    _rec("poly1_mixhead_temp_c", 27.6, 0, status="RUNNING", alarm_code=0),
    _rec("poly2_mixhead_temp_c", 27.5, 0, status="RUNNING", alarm_code=0),
    _rec("poly3_mixhead_temp_c", 27.7, 0, status="RUNNING", alarm_code=0),
    _rec("poly4_mixhead_temp_c", 27.4, 0, status="RUNNING", alarm_code=0),
    _rec("unplanned_empty_pour", 0.0, 0, status="RUNNING", alarm_code=0),
]

HK2_LATEST = [
    _rec("power_on", 1.0, 0, status="ALARM", alarm_code=102),
    _rec("fill_complete", 1.0, 0, status="ALARM", alarm_code=102),
    _rec("pour_count", 8122.0, 0, status="ALARM", alarm_code=102),
    _rec("weight_deviation_g", -8.0, 0, status="ALARM", alarm_code=102),
    _rec("iso1_mixhead_temp_c", 28.3, 0, status="ALARM", alarm_code=102),
    _rec("poly1_mixhead_temp_c", 27.4, 0, status="ALARM", alarm_code=102),
]

LOOP_LATEST = [
    _rec("power_on", 1.0, 0, status="RUNNING", alarm_code=0),
    _rec("run_indicator", 1.0, 0, status="RUNNING", alarm_code=0),
    _rec("line_speed_m_min", 11.9, 0, status="RUNNING", alarm_code=0),
    _rec("parts_out", 15993.0, 0, status="RUNNING", alarm_code=0),
    _rec("total_output_today", 2231.0, 0, status="RUNNING", alarm_code=0),
    _rec("mold_temp_exceed_count", 3.0, 0, status="RUNNING", alarm_code=0),
    _rec("mold01_set_temp_c", 60.8, 0, status="RUNNING", alarm_code=0),
    _rec("mold01_actual_temp_c", 61.2, 0, status="RUNNING", alarm_code=0),
    _rec("mold02_set_temp_c", 58.6, 0, status="RUNNING", alarm_code=0),
    _rec("mold02_actual_temp_c", 58.9, 0, status="RUNNING", alarm_code=0),
    _rec("mold03_set_temp_c", 63.7, 0, status="RUNNING", alarm_code=0),
    _rec("mold03_actual_temp_c", 64.1, 0, status="RUNNING", alarm_code=0),
]

# HK1 空浇窗口记录（2 个 slot，1 次空浇）
HK1_WINDOW = [
    _rec("unplanned_empty_pour", 0.0, i) for i in range(60)
] + [
    _rec("unplanned_empty_pour", 1.0, 60),
    _rec("unplanned_empty_pour", 0.0, 61),
]

# HK1 重量偏差窗口记录
HK1_DEVIATION = [
    _rec("weight_deviation_g", float(v), i)
    for i, v in enumerate([10.0, 12.0, 8.0, 15.0, 11.0])
] + [
    _rec("pour_actual_weight_kg", 2.812, 4),
    _rec("pour_set_weight_kg", 2.8, 4),
]


class FakeQuery:
    """打桩 SeatDeviceQuery（query_device_latest / timerange / aggregate）。"""

    def __init__(self, latest=None, timerange=None, aggregates=None):
        self._latest = latest or {}
        self._timerange = timerange or {}
        self._aggregates = aggregates or {}

    def query_device_latest(self, device_id, lookback="5m"):
        return self._latest.get(device_id, [])

    def query_device_timerange(self, device_id, start="-24h", end=None,
                               fields=None, limit=5000):
        records = self._timerange.get(device_id, [])
        if fields:
            return [r for r in records if r.get("_field") in fields]
        return records

    def query_device_aggregate(self, device_id, start, end, window="5m",
                               fn="mean", fields=None):
        return self._aggregates.get(device_id, [])


def _make_app(fake_query: FakeQuery, fake_stats=None) -> TestClient:
    """构造带打桩依赖的测试应用（拓扑端点用真实泡沫线拓扑 JSON）。"""
    app = FastAPI()
    app.include_router(fr.router)
    fr.get_device_query = lambda line="foam_line": fake_query
    if fake_stats is not None:
        fr.get_stats = lambda line="foam_line": fake_stats
    return TestClient(app)


# ============================================================
# 1. 拓扑端点（真实拓扑 JSON，无需打桩）
# ============================================================

def test_topology_full():
    client = _make_app(FakeQuery())
    resp = client.get("/api/foam/topology")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["meta"]["bucket"] == "foam_line_data"
    assert body["meta"]["takt_time_s"] == 22.5
    assert body["meta"]["target_daily_output"] == 2850
    assert body["valid_station_ids"] == ["LOOP"]
    assert set(body["valid_equipment_ids"]) == {"HK1", "HK2", "POUR1", "POUR2", "WAX1"}
    # 工艺流: POUR1/POUR2 → LOOP
    flows = body["edges"]["process_flow"]
    assert all(f["to"] == "LOOP" for f in flows)
    assert {f["from"] for f in flows} == {"POUR1", "POUR2"}
    # 缺陷产出: LOOP → ERR-F1/F2/F3
    defects = body["edges"]["defect_production"]
    assert {f["to"] for f in defects} == {"ERR-F1", "ERR-F2", "ERR-F3"}


def test_devices_list_all_and_filter():
    client = _make_app(FakeQuery())
    resp = client.get("/api/foam/devices")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 14  # 1 station + 5 equipment + 3 material + 2 product + 3 error

    # 仅设备
    resp = client.get("/api/foam/devices?category=equipment")
    ids = [d["id"] for d in resp.json()["devices"]]
    assert set(ids) == {"HK1", "HK2", "POUR1", "POUR2", "WAX1"}

    # 关键字模糊搜索
    resp = client.get("/api/foam/devices?keyword=发泡机")
    ids = [d["id"] for d in resp.json()["devices"]]
    assert set(ids) == {"HK1", "HK2"}

    # 字段选择
    resp = client.get("/api/foam/devices?category=station&fields=id,name,measurement,mqtt_topic")
    dev = resp.json()["devices"][0]
    assert dev == {
        "id": "LOOP", "name": "干部环形线",
        "measurement": "LOOP", "mqtt_topic": "foam_line/LOOP/mold_temp",
    }


def test_devices_list_bad_category_and_field():
    client = _make_app(FakeQuery())
    resp = client.get("/api/foam/devices?category=unknown_cat")
    assert resp.status_code == 400
    resp = client.get("/api/foam/devices?fields=id,unknown_field")
    assert resp.status_code == 400


# ============================================================
# 2. 时序端点
# ============================================================

def test_device_latest_hk1():
    client = _make_app(FakeQuery(latest={"HK1": HK1_LATEST}))
    resp = client.get("/api/foam/devices/HK1/latest")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["device_name"] == "高压发泡机1"
    assert body["run_status"] == "RUNNING"
    assert body["run_status_label"] == "运行中"
    assert body["alarm_code"] == 0
    assert body["latest_values"]["pour_count"] == 8123.0
    assert body["latest_values"]["pour_actual_weight_kg"] == 2.812
    assert body["latest_time"] is not None


def test_device_latest_alarm_normalization():
    """alarm_code 非 0 → run_status=ALARM。"""
    client = _make_app(FakeQuery(latest={"HK2": HK2_LATEST}))
    resp = client.get("/api/foam/devices/HK2/latest")
    body = resp.json()
    assert body["run_status"] == "ALARM"
    assert body["alarm_code"] == 102


def test_device_data_field_summary():
    client = _make_app(FakeQuery(timerange={"HK1": HK1_DEVIATION}))
    resp = client.get("/api/foam/devices/HK1/data?fields=weight_deviation_g")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 5
    summary = body["field_summary"]["weight_deviation_g"]
    assert summary["count"] == 5
    assert summary["min"] == 8.0
    assert summary["max"] == 15.0
    assert summary["mean"] == 11.2


def test_device_latest_query_error_502():
    client = _make_app(FakeQuery(latest={"HK1": [{"error": "influx down"}]}))
    resp = client.get("/api/foam/devices/HK1/latest")
    assert resp.status_code == 502


def test_unknown_device_404():
    client = _make_app(FakeQuery())
    resp = client.get("/api/foam/devices/XYZ/latest")
    assert resp.status_code == 404


# ============================================================
# 3. 整线总览
# ============================================================

def test_overview():
    fake = FakeQuery(
        latest={"HK1": HK1_LATEST, "HK2": HK2_LATEST, "LOOP": LOOP_LATEST},
        timerange={"HK1": HK1_WINDOW},
        aggregates={
            "HK1": [_rec("weight_deviation_g", 11.2, 0)],
            "HK2": [_rec("weight_deviation_g", -8.3, 0)],
        },
    )
    client = _make_app(fake)
    resp = client.get("/api/foam/overview?lookback=1h")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"

    prod = body["production"]
    assert prod["hk1_pour_count"] == 8123.0
    assert prod["hk2_pour_count"] == 8122.0
    assert prod["total_pours"] == 16245.0
    assert prod["loop_parts_out"] == 15993.0
    assert prod["total_output_today"] == 2231.0
    assert prod["empty_pour_count"] == 1
    assert prod["empty_pour_slots"] == 62
    assert prod["empty_pour_rate_pct"] == pytest.approx(1.61, abs=0.01)

    quality = body["quality"]
    assert quality["avg_weight_deviation_g"]["HK1"] == 11.2
    assert quality["avg_weight_deviation_g"]["HK2"] == -8.3
    assert quality["mold_temp_exceed_count"] == 3.0

    process = body["process"]
    assert process["hk1_iso_mixhead_temp_c"] == 28.1
    assert process["loop_line_speed_m_min"] == 11.9

    alarms = {a["device_id"]: a for a in body["alarms"]}
    assert alarms["HK1"]["status"] == "RUNNING"
    assert alarms["HK2"]["status"] == "ALARM"
    assert alarms["HK2"]["alarm_code"] == 102
    assert alarms["LOOP"]["status"] == "RUNNING"


# ============================================================
# 4. 产线专项端点
# ============================================================

def test_molds_temps():
    client = _make_app(FakeQuery(latest={"LOOP": LOOP_LATEST}))
    resp = client.get("/api/foam/molds/temps")
    assert resp.status_code == 200
    body = resp.json()
    summary = body["summary"]
    assert summary["n_molds"] == 3
    assert summary["mold_temp_exceed_count"] == 3.0
    assert summary["min_actual_temp_c"] == 58.9
    assert summary["max_actual_temp_c"] == 64.1
    assert summary["mean_actual_temp_c"] == pytest.approx(61.4, abs=0.01)
    molds = {m["mold_no"]: m for m in body["molds"]}
    assert molds[1] == {"mold_no": 1, "set_temp_c": 60.8, "actual_temp_c": 61.2}
    assert molds[3]["actual_temp_c"] == 64.1


def test_pouring_weight_deviation():
    client = _make_app(FakeQuery(timerange={"HK1": HK1_DEVIATION}))
    resp = client.get("/api/foam/pouring/weight-deviation?device_id=HK1")
    assert resp.status_code == 200
    data = resp.json()["data"]["HK1"]
    assert data["device_name"] == "高压发泡机1"
    assert data["n_samples"] == 5
    assert data["mean_deviation_g"] == 11.2
    assert data["min_deviation_g"] == 8.0
    assert data["max_deviation_g"] == 15.0
    assert data["latest_pour"] == {
        "pour_set_weight_kg": 2.8, "pour_actual_weight_kg": 2.812,
    }

    # 非法设备
    resp = client.get("/api/foam/pouring/weight-deviation?device_id=LOOP")
    assert "error" in resp.json()["data"]["LOOP"]


def test_mixhead_temps():
    client = _make_app(FakeQuery(latest={"HK1": HK1_LATEST, "HK2": HK2_LATEST}))
    resp = client.get("/api/foam/mixhead/temps?device_id=HK1,HK2")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert set(data["HK1"]["temps"]) == {
        "iso1_mixhead_temp_c", "iso2_mixhead_temp_c",
        "poly1_mixhead_temp_c", "poly2_mixhead_temp_c",
        "poly3_mixhead_temp_c", "poly4_mixhead_temp_c",
    }
    assert data["HK1"]["temps"]["iso1_mixhead_temp_c"] == 28.1
    assert data["HK2"]["temps"]["iso1_mixhead_temp_c"] == 28.3


def test_alarms():
    fake = FakeQuery(
        latest={"HK1": HK1_LATEST, "HK2": HK2_LATEST, "LOOP": LOOP_LATEST},
        timerange={
            # HK2 窗口内 2 条报警记录
            "HK2": HK2_LATEST + [
                _rec("pour_count", 8100.0, 0, status="ALARM", alarm_code=105),
            ],
        },
    )
    client = _make_app(fake)
    resp = client.get("/api/foam/alarms")
    assert resp.status_code == 200
    body = resp.json()
    assert body["line_status"] == "ALARM"
    assert [d["device_id"] for d in body["active_alarm_devices"]] == ["HK2"]
    by_dev = {d["device_id"]: d for d in body["devices"]}
    assert by_dev["HK2"]["alarm_records_in_window"] == 7
    assert by_dev["HK1"]["alarm_records_in_window"] == 0
    assert by_dev["LOOP"]["alarm_records_in_window"] == 0


# ============================================================
# 5. 整线统计（打桩 SeatStatsCalculator）
# ============================================================

class FakeStats:
    def compute_line_overview(self, lookback="1h"):
        return {
            "status": "ok",
            "generated_at": "2026-08-21T09:00:00+08:00",
            "lookback": lookback,
            "line_status": "RUNNING",
            "alarm_stations": [],
            "waiting_stations": [],
            "line": {"total_output": 2231, "oee_pct": 87.5},
            "stations": [{"device_id": "LOOP", "stats": {"total_output": 2231}}],
            "auxiliary": [],
            "daily": {"output_today": 2231, "target_daily_output": 2850,
                      "achievement_pct": 78.3},
        }


def test_stats():
    client = _make_app(FakeQuery(), fake_stats=FakeStats())
    resp = client.get("/api/foam/stats?lookback=1h")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["line_name"] == "延锋座椅发泡线"
    assert body["line"]["total_output"] == 2231
    assert body["daily"]["achievement_pct"] == 78.3


def test_stats_error_502():
    class ErrorStats:
        def compute_line_overview(self, lookback="1h"):
            return {"error": "influx down"}

    client = _make_app(FakeQuery(), fake_stats=ErrorStats())
    resp = client.get("/api/foam/stats")
    assert resp.status_code == 502
