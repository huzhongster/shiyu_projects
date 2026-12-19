# -*- coding: utf-8 -*-
"""
接口返回字段丰富（Phase 3）回归测试
====================================
针对生产域 / 供应链域 / 追溯域 / 产线域新增的派生字段做断言，
确保前端需要的字段存在且计算正确，同时验证既有字段不受影响。
"""
from __future__ import annotations

import json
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
from routes import supply_routes  # noqa: E402
from routes import trace_routes  # noqa: E402
from routes import seat_line_routes  # noqa: E402


# ============================================================
# 生产域
# ============================================================

_ORIG_PROD_REPO = {
    name: getattr(production_routes.scm_repo, name)
    for name in (
        "list_prod_orders", "get_prod_order", "create_prod_order",
        "update_prod_order_status", "replace_prod_schedules",
        "list_gantt_schedules", "list_employees", "get_employee",
        "create_employee", "list_rosters", "create_roster",
        "list_maintain", "create_maintain", "complete_maintain",
        "list_ecn", "get_ecn", "create_ecn", "update_ecn_status",
        "_rows",
    )
}
_ORIG_PROD_LINE_CONFIG = production_routes.LINE_CONFIG
_ORIG_PROD_CALC = production_routes.SeatStatsCalculator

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


@pytest.fixture()
def prod_client():
    for name, val in _ORIG_PROD_REPO.items():
        setattr(production_routes.scm_repo, name, val)
    production_routes.LINE_CONFIG = _ORIG_PROD_LINE_CONFIG
    production_routes.SeatStatsCalculator = _ORIG_PROD_CALC

    app = FastAPI()
    app.include_router(production_routes.router)
    r = production_routes.scm_repo
    r.list_prod_orders = lambda **k: ([dict(ORDER)], 1)
    r.get_prod_order = lambda order_no: dict(ORDER) if order_no == ORDER["order_no"] else None
    r.create_prod_order = lambda data: 1
    r.update_prod_order_status = lambda order_no, status, actual_qty=None: 1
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
    r.update_ecn_status = lambda ecn_no, status, approved_by=None: 1

    def fake_rows(sql, params=None):
        if "COUNT(*)" in sql and "shift_roster" in sql:
            return [{"cnt": 1}]
        if "shift_roster" in sql:
            return [{"id": 1, "shift_date": "2026-08-01",
                     "shift": "A", "emp_no": "OP01", "name": "王建国"}]
        return []
    r._rows = fake_rows
    # 工单详情包含内嵌排程
    production_routes.scm_repo.get_prod_order = (
        lambda order_no: {**dict(ORDER), "schedules": [dict(SCHEDULES[0])]}
        if order_no == ORDER["order_no"] else None
    )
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
    yield TestClient(app)


class TestProductionEnrichment:
    def test_orders_list_enriched(self, prod_client):
        data = prod_client.get("/api/production/orders").json()
        assert data["total"] == 1
        item = data["items"][0]
        assert item["progress_pct"] == 60.0
        assert item["remaining_qty"] == 80
        assert item["status_label"] == "生产中"
        assert "overdue" in item
        assert "schedule_count" in item
        assert item["order_no"] == ORDER["order_no"]
        # 根级 summary
        assert set(data["summary"]) >= {"status_counts", "overdue_count"}

    def test_orders_gantt_enriched(self, prod_client):
        data = prod_client.get("/api/production/orders/gantt").json()
        item = data["items"][0]
        assert item["progress_pct"] == 60.0
        assert item["remaining_qty"] == 80
        s = data["summary"]
        assert s["n_orders"] == 1
        assert s["n_schedules"] == 1
        assert s["plan_qty_total"] == 200
        assert s["actual_qty_total"] == 120
        assert s["overall_progress_pct"] == 60.0

    def test_order_detail_enriched(self, prod_client):
        data = prod_client.get(f"/api/production/orders/{ORDER['order_no']}").json()
        assert data["progress_pct"] == 60.0
        assert data["status_label"] == "生产中"
        ss = data["schedule_summary"]
        assert ss["n_schedules"] == 1
        assert ss["plan_qty_total"] == 200
        assert ss["actual_qty_total"] == 120
        assert ss["overall_progress_pct"] == 60.0

    def test_personnel_enriched(self, prod_client):
        data = prod_client.get("/api/production/personnel").json()
        item = data["items"][0]
        assert item["skill_list"] == ["焊工证"]
        assert "is_active" in item
        assert set(data["summary"]) >= {"team_counts", "n_active"}

    def test_personnel_detail_enriched(self, prod_client):
        data = prod_client.get("/api/production/personnel/OP01").json()
        assert data["skill_list"] == ["焊工证"]
        assert data["roster_count"] == 1
        assert data["recent_rosters"][0]["shift_label"] == "白班"
        assert "weekday" in data["recent_rosters"][0]

    def test_rosters_enriched(self, prod_client):
        data = prod_client.get("/api/production/rosters").json()
        row = data["items"][0]
        assert row["shift_label"] == "白班"
        assert "weekday" in row
        assert data["summary"]["n_records"] == 1
        assert data["summary"]["shift_counts"] == {"A": 1}

    def test_maintenance_enriched(self, prod_client):
        data = prod_client.get("/api/production/maintenance").json()
        item = data["items"][0]
        assert "due_in_days" in item
        assert "is_overdue" in item
        assert item["status_label"]
        assert set(data["summary"]) >= {"status_counts", "overdue_count"}

    def test_ecn_enriched(self, prod_client):
        data = prod_client.get("/api/production/ecn").json()
        item = data["items"][0]
        assert item["status_label"]
        assert "impact_count" in item
        assert set(data["summary"]) >= {"status_counts", "type_counts"}

    def test_ecn_detail_enriched(self, prod_client):
        data = prod_client.get("/api/production/ecn/ECN-2026-0001").json()
        assert "impact_count" in data
        assert "status_label" in data
        assert "days_open" in data

    def test_line_status_enriched(self, prod_client):
        data = prod_client.get("/api/production/line-status",
                               params={"line": "seat_rail"}).json()
        assert data["line_status"] == "running"
        assert "n_stations" in data
        assert "alarm_count" in data
        assert "waiting_count" in data
        assert "takt_time_s" in data
        assert "target_daily_output" in data


# ============================================================
# 供应链域
# ============================================================

_ORIG_SUP_APS = {
    name: getattr(supply_routes, name)
    for name in (
        "fetch_sales_orders", "fetch_inventory", "fetch_material_intransit",
        "fetch_outsourcing", "fetch_bom", "fetch_line_resources",
        "fetch_order_changes", "fetch_anomaly_history", "fetch_motor_noise_test",
    )
}
_ORIG_SUP_FORECAST = supply_routes.forecast_demand
_ORIG_SUP_LINE_CONFIG = supply_routes.LINE_CONFIG
_ORIG_SUP_REPO = {
    name: getattr(supply_routes.scm_repo, name)
    for name in (
        "list_latest_forecast", "latest_forecast_at", "list_purchase_orders",
        "get_purchase_order", "create_purchase_order", "update_purchase_order",
        "list_suppliers", "get_supplier", "create_supplier", "save_supplier_score",
        "list_delivery_risks", "_rows", "list_scm_events",
    )
}

SALES_ORDERS = [
    {"order_id": "SO-1", "customer_id": "lixiang_l9",
     "product_category": "主驾驶座椅", "product_code": "P-001",
     "order_qty": 100, "order_date": "2026-07-01",
     "due_date": "2026-08-15", "is_locked": 1, "delivery_status": "未交付"},
]
PO = {
    "po_number": "PO-20260801-001", "material_code": "M06",
    "material_name": "滑轨组件", "supplier": "芜湖滑轨精工",
    "order_qty": 1000, "received_qty": 0, "status": "in_transit",
}
SUPPLIER = {
    "supplier_code": "S05", "name": "芜湖滑轨精工", "category": "滑轨组件",
    "level": "A", "total_score": 97.5,
}
FORECAST_RESULT = {
    "categories": [
        {"category": "主驾驶座椅", "history_months": ["2026-01"],
         "history_values": [10], "forecast_horizon": 6,
         "forecast_values": [12, 13, 14, 15, 16, 17],
         "forecast_total": 87, "locked_floor": 10, "method": "hw"},
    ],
    "summary": {"n_categories": 1, "grand_total_forecast": 87},
}
RISKS = [
    {"order_id": "SO-1", "customer_id": "lixiang_l9", "product_code": "P-001",
     "due_date": "2026-08-15", "days_left": 3, "risk_level": "high",
     "risk_score": 85, "reason": "距交付仅 3 天", "checked_at": "2026-08-01 10:00:00"},
    {"order_id": "SO-2", "customer_id": "lixiang_l9", "product_code": "P-002",
     "due_date": "2026-09-10", "days_left": 30, "risk_level": "low",
     "risk_score": 20, "reason": "正常", "checked_at": "2026-08-01 10:00:00"},
]


@pytest.fixture()
def supply_client():
    for name, val in _ORIG_SUP_APS.items():
        setattr(supply_routes, name, val)
    supply_routes.forecast_demand = _ORIG_SUP_FORECAST
    supply_routes.LINE_CONFIG = _ORIG_SUP_LINE_CONFIG
    for name, val in _ORIG_SUP_REPO.items():
        setattr(supply_routes.scm_repo, name, val)

    app = FastAPI()
    app.include_router(supply_routes.router)
    supply_routes.fetch_sales_orders = lambda *a, **k: list(SALES_ORDERS)
    supply_routes.fetch_inventory = lambda *a, **k: [{"material_code": "M06",
                                                      "on_hand_qty": 500,
                                                      "safety_stock": 100}]
    supply_routes.fetch_material_intransit = lambda *a, **k: [{"material_code": "M01", "intransit_qty": 200}]
    supply_routes.fetch_outsourcing = lambda *a, **k: [{"task_id": 1}]
    supply_routes.fetch_bom = lambda *a, **k: [{"product_code": "P-001", "material_code": "M06"}]
    supply_routes.fetch_line_resources = lambda *a, **k: [{"line_id": "seat_rail"}]
    supply_routes.fetch_order_changes = lambda *a, **k: [{"order_id": "SO-1", "change_type": "改期"}]
    supply_routes.fetch_anomaly_history = lambda *a, **k: [{"anomaly_id": 1}]
    supply_routes.fetch_motor_noise_test = lambda *a, **k: [{"test_id": 1}]
    supply_routes.forecast_demand = lambda orders, horizon=6, locked_orders=None: dict(FORECAST_RESULT)

    r = supply_routes.scm_repo
    r.list_latest_forecast = lambda **k: [
        {"category": "主驾驶座椅", "forecast_total": 87,
         "calculated_at": "2026-08-01 02:30:00"},
    ]
    r.latest_forecast_at = lambda customer=None: "2026-08-01 02:30:00"
    r.list_purchase_orders = lambda **k: ([dict(PO)], 1)
    r.get_purchase_order = lambda po_number: dict(PO) if po_number == PO["po_number"] else None
    r.create_purchase_order = lambda data: 1
    r.update_purchase_order = lambda po_number, data: 1
    r.list_suppliers = lambda **k: ([dict(SUPPLIER)], 1)
    r.get_supplier = lambda code: dict(SUPPLIER) if code == "S05" else None
    r.create_supplier = lambda data: 2
    r.save_supplier_score = lambda data: 3
    r.list_delivery_risks = lambda **k: list(RISKS)
    r.list_scm_events = lambda **k: [{"id": 1, "domain": "purchase",
                                      "event_type": "order_status", "payload": {}}]

    def fake_rows(sql, params=None):
        if "spc_alarm_events" in sql:
            return [{"alarm_type": "red_run_8", "cnt": 5},
                    {"alarm_type": "beyond_ucl", "cnt": 2}]
        if "purchase_order" in sql:
            return [{"status": "in_transit", "cnt": 1}]
        return []
    r._rows = fake_rows
    supply_routes.LINE_CONFIG = {}
    yield TestClient(app)


class TestSupplyEnrichment:
    def test_purchase_orders_enriched(self, supply_client):
        data = supply_client.get("/api/supply/purchase-orders").json()
        item = data["items"][0]
        assert item["received_rate_pct"] == 0.0
        assert "amount" in item
        assert "delivery_status" in item
        assert item["status_label"]
        assert set(data["summary"]) >= {"status_counts", "open_amount"}

    def test_purchase_order_detail_enriched(self, supply_client):
        data = supply_client.get(f"/api/supply/purchase-orders/{PO['po_number']}").json()
        assert data["received_rate_pct"] == 0.0
        assert "delivery_status" in data
        assert "status_label" in data

    def test_suppliers_enriched(self, supply_client):
        data = supply_client.get("/api/supply/suppliers").json()
        item = data["items"][0]
        assert "open_po_count" in item
        assert "open_po_amount" in item
        assert "n_scores" in item
        assert set(data["summary"]) >= {"total", "active_count", "level_counts"}

    def test_delivery_risks_enriched(self, supply_client):
        data = supply_client.get("/api/supply/delivery-risks").json()
        items = data["items"]
        assert items[0]["due_soon"] is True
        assert items[0]["overdue"] is False
        assert items[0]["risk_level_label"] == "高"
        # 既有 summary 不受影响（精确断言）
        assert data["summary"] == {"high": 1, "medium": 0, "low": 1}
        # 新增顶层汇总
        assert data["overdue_count"] == 0
        assert data["due_soon_count"] == 1
        assert data["avg_risk_score"] == 52.5
        assert data["max_risk_score"] == 85
        assert len(data["top_risks"]) == 1

    def test_inventory_enriched(self, supply_client):
        data = supply_client.get("/api/supply/inventory").json()
        item = data["items"][0]
        assert item["stock_status"] == "ok"
        assert item["gap_qty"] == 400.0
        assert item["n_days_supply"] == 35.0
        s = data["summary"]
        assert s["n_items"] == 1
        assert s["total_on_hand"] == 500.0
        assert s["n_ok"] == 1

    def test_intransit_enriched(self, supply_client):
        data = supply_client.get("/api/supply/intransit").json()
        item = data["items"][0]
        assert "eta_days_left" in item
        assert "overdue" in item
        assert "is_arriving_soon" in item
        s = data["summary"]
        assert s["n_batches"] == 1
        assert s["total_intransit_qty"] == 200
        assert s["n_overdue"] == 0

    def test_forecast_enriched(self, supply_client):
        data = supply_client.get("/api/supply/forecast").json()
        cat = data["categories"][0]
        assert cat["history_total"] == 10.0
        assert cat["avg_history_monthly"] == 10.0
        assert cat["avg_forecast_monthly"] == 14.5
        assert cat["growth_pct"] == 45.0
        assert "forecast_month_labels" in cat
        assert data["summary"]["history_total"] == 10.0
        assert data["summary"]["locked_floor_total"] == 10.0

    def test_forecast_results_enriched(self, supply_client):
        data = supply_client.get("/api/supply/forecast/results").json()
        row = data["rows"][0] if "rows" in data else data["items"][0]
        assert "history_total" in row
        assert "forecast_max_monthly" in row
        s = data["summary"]
        assert s["n_categories"] == 1
        assert s["grand_total_forecast"] == 87

    def test_defect_pareto_enriched(self, supply_client):
        data = supply_client.get("/api/supply/defect-pareto").json()
        pareto = data["alarm_pareto"]
        assert pareto[0]["cumulative_count"] == 5
        assert abs(pareto[0]["cumulative_ratio"] - 5 / 7) < 0.01
        assert data["top_defect"]["alarm_type"] == "red_run_8"
        assert data["n_alarm_types"] == 2

    def test_events_enriched(self, supply_client):
        data = supply_client.get("/api/supply/events").json()
        s = data["summary"]
        assert s["n_events"] == 1
        assert s["by_domain"] == {"purchase": 1}
        assert s["by_type"] == {"order_status": 1}

    def test_overview_enriched(self, supply_client):
        data = supply_client.get("/api/supply/overview").json()
        # 既有字段精确不变
        assert data["purchase_order_by_status"] == {"in_transit": 1}
        assert data["delivery_risk_summary"] == {"high": 1, "low": 1}
        # 新增字段
        assert data["inventory_total_on_hand"] == 500
        assert data["intransit_qty_total"] == 200
        assert "open_po_count" in data
        assert "top_risks" in data
        assert len(data["top_risks"]) == 1
        assert data["recent_events"][0]["domain"] == "purchase"


# ============================================================
# 追溯域
# ============================================================

SERIAL = "RAIL-20260811-000045"
STATIONS = ["ST00", "ST30", "ST50", "ST70", "ST90"]
T90 = "2026-08-11T10:00:00Z"
ATTEMPT_SEQ = 45.0
NOISE_TS = "2026-08-11T09:55:00Z"

_ORIG_TRACE_LINE_CONFIG = trace_routes.LINE_CONFIG
_ORIG_TRACE_TOPO = trace_routes.SeatTopology
_ORIG_TRACE_QUERY = trace_routes.SeatDeviceQuery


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


@pytest.fixture()
def trace_client():
    trace_routes.LINE_CONFIG = _ORIG_TRACE_LINE_CONFIG
    trace_routes.SeatTopology = _ORIG_TRACE_TOPO
    trace_routes.SeatDeviceQuery = _ORIG_TRACE_QUERY

    app = FastAPI()
    app.include_router(trace_routes.router)
    trace_routes.LINE_CONFIG = {
        "seat_rail": {"bucket": "seat_rail_line_data", "topology_path": "/fake/topo.json"},
    }
    trace_routes.SeatTopology = FakeTopo
    trace_routes.SeatDeviceQuery = FakeQuery
    yield TestClient(app)


class TestTraceEnrichment:
    def test_serial_detail_enriched(self, trace_client):
        resp = trace_client.get(f"/api/trace/serial/{SERIAL}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["serial"] == SERIAL
        assert data["production_date"] == "2026-08-11"
        assert data["day_sequence"] == 45
        assert data["n_missing"] == 0
        assert data["ok_rate_pct"] == 100.0
        assert data["found_stations"] == STATIONS
        assert data["missing_stations"] == []
        assert data["trace_complete"] is True
        assert data["first_station"] == "ST00"
        assert data["last_station"] == "ST90"

    def test_serial_hint_enriched(self, trace_client):
        data = trace_client.get("/api/trace/serial/").json()
        assert data["n_stations"] == len(STATIONS)
        assert [s["station"] for s in data["station_list"]] == STATIONS
        assert "query_example" in data


# ============================================================
# 产线域（座椅线）
# ============================================================

_ORIG_SEAT_LINE_CONFIG = seat_line_routes.LINE_CONFIG
_ORIG_SEAT_TOPO = seat_line_routes.SeatTopology
_ORIG_SEAT_QUERY = seat_line_routes.SeatDeviceQuery
_ORIG_SEAT_CALC = seat_line_routes.SeatStatsCalculator


def _make_topo_json(tmp_path, meta=None):
    data = {
        "_meta": meta or {},
        "nodes": {
            "stations": {"ST00": {"name": "ST00 工位"}},
            "equipment": {
                "EQ01": {"name": "焊钳01", "type": "robot",
                         "measurement": "EQ01_measurement"},
                "EQ02": {"name": "焊钳02", "type": "robot"},
            },
            "auxiliary": {"A03": {"name": "料架"}},
        },
        "edges": {},
    }
    p = tmp_path / "topo.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


class FakeSeatQuery:
    def __init__(self, bucket=None, topo=None):
        pass

    def query_device_latest(self, device_id, lookback="5m"):
        return [
            {"_field": "temperature_c", "_value": 25.5,
             "_time": "2026-08-11T10:05:00Z", "status": "RUNNING"},
            {"_field": "current_a", "_value": 3.2,
             "_time": "2026-08-11T10:04:00Z", "status": "RUNNING"},
        ]

    def query_device_timerange(self, device_id, start=None, end=None,
                               fields=None, limit=5000):
        return [
            {"_field": "temperature_c", "_value": 20.0,
             "_time": "2026-08-11T08:00:00Z"},
            {"_field": "temperature_c", "_value": 25.5,
             "_time": "2026-08-11T09:00:00Z"},
            {"_field": "datetime", "_value": "2026-08-11 09:00:00",
             "_time": "2026-08-11T09:00:00Z"},
        ]


class FakeSeatTopo:
    def __init__(self, topology_path=None):
        pass

    def get_name(self, nid):
        return f"{nid} 工位"

    def normalize_device_id(self, device_id):
        return device_id.strip().upper()


class FakeSeatCalc:
    def __init__(self, bucket=None, topology_path=None):
        pass

    def compute_line_overview(self, lookback="1h"):
        return {
            "status": "ok", "generated_at": "2026-08-11T10:00:00",
            "lookback": lookback, "line_status": "running",
            "line": {}, "stations": [{"status": "RUNNING"}, {"status": "ALARM"}],
            "auxiliary": [{"status": "RUNNING"}], "daily": {},
        }


@pytest.fixture()
def seat_client(tmp_path):
    seat_line_routes.LINE_CONFIG = _ORIG_SEAT_LINE_CONFIG
    seat_line_routes.SeatTopology = _ORIG_SEAT_TOPO
    seat_line_routes.SeatDeviceQuery = _ORIG_SEAT_QUERY
    seat_line_routes.SeatStatsCalculator = _ORIG_SEAT_CALC
    seat_line_routes._topo_cache.clear()
    seat_line_routes._query_cache.clear()
    seat_line_routes._stats_cache.clear()

    topo_path = _make_topo_json(
        tmp_path, {"takt_time_s": 60, "target_daily_output": 1000,
                   "target_annual_output": 250000, "working_days_per_year": 250})
    seat_line_routes.LINE_CONFIG = {
        "test_line": {"bucket": "test_bucket",
                      "topology_path": str(topo_path),
                      "description": "测试产线"},
    }
    seat_line_routes.SeatTopology = FakeSeatTopo
    seat_line_routes.SeatDeviceQuery = FakeSeatQuery
    seat_line_routes.SeatStatsCalculator = FakeSeatCalc
    yield TestClient(_build_seat_app())


def _build_seat_app():
    app = FastAPI()
    app.include_router(seat_line_routes.router)
    return app


class TestSeatEnrichment:
    def test_devices_list_enriched(self, seat_client):
        data = seat_client.get("/api/seat/devices", params={"line": "test_line"}).json()
        # 既有 devices 列表键不变
        assert data["count"] == 4
        assert {d["id"] for d in data["devices"]} == {"ST00", "EQ01", "EQ02", "A03"}
        # 新增 summary
        assert data["summary"]["by_category"] == {
            "stations": 1, "equipment": 2, "auxiliary": 1}
        assert data["summary"]["n_categories"] == 3

    def test_device_latest_enriched(self, seat_client):
        data = seat_client.get("/api/seat/devices/EQ01/latest",
                               params={"line": "test_line"}).json()
        assert data["latest_values"] == {"temperature_c": 25.5, "current_a": 3.2}
        assert data["latest_time"] == "2026-08-11T10:05:00Z"
        assert data["run_status"] == "RUNNING"
        assert data["run_status_label"] == "运行中"
        assert data["n_fields"] == 2
        # 既有 records 不变
        assert data["count"] == 2

    def test_device_data_enriched(self, seat_client):
        data = seat_client.get("/api/seat/devices/EQ01/data",
                               params={"line": "test_line"}).json()
        fs = data["field_summary"]["temperature_c"]
        assert fs["count"] == 2
        assert fs["min"] == 20.0
        assert fs["max"] == 25.5
        assert abs(fs["mean"] - 22.75) < 0.001
        # 字符串字段不参与统计
        assert "datetime" not in data["field_summary"]
        assert data["n_fields"] == 1

    def test_line_stats_enriched(self, seat_client):
        data = seat_client.get("/api/seat/line/stats",
                               params={"line": "test_line"}).json()
        assert data["status"] == "ok"
        assert data["data"]["line_status"] == "running"
        meta = data["meta"]
        assert meta["takt_time_s"] == 60
        assert meta["target_daily_output"] == 1000
        assert data["station_count"] == 2
        assert data["auxiliary_count"] == 1
        assert data["n_alarm_stations"] == 1
