# -*- coding: utf-8 -*-
"""
/api/production/* 生产制造管理接口测试
========================================
纯 Mock 数据库层（不依赖真实 MySQL / InfluxDB），验证：

  1. 工单：列表分页、详情 404、新建校验、状态流转校验、排程替换
  2. 人员/排班：列表、详情 404、新建校验
  3. 维保：列表、新建校验、完成 404
  4. 变更管理：列表、详情 404、新建、审批流转（非法状态 400 / 不存在 404）
  5. 物料流转/产线状态/产线配置（SeatStatsCalculator / SeatTopology 打桩）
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

from routes import production_routes  # noqa: E402

# 模块级打桩前的原始引用（测试后恢复，避免污染其他测试文件）
_ORIG_REPO = {
    name: getattr(production_routes.scm_repo, name)
    for name in (
        "list_prod_orders", "get_prod_order", "create_prod_order",
        "update_prod_order_status", "replace_prod_schedules",
        "list_gantt_schedules", "list_employees", "get_employee",
        "create_employee", "list_rosters", "create_roster",
        "list_maintain", "create_maintain", "complete_maintain",
        "list_ecn", "get_ecn", "create_ecn", "update_ecn_status",
    )
}
_ORIG_LINE_CONFIG = production_routes.LINE_CONFIG
_ORIG_CALC = production_routes.SeatStatsCalculator


@pytest.fixture(autouse=True)
def _restore_after():
    yield
    for name, val in _ORIG_REPO.items():
        setattr(production_routes.scm_repo, name, val)
    production_routes.LINE_CONFIG = _ORIG_LINE_CONFIG
    production_routes.SeatStatsCalculator = _ORIG_CALC


ORDER = {
    "order_no": "MO-20260801-001", "source_order_id": "SO-1",
    "product_category": "主驾驶座椅", "product_code": "P-001",
    "qty": 200, "actual_qty": 120, "line_id": "seat_rail",
    "priority": 1, "plan_start": "2026-08-01 08:00:00",
    "plan_end": "2026-08-05 17:00:00", "status": "in_progress",
}

EMP = {"emp_no": "OP01", "name": "王建国", "team": "A班",
       "skill_cert": "焊工证", "position": "班组长"}

SCHEDULES = [
    {"station": "ST00", "seq": 0, "plan_qty": 200, "actual_qty": 120,
     "plan_start": "2026-08-01 08:00:00", "plan_end": "2026-08-01 12:00:00"},
]


def _make_app():
    app = FastAPI()
    app.include_router(production_routes.router)
    r = production_routes.scm_repo
    r.list_prod_orders = lambda **k: ([dict(ORDER)], 1)
    r.get_prod_order = lambda order_no: dict(ORDER) if order_no == ORDER["order_no"] else None
    r.create_prod_order = lambda data: 1
    r.update_prod_order_status = (
        lambda order_no, status, actual_qty=None:
        1 if order_no == ORDER["order_no"] else 0
    )
    r.replace_prod_schedules = lambda order_no, schedules: len(schedules)
    r.list_gantt_schedules = lambda **k: [dict(SCHEDULES[0], order_no=ORDER["order_no"])]
    r.list_employees = lambda **k: ([dict(EMP)], 1)
    r.get_employee = lambda emp_no: dict(EMP) if emp_no == "OP01" else None
    r.create_employee = lambda data: 2
    r.list_rosters = lambda **k: [{"id": 1, "shift_date": "2026-08-01",
                                   "shift": "A", "emp_no": "OP01", "name": "王建国"}]
    r.create_roster = lambda data: 3
    r.list_maintain = lambda **k: ([{"id": 1, "equip_code": "EQ-R10",
                                     "maintain_type": "保养", "status": "planned"}], 1)
    r.create_maintain = lambda data: 4
    r.complete_maintain = lambda record_id: 1 if record_id == 1 else 0
    r.list_ecn = lambda **k: ([{"ecn_no": "ECN-2026-0001", "ecn_type": "工艺",
                                "status": "implemented"}], 1)
    r.get_ecn = lambda ecn_no: {"ecn_no": ecn_no, "ecn_type": "工艺",
                                "impacts": []} if ecn_no == "ECN-2026-0001" else None
    r.create_ecn = lambda data: 5
    r.update_ecn_status = (
        lambda ecn_no, status, approved_by=None:
        1 if ecn_no == "ECN-2026-0001" else 0
    )
    # 物料流转：打桩 LINE_CONFIG + SeatStatsCalculator
    production_routes.LINE_CONFIG = {
        "seat_rail": {"bucket": "seat_rail_line_data", "topology_path": "/tmp/t.json",
                      "description": "装配线"},
    }

    class FakeCalc:
        def compute_line_overview(self, lookback="1h"):
            return {
                "status": "ok", "generated_at": "2026-08-01T10:00:00",
                "lookback": lookback, "line_status": "running",
                "alarm_stations": [], "waiting_stations": [],
                "line": {}, "stations": [], "auxiliary": [], "daily": {},
            }
    production_routes.SeatStatsCalculator = lambda bucket=None, topology_path=None: FakeCalc()
    return TestClient(app)


class TestProdOrders:
    def test_list(self):
        client = _make_app()
        resp = client.get("/api/production/orders", params={"page": 1, "page_size": 10})
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert data["items"][0]["order_no"] == ORDER["order_no"]

    def test_detail_ok_and_404(self):
        client = _make_app()
        assert client.get(f"/api/production/orders/{ORDER['order_no']}").status_code == 200
        assert client.get("/api/production/orders/MO-NOT-FOUND").status_code == 404

    def test_gantt(self):
        client = _make_app()
        data = client.get("/api/production/orders/gantt",
                          params={"start": "2026-08-01", "end": "2026-08-05"}).json()
        assert data["total"] == 1
        assert data["items"][0]["order_no"] == ORDER["order_no"]

    def test_create_requires_order_no(self):
        client = _make_app()
        assert client.post("/api/production/orders", json={}).status_code == 400

    def test_create_ok_with_schedules(self):
        client = _make_app()
        resp = client.post("/api/production/orders",
                           json={"order_no": ORDER["order_no"], "schedules": SCHEDULES})
        assert resp.status_code == 200
        assert resp.json()["success"] is True

    def test_status_flow_invalid(self):
        client = _make_app()
        resp = client.patch(f"/api/production/orders/{ORDER['order_no']}/status",
                            params={"status": "bogus"})
        assert resp.status_code == 400

    def test_status_flow_ok_and_404(self):
        client = _make_app()
        ok = client.patch(f"/api/production/orders/{ORDER['order_no']}/status",
                          params={"status": "completed", "actual_qty": 200})
        assert ok.status_code == 200 and ok.json()["status"] == "completed"
        nf = client.patch("/api/production/orders/MO-NOT-FOUND/status",
                          params={"status": "completed"})
        assert nf.status_code == 404

    def test_replace_schedules_requires_list(self):
        client = _make_app()
        assert client.put(f"/api/production/orders/{ORDER['order_no']}/schedules",
                          json={}).status_code == 400
        ok = client.put(f"/api/production/orders/{ORDER['order_no']}/schedules",
                        json={"schedules": SCHEDULES})
        assert ok.status_code == 200 and ok.json()["n_schedules"] == 1


class TestPersonnel:
    def test_list_and_detail(self):
        client = _make_app()
        data = client.get("/api/production/personnel").json()
        assert data["total"] == 1 and data["items"][0]["emp_no"] == "OP01"
        assert client.get("/api/production/personnel/OP01").status_code == 200
        assert client.get("/api/production/personnel/OP99").status_code == 404

    def test_create_validation(self):
        client = _make_app()
        assert client.post("/api/production/personnel", json={}).status_code == 400
        ok = client.post("/api/production/personnel", json=EMP)
        assert ok.status_code == 200 and ok.json()["emp_no"] == "OP01"

    def test_rosters(self):
        client = _make_app()
        data = client.get("/api/production/rosters",
                          params={"shift_date": "2026-08-01", "shift": "A"}).json()
        assert data["total"] == 1
        assert client.post("/api/production/rosters", json={}).status_code == 400
        ok = client.post("/api/production/rosters",
                         json={"shift_date": "2026-08-01", "emp_no": "OP01", "shift": "A"})
        assert ok.status_code == 200


class TestMaintenance:
    def test_list(self):
        client = _make_app()
        data = client.get("/api/production/maintenance").json()
        assert data["total"] == 1 and data["items"][0]["equip_code"] == "EQ-R10"

    def test_create_validation(self):
        client = _make_app()
        assert client.post("/api/production/maintenance", json={}).status_code == 400
        ok = client.post("/api/production/maintenance",
                         json={"equip_code": "EQ-R10", "plan_date": "2026-08-10",
                               "maintain_type": "保养"})
        assert ok.status_code == 200

    def test_complete_ok_and_404(self):
        client = _make_app()
        assert client.patch("/api/production/maintenance/1/complete").status_code == 200
        assert client.patch("/api/production/maintenance/999/complete").status_code == 404


class TestECN:
    def test_list_and_detail(self):
        client = _make_app()
        data = client.get("/api/production/ecn").json()
        assert data["total"] == 1
        assert client.get("/api/production/ecn/ECN-2026-0001").status_code == 200
        assert client.get("/api/production/ecn/ECN-NOT-FOUND").status_code == 404

    def test_create_validation(self):
        client = _make_app()
        assert client.post("/api/production/ecn", json={}).status_code == 400
        ok = client.post("/api/production/ecn",
                         json={"ecn_no": "ECN-2026-0009", "ecn_type": "工艺",
                               "title": "t", "impacts": []})
        assert ok.status_code == 200

    def test_status_flow(self):
        client = _make_app()
        bad = client.patch("/api/production/ecn/ECN-2026-0001/status",
                           params={"status": "bogus"})
        assert bad.status_code == 400
        ok = client.patch("/api/production/ecn/ECN-2026-0001/status",
                          params={"status": "approved", "approved_by": "张工"})
        assert ok.status_code == 200
        nf = client.patch("/api/production/ecn/ECN-NOT-FOUND/status",
                          params={"status": "approved"})
        assert nf.status_code == 404


class TestLineView:
    def test_material_flow(self):
        client = _make_app()
        data = client.get("/api/production/material-flow",
                          params={"line": "seat_rail", "lookback": "24h"}).json()
        assert data["line"] == "seat_rail"
        assert data["line_status"] == "running"

    def test_material_flow_unknown_line(self):
        client = _make_app()
        assert client.get("/api/production/material-flow",
                          params={"line": "bogus"}).status_code == 400

    def test_line_status(self):
        client = _make_app()
        data = client.get("/api/production/line-status",
                          params={"line": "seat_rail"}).json()
        assert data["line_status"] == "running"
        assert data["alarm_stations"] == []
        assert data["generated_at"]

    def test_line_config_unknown_line(self):
        client = _make_app()
        assert client.get("/api/production/line-config",
                          params={"line": "bogus"}).status_code == 400
