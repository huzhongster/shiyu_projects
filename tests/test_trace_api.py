# -*- coding: utf-8 -*-
"""
/api/trace/serial/{serial} 单品序列号追溯接口测试
==================================================
纯 Mock InfluxDB 层（SeatTopology / SeatDeviceQuery 打桩），验证：

  1. 产线不支持 → 400（仅 seat_rail）
  2. 序列号格式不符 → 400
  3. direction 非法 → 400
  4. 序列号不存在 → 404
  5. forward 追溯：chain 顺序 ST00→…→ST90，按同一 slot 时间戳命中
     （上游 sequence = 尝试号 ≠ ST90 合格号）
  6. backward 追溯：chain 逆序
  7. /api/trace/serial 格式说明
"""
from __future__ import annotations

from pathlib import Path
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(PROJECT_ROOT),
           str(PROJECT_ROOT) + "/skills/_shared",
           str(PROJECT_ROOT) + "/skills/seat-device-query/scripts",
           str(PROJECT_ROOT) + "/skills/influxdb-skill/scripts"):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from routes import trace_routes  # noqa: E402

_ORIG_LINE_CONFIG = trace_routes.LINE_CONFIG
_ORIG_TOPO = trace_routes.SeatTopology
_ORIG_QUERY = trace_routes.SeatDeviceQuery

SERIAL = "RAIL-20260811-000042"
STATIONS = ["ST00", "ST30", "ST50", "ST70", "ST90"]
T90 = "2026-08-11T10:00:00Z"
# 同一 slot 内全部工位共享同一时间戳（与 ST90 的 T90 相同）
# 上游 sequence = 全局尝试号（45）≠ ST90 合格号（42）
ATTEMPT_SEQ = 45.0
# 上游噪声记录（不同 slot 时间戳，不应被选中）
NOISE_TS = "2026-08-11T09:55:00Z"


@pytest.fixture(autouse=True)
def _restore_after():
    yield
    trace_routes.LINE_CONFIG = _ORIG_LINE_CONFIG
    trace_routes.SeatTopology = _ORIG_TOPO
    trace_routes.SeatDeviceQuery = _ORIG_QUERY


def _st90_records():
    return [
        {"_field": "sequence", "_value": 42.0, "_time": T90,
         "status": "ok", "alarm_code": None, "inspection_result": "PASS"},
        {"_field": "torque_nm", "_value": 17.5, "_time": T90,
         "status": "ok", "alarm_code": None, "inspection_result": "PASS"},
    ]


def _station_records(nid: str):
    if nid not in STATIONS or nid == "ST90":
        return []
    return [
        {"_field": "sequence", "_value": ATTEMPT_SEQ, "_time": T90,
         "status": "running", "alarm_code": None, "inspection_result": None},
        {"_field": "param_a", "_value": 3.14, "_time": T90,
         "status": "running", "alarm_code": None, "inspection_result": None},
        # 其他 slot 的噪声记录（不应被选中）
        {"_field": "sequence", "_value": 41.0, "_time": NOISE_TS,
         "status": "running", "alarm_code": None, "inspection_result": None},
    ]


class FakeTopo:
    def __init__(self, topology_path=None):
        self.raw_data = {
            "nodes": {"stations": {nid: {"name": f"{nid} 工位"} for nid in STATIONS}},
        }


class FakeQuery:
    def __init__(self, bucket=None, topo=None):
        self.bucket = bucket
        self.topo = topo

    def _execute(self, query: str):
        if 'serial_number == "' + SERIAL + '"' in query:
            return _st90_records()
        for nid in STATIONS:
            if f'r._measurement == "{nid}"' in query:
                return _station_records(nid)
        return []


def _make_app():
    app = FastAPI()
    app.include_router(trace_routes.router)
    trace_routes.LINE_CONFIG = {
        "seat_rail": {"bucket": "seat_rail_line_data", "topology_path": "/fake/topo.json"},
    }
    trace_routes.SeatTopology = FakeTopo
    trace_routes.SeatDeviceQuery = FakeQuery
    return TestClient(app)


class TestValidation:
    def test_line_not_supported(self):
        client = _make_app()
        resp = client.get(f"/api/trace/serial/{SERIAL}", params={"line": "seat_line"})
        assert resp.status_code == 400
        assert "不支持" in resp.json()["detail"]

    def test_bad_serial_format(self):
        client = _make_app()
        for bad in ("RAIL-ABCD", "abc-20260811-000042", "RAIL-20260811-42"):
            resp = client.get(f"/api/trace/serial/{bad}")
            assert resp.status_code == 400, bad
            assert "RAIL-YYYYMMDD-NNNNNN" in resp.json()["detail"]
        # 空路径会 307 重定向到 /api/trace/serial（格式说明），不视为 400
        resp = client.get("/api/trace/serial/")
        assert resp.status_code == 200

    def test_bad_direction(self):
        client = _make_app()
        resp = client.get(f"/api/trace/serial/{SERIAL}", params={"direction": "sideways"})
        assert resp.status_code == 400

    def test_serial_not_found(self):
        client = _make_app()
        resp = client.get("/api/trace/serial/RAIL-20260811-999999")
        assert resp.status_code == 404
        assert "未找到" in resp.json()["detail"]


class TestTraceChain:
    def test_forward_chain(self):
        client = _make_app()
        resp = client.get(f"/api/trace/serial/{SERIAL}",
                          params={"direction": "forward", "window_hours": 4})
        assert resp.status_code == 200
        data = resp.json()
        assert data["serial"] == SERIAL
        assert data["line"] == "seat_rail"
        assert data["n_stations"] == len(STATIONS)
        assert data["n_found"] == len(STATIONS)
        # 顺序 ST00 → … → ST90
        assert [n["station"] for n in data["chain"]] == STATIONS
        # ST00 命中 + 工艺参数（同一 slot 时间戳 = T90）
        st00 = data["chain"][0]
        assert st00["found"] is True
        assert st00["sequence"] == ATTEMPT_SEQ  # 上游=全局尝试号, 非 ST90 合格号
        assert st00["time"] == "2026-08-11T10:00:00.000000Z"
        assert st00["params"] == {"param_a": 3.14}
        assert st00["status"] == "running"
        # ST90 末端节点
        st90 = data["chain"][-1]
        assert st90["found"] is True
        assert st90["time"] == "2026-08-11T10:00:00.000000Z"
        assert st90["inspection_result"] == "PASS"
        assert st90["params"] == {"torque_nm": 17.5}

    def test_backward_chain(self):
        client = _make_app()
        data = client.get(f"/api/trace/serial/{SERIAL}",
                          params={"direction": "backward"}).json()
        assert [n["station"] for n in data["chain"]] == list(reversed(STATIONS))
        assert data["direction"] == "backward"

    def test_missing_upstream_station(self):
        client = _make_app()
        trace_routes.LINE_CONFIG = {
            "seat_rail": {"bucket": "seat_rail_line_data",
                          "topology_path": "/fake/topo.json"},
        }

        class SparseTopo(FakeTopo):
            def __init__(self, topology_path=None):
                self.raw_data = {
                    "nodes": {"stations": {
                        "ST00": {"name": "ST00 工位"},
                        "ST50": {"name": "ST50 工位"},
                        "ST90": {"name": "ST90 工位"},
                    }},
                }
        trace_routes.SeatTopology = SparseTopo
        data = client.get(f"/api/trace/serial/{SERIAL}").json()
        assert data["n_stations"] == 3
        assert data["n_found"] == 3


class TestFormatHint:
    def test_hint(self):
        client = _make_app()
        data = client.get("/api/trace/serial").json()
        assert data["serial_format"] == "RAIL-YYYYMMDD-NNNNNN"
        assert data["example"] == SERIAL
        assert "seat_rail" in data["supported_lines"]
