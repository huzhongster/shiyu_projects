# -*- coding: utf-8 -*-
"""
/api/production/* 生产制造管理接口 — 扩展边界测试
=================================================
在 test_production_api.py 基础覆盖之上，补充：

  1. 参数边界：page_size 越界 422、page 越界 422、分页透传
  2. 500 容错：工单/人员/排班/维保/ECN 新建时 repo 抛异常 → 500
  3. 实时产线：material-flow / line-status / line-config 计算异常 → 500
  4. 筛选透传：工单 status/line_id/keyword、人员 team/keyword、维保 equip_code/status
  5. 排班按日期/班次筛选；ECN 列表按 status/ecn_type 筛选
  6. 工单列表空数据、甘特图空数据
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


def _make_app(repo_overrides: dict | None = None, calc_cls=None,
              line_config=None):
    """构造 app；repo_overrides 可覆盖单个 repo 方法（如抛异常）。"""
    app = FastAPI()
    app.include_router(production_routes.router)
    r = production_routes.scm_repo
    base = {
        "list_prod_orders": lambda **k: ([dict(ORDER)], 1),
        "get_prod_order": lambda order_no: dict(ORDER) if order_no == ORDER["order_no"] else None,
        "create_prod_order": lambda data: 1,
        "update_prod_order_status": (
            lambda order_no, status, actual_qty=None:
            1 if order_no == ORDER["order_no"] else 0
        ),
        "replace_prod_schedules": lambda order_no, schedules: len(schedules),
        "list_gantt_schedules": lambda **k: [dict(SCHEDULES[0], order_no=ORDER["order_no"])],
        "list_employees": lambda **k: ([dict(EMP)], 1),
        "get_employee": lambda emp_no: dict(EMP) if emp_no == "OP01" else None,
        "create_employee": lambda data: 2,
        "list_rosters": lambda **k: [{"id": 1, "shift_date": "2026-08-01",
                                      "shift": "A", "emp_no": "OP01", "name": "王建国"}],
        "create_roster": lambda data: 3,
        "list_maintain": lambda **k: ([{"id": 1, "equip_code": "EQ-R10",
                                        "maintain_type": "保养", "status": "planned"}], 1),
        "create_maintain": lambda data: 4,
        "complete_maintain": lambda record_id: 1 if record_id == 1 else 0,
        "list_ecn": lambda **k: ([{"ecn_no": "ECN-2026-0001", "ecn_type": "工艺",
                                   "status": "implemented"}], 1),
        "get_ecn": lambda ecn_no: ({"ecn_no": ecn_no, "ecn_type": "工艺",
                                    "impacts": [{"ref_table": "aps_bom"}]}
                                   if ecn_no == "ECN-2026-0001" else None),
        "create_ecn": lambda data: 5,
        "update_ecn_status": (
            lambda ecn_no, status, approved_by=None:
            1 if ecn_no == "ECN-2026-0001" else 0
        ),
    }
    if repo_overrides:
        base.update(repo_overrides)
    for name, fn in base.items():
        setattr(r, name, fn)

    production_routes.LINE_CONFIG = line_config or {
        "seat_rail": {"bucket": "seat_rail_line_data",
                      "topology_path": "/tmp/t.json", "description": "装配线"},
    }

    class FakeCalc:
        def __init__(self, bucket=None, topology_path=None):
            self.bucket = bucket

        def compute_line_overview(self, lookback="1h"):
            return {
                "status": "ok", "generated_at": "2026-08-01T10:00:00",
                "lookback": lookback, "line_status": "running",
                "alarm_stations": [], "waiting_stations": [],
                "line": {}, "stations": [], "auxiliary": [], "daily": {},
            }

    production_routes.SeatStatsCalculator = calc_cls or FakeCalc
    return TestClient(app)


class TestParamValidation:
    def test_page_size_overflow(self):
        client = _make_app()
        resp = client.get("/api/production/orders", params={"page_size": 201})
        assert resp.status_code == 422

    def test_page_zero(self):
        client = _make_app()
        resp = client.get("/api/production/orders", params={"page": 0})
        assert resp.status_code == 422

    def test_paging_passthrough(self):
        client = _make_app()
        seen = {}

        def spy(**kw):
            seen.update(kw)
            return ([dict(ORDER)], 1)
        production_routes.scm_repo.list_prod_orders = spy
        client.get("/api/production/orders",
                   params={"status": "in_progress", "line_id": "seat_rail",
                           "keyword": "主驾驶", "page": 2, "page_size": 50})
        assert seen["status"] == "in_progress"
        assert seen["line_id"] == "seat_rail"
        assert seen["keyword"] == "主驾驶"
        assert seen["page"] == 2 and seen["page_size"] == 50

    def test_roster_filters_passthrough(self):
        client = _make_app()
        seen = {}

        def spy(**kw):
            seen.update(kw)
            return [{"id": 1}]
        production_routes.scm_repo.list_rosters = spy
        client.get("/api/production/rosters",
                   params={"shift_date": "2026-08-01", "line_id": "seat_rail",
                           "shift": "A"})
        assert seen["shift_date"] == "2026-08-01"
        assert seen["shift"] == "A"
        assert seen["line_id"] == "seat_rail"

    def test_maintain_filters_passthrough(self):
        client = _make_app()
        seen = {}

        def spy(**kw):
            seen.update(kw)
            return ([{"id": 1}], 1)
        production_routes.scm_repo.list_maintain = spy
        client.get("/api/production/maintenance",
                   params={"equip_code": "EQ-R10", "status": "planned"})
        assert seen["equip_code"] == "EQ-R10"
        assert seen["status"] == "planned"

    def test_ecn_filters_passthrough(self):
        client = _make_app()
        seen = {}

        def spy(**kw):
            seen.update(kw)
            return ([{"ecn_no": "E1"}], 1)
        production_routes.scm_repo.list_ecn = spy
        client.get("/api/production/ecn",
                   params={"status": "approved", "ecn_type": "工艺"})
        assert seen["status"] == "approved"
        assert seen["ecn_type"] == "工艺"

    def test_empty_list(self):
        client = _make_app(repo_overrides={
            "list_prod_orders": lambda **k: ([], 0),
            "list_gantt_schedules": lambda **k: [],
        })
        data = client.get("/api/production/orders").json()
        assert data["total"] == 0 and data["items"] == []
        data = client.get("/api/production/orders/gantt").json()
        assert data["total"] == 0

    def test_ecn_detail_includes_impacts(self):
        client = _make_app()
        data = client.get("/api/production/ecn/ECN-2026-0001").json()
        assert data["impacts"] == [{"ref_table": "aps_bom"}]


class TestCreateErrors:
    def test_create_order_repo_error(self):
        client = _make_app(repo_overrides={
            "create_prod_order": lambda data: (_ for _ in ()).throw(RuntimeError("dup key")),
        })
        resp = client.post("/api/production/orders",
                           json={"order_no": "MO-20260801-999"})
        assert resp.status_code == 500
        assert "dup key" in resp.json()["detail"]

    def test_create_employee_repo_error(self):
        client = _make_app(repo_overrides={
            "create_employee": lambda data: (_ for _ in ()).throw(RuntimeError("db down")),
        })
        resp = client.post("/api/production/personnel", json=EMP)
        assert resp.status_code == 500

    def test_create_roster_repo_error(self):
        client = _make_app(repo_overrides={
            "create_roster": lambda data: (_ for _ in ()).throw(RuntimeError("db down")),
        })
        resp = client.post("/api/production/rosters",
                           json={"shift_date": "2026-08-01", "emp_no": "OP01"})
        assert resp.status_code == 500

    def test_create_maintain_repo_error(self):
        client = _make_app(repo_overrides={
            "create_maintain": lambda data: (_ for _ in ()).throw(RuntimeError("db down")),
        })
        resp = client.post("/api/production/maintenance",
                           json={"equip_code": "EQ-R10", "plan_date": "2026-08-10"})
        assert resp.status_code == 500

    def test_create_ecn_repo_error(self):
        client = _make_app(repo_overrides={
            "create_ecn": lambda data: (_ for _ in ()).throw(RuntimeError("db down")),
        })
        resp = client.post("/api/production/ecn",
                           json={"ecn_no": "ECN-2026-0999", "ecn_type": "工艺"})
        assert resp.status_code == 500

    def test_order_not_found_500_from_calc(self):
        """material-flow 计算抛异常 → 500"""
        class BoomCalc:
            def __init__(self, bucket=None, topology_path=None):
                pass

            def compute_line_overview(self, lookback="1h"):
                raise RuntimeError("influx down")
        client = _make_app(calc_cls=BoomCalc)
        resp = client.get("/api/production/material-flow",
                          params={"line": "seat_rail"})
        assert resp.status_code == 500
        assert "influx down" in resp.json()["detail"]

    def test_line_status_500_from_calc(self):
        class BoomCalc:
            def __init__(self, bucket=None, topology_path=None):
                pass

            def compute_line_overview(self, lookback="1h"):
                raise RuntimeError("influx down")
        client = _make_app(calc_cls=BoomCalc)
        resp = client.get("/api/production/line-status",
                          params={"line": "seat_rail"})
        assert resp.status_code == 500

    def test_line_config_500(self):
        """SeatTopology 构造/读取失败 → 500（内部 import，需 sys.modules 打桩）"""
        app = FastAPI()
        app.include_router(production_routes.router)
        r = production_routes.scm_repo
        for name, fn in {
            "list_prod_orders": lambda **k: ([], 0),
            "get_prod_order": lambda o: None,
            "create_prod_order": lambda d: 1,
            "update_prod_order_status": lambda o, s, a=None: 0,
            "replace_prod_schedules": lambda o, s: 0,
            "list_gantt_schedules": lambda **k: [],
            "list_employees": lambda **k: ([], 0),
            "get_employee": lambda e: None,
            "create_employee": lambda d: 1,
            "list_rosters": lambda **k: [],
            "create_roster": lambda d: 1,
            "list_maintain": lambda **k: ([], 0),
            "create_maintain": lambda d: 1,
            "complete_maintain": lambda i: 0,
            "list_ecn": lambda **k: ([], 0),
            "get_ecn": lambda e: None,
            "create_ecn": lambda d: 1,
            "update_ecn_status": lambda e, s, a=None: 0,
        }.items():
            setattr(r, name, fn)
        production_routes.LINE_CONFIG = {
            "seat_rail": {"bucket": "b", "topology_path": "/nonexistent.json"},
        }
        production_routes.SeatStatsCalculator = lambda bucket=None, topology_path=None: None

        import types
        import sys as _sys

        class BoomTopo:
            def __init__(self, topology_path=None):
                raise RuntimeError("topo file missing")

        fake_mod = types.ModuleType("seat_topology")
        fake_mod.SeatTopology = BoomTopo
        orig_mod = _sys.modules.get("seat_topology")
        _sys.modules["seat_topology"] = fake_mod
        try:
            resp = TestClient(app).get("/api/production/line-config",
                                       params={"line": "seat_rail"})
            assert resp.status_code == 500
            assert "topo file missing" in resp.json()["detail"]
        finally:
            if orig_mod is not None:
                _sys.modules["seat_topology"] = orig_mod
            else:
                _sys.modules.pop("seat_topology", None)
