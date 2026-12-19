# -*- coding: utf-8 -*-
"""
/api/supply/* 供应链管理接口 — 扩展边界测试
===========================================
在 test_supply_api.py 基础覆盖之上，补充：

  1. 参数边界：forecast horizon/months 越界 422、delivery-risks limit 越界、
     defect-pareto days 越界、events limit 越界
  2. 500 容错：采购单/供应商/评分新建时 repo 抛异常 → 500
  3. 交付风险 latest_only=False 透传、risk_level 过滤透传
  4. 采购单筛选透传（status/supplier/keyword）+ 分页
  5. 需求预测：空订单容错、horizon 透传、locked_orders 传递
  6. 供应商评分缺字段 400；采购单更新空 body 404 语义
  7. 事件日志 event_key 过滤；overview 部分失败容错（aggregate 抛异常）
  8. defect-pareto 站 NG（LINE_CONFIG + NG_STATIONS 桩）与 InfluxDB 异常降级
  9. orders/order-changes/anomalies 日期参数透传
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
           str(PROJECT_ROOT) + "/skills/demand-forecast/scripts",
           str(PROJECT_ROOT) + "/skills/seat-device-query/scripts",
           str(PROJECT_ROOT) + "/skills/influxdb-skill/scripts"):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from routes import supply_routes  # noqa: E402

_ORIG_APS = {
    name: getattr(supply_routes, name)
    for name in (
        "fetch_sales_orders", "fetch_inventory", "fetch_material_intransit",
        "fetch_outsourcing", "fetch_bom", "fetch_line_resources",
        "fetch_order_changes", "fetch_anomaly_history", "fetch_motor_noise_test",
    )
}
_ORIG_FORECAST = supply_routes.forecast_demand
_ORIG_LINE_CONFIG = supply_routes.LINE_CONFIG
_ORIG_NG_STATIONS = supply_routes.NG_STATIONS
_ORIG_REPO = {
    name: getattr(supply_routes.scm_repo, name)
    for name in (
        "list_latest_forecast", "latest_forecast_at", "list_purchase_orders",
        "get_purchase_order", "create_purchase_order", "update_purchase_order",
        "list_suppliers", "get_supplier", "create_supplier", "save_supplier_score",
        "list_delivery_risks", "_rows", "list_scm_events",
    )
}


@pytest.fixture(autouse=True)
def _restore_after():
    yield
    for name, val in _ORIG_APS.items():
        setattr(supply_routes, name, val)
    supply_routes.forecast_demand = _ORIG_FORECAST
    supply_routes.LINE_CONFIG = _ORIG_LINE_CONFIG
    supply_routes.NG_STATIONS = _ORIG_NG_STATIONS
    for name, val in _ORIG_REPO.items():
        setattr(supply_routes.scm_repo, name, val)


SALES_ORDERS = [
    {"order_id": "SO-1", "customer_id": "lixiang_l9",
     "product_category": "主驾驶座椅", "product_code": "P-001",
     "order_qty": 100, "order_date": "2026-07-01",
     "due_date": "2026-08-15", "is_locked": 1, "delivery_status": "未交付"},
    {"order_id": "SO-2", "customer_id": "lixiang_l9",
     "product_category": "副驾驶座椅", "product_code": "P-002",
     "order_qty": 50, "order_date": "2026-07-10",
     "due_date": "2026-09-10", "is_locked": 0, "delivery_status": "未交付"},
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


def _make_app(repo_overrides: dict | None = None, aps_overrides: dict | None = None,
              forecast_result=None, line_config=None, ng_stations=None):
    app = FastAPI()
    app.include_router(supply_routes.router)
    aps = {
        "fetch_sales_orders": lambda *a, **k: [dict(o) for o in SALES_ORDERS],
        "fetch_inventory": lambda *a, **k: [{"material_code": "M06", "qty": 500}],
        "fetch_material_intransit": lambda *a, **k: [{"material_code": "M01", "intransit_qty": 200}],
        "fetch_outsourcing": lambda *a, **k: [{"task_id": 1}],
        "fetch_bom": lambda *a, **k: [{"product_code": "P-001", "material_code": "M06"}],
        "fetch_line_resources": lambda *a, **k: [{"line_id": "seat_rail"}],
        "fetch_order_changes": lambda *a, **k: [{"order_id": "SO-1", "change_type": "改期"}],
        "fetch_anomaly_history": lambda *a, **k: [{"anomaly_id": 1}],
        "fetch_motor_noise_test": lambda *a, **k: [{"test_id": 1}],
    }
    if aps_overrides:
        aps.update(aps_overrides)
    for name, fn in aps.items():
        setattr(supply_routes, name, fn)
    supply_routes.forecast_demand = (
        lambda orders, horizon=6, locked_orders=None: dict(forecast_result or FORECAST_RESULT)
    )

    r = supply_routes.scm_repo
    base = {
        "list_latest_forecast": lambda **k: [
            {"category": "主驾驶座椅", "forecast_total": 87,
             "calculated_at": "2026-08-01 02:30:00"},
        ],
        "latest_forecast_at": lambda customer=None: "2026-08-01 02:30:00",
        "list_purchase_orders": lambda **k: ([dict(PO)], 1),
        "get_purchase_order": lambda po_number: dict(PO) if po_number == PO["po_number"] else None,
        "create_purchase_order": lambda data: 1,
        "update_purchase_order": (
            lambda po_number, data: 1 if po_number == PO["po_number"] and data else 0
        ),
        "list_suppliers": lambda **k: ([dict(SUPPLIER)], 1),
        "get_supplier": lambda code: dict(SUPPLIER) if code == "S05" else None,
        "create_supplier": lambda data: 2,
        "save_supplier_score": lambda data: 3,
        "list_delivery_risks": lambda **k: [dict(r_) for r_ in RISKS],
        "list_scm_events": lambda **k: [{"id": 1, "domain": "purchase",
                                         "event_type": "order_status", "payload": {}}],
    }
    if repo_overrides:
        base.update(repo_overrides)
    for name, fn in base.items():
        setattr(r, name, fn)

    def fake_rows(sql, params=None):
        if "spc_alarm_events" in sql:
            return [{"alarm_type": "red_run_8", "cnt": 5},
                    {"alarm_type": "beyond_ucl", "cnt": 2}]
        if "purchase_order" in sql:
            return [{"status": "in_transit", "cnt": 1}]
        return []
    if "_rows" not in base:  # 未被 repo_overrides 覆盖时才注入默认 fake_rows
        r._rows = fake_rows

    supply_routes.LINE_CONFIG = line_config if line_config is not None else {}
    if ng_stations is not None:
        supply_routes.NG_STATIONS = ng_stations
    return TestClient(app)


class TestForecastParams:
    def test_horizon_bounds(self):
        client = _make_app()
        assert client.get("/api/supply/forecast", params={"horizon": 0}).status_code == 422
        assert client.get("/api/supply/forecast", params={"horizon": 13}).status_code == 422

    def test_months_bounds(self):
        client = _make_app()
        assert client.get("/api/supply/forecast", params={"months": 2}).status_code == 422
        assert client.get("/api/supply/forecast", params={"months": 37}).status_code == 422

    def test_horizon_and_locked_passthrough(self):
        client = _make_app()
        seen = {}

        def spy(orders, horizon=6, locked_orders=None):
            seen["horizon"] = horizon
            seen["locked"] = locked_orders
            return dict(FORECAST_RESULT)
        supply_routes.forecast_demand = spy
        client.get("/api/supply/forecast", params={"horizon": 3})
        assert seen["horizon"] == 3
        assert len(seen["locked"]) == 1  # 仅 is_locked=1 的 SO-1
        assert seen["locked"][0]["order_id"] == "SO-1"

    def test_forecast_empty_orders(self):
        client = _make_app(aps_overrides={"fetch_sales_orders": lambda *a, **k: []})
        data = client.get("/api/supply/forecast").json()
        assert data["order_window"]["n_orders"] == 0
        assert data["summary"]["n_categories"] == 1  # 预测桩仍返回

    def test_forecast_results_limit_bounds(self):
        client = _make_app()
        assert client.get("/api/supply/forecast/results",
                          params={"limit": 0}).status_code == 422
        assert client.get("/api/supply/forecast/results",
                          params={"limit": 201}).status_code == 422

    def test_forecast_results_customer_passthrough(self):
        client = _make_app()
        seen = {}
        orig_lf = supply_routes.scm_repo.list_latest_forecast

        def spy(**kw):
            seen.update(kw)
            return [{"category": "主驾驶座椅", "forecast_total": 87,
                     "calculated_at": "2026-08-01 02:30:00"}]
        supply_routes.scm_repo.list_latest_forecast = spy
        client.get("/api/supply/forecast/results", params={"customer": "lixiang_l9"})
        assert seen["customer"] == "lixiang_l9"
        supply_routes.scm_repo.list_latest_forecast = orig_lf


class TestPurchaseOrderParams:
    def test_list_filters_passthrough(self):
        client = _make_app()
        seen = {}

        def spy(**kw):
            seen.update(kw)
            return ([dict(PO)], 1)
        supply_routes.scm_repo.list_purchase_orders = spy
        client.get("/api/supply/purchase-orders",
                   params={"status": "in_transit", "supplier": "芜湖",
                           "keyword": "M06", "page": 2, "page_size": 50})
        assert seen["status"] == "in_transit"
        assert seen["supplier"] == "芜湖"
        assert seen["keyword"] == "M06"
        assert seen["page"] == 2 and seen["page_size"] == 50

    def test_page_size_bounds(self):
        client = _make_app()
        assert client.get("/api/supply/purchase-orders",
                          params={"page_size": 201}).status_code == 422
        assert client.get("/api/supply/purchase-orders",
                          params={"page": 0}).status_code == 422

    def test_create_repo_error(self):
        client = _make_app(repo_overrides={
            "create_purchase_order": lambda data: (_ for _ in ()).throw(RuntimeError("dup po")),
        })
        resp = client.post("/api/supply/purchase-orders",
                           json={"po_number": "PO-20260802-999"})
        assert resp.status_code == 500
        assert "dup po" in resp.json()["detail"]

    def test_update_empty_body_404(self):
        client = _make_app()
        resp = client.patch(f"/api/supply/purchase-orders/{PO['po_number']}", json={})
        assert resp.status_code == 404  # repo 返回 0（无可更新字段）→ 404


class TestSupplierParams:
    def test_score_missing_fields(self):
        client = _make_app()
        assert client.post("/api/supply/suppliers/scores",
                           json={"supplier_code": "S05"}).status_code == 400
        assert client.post("/api/supply/suppliers/scores",
                           json={"evaluated_at": "2026-08-01 10:00:00"}).status_code == 400

    def test_create_supplier_repo_error(self):
        client = _make_app(repo_overrides={
            "create_supplier": lambda data: (_ for _ in ()).throw(RuntimeError("db down")),
        })
        resp = client.post("/api/supply/suppliers",
                           json={"supplier_code": "S99", "name": "测试供应商"})
        assert resp.status_code == 500

    def test_score_repo_error(self):
        client = _make_app(repo_overrides={
            "save_supplier_score": lambda data: (_ for _ in ()).throw(RuntimeError("db down")),
        })
        resp = client.post("/api/supply/suppliers/scores",
                           json={"supplier_code": "S05",
                                 "evaluated_at": "2026-08-01 10:00:00"})
        assert resp.status_code == 500

    def test_list_filters_passthrough(self):
        client = _make_app()
        seen = {}

        def spy(**kw):
            seen.update(kw)
            return ([dict(SUPPLIER)], 1)
        supply_routes.scm_repo.list_suppliers = spy
        client.get("/api/supply/suppliers", params={"keyword": "滑轨", "page": 3})
        assert seen["keyword"] == "滑轨"
        assert seen["page"] == 3


class TestDeliveryRiskParams:
    def test_latest_only_false(self):
        client = _make_app()
        seen = {}

        def spy(**kw):
            seen.update(kw)
            return [dict(r_) for r_ in RISKS]
        supply_routes.scm_repo.list_delivery_risks = spy
        client.get("/api/supply/delivery-risks", params={"latest_only": False})
        assert seen["latest_only"] is False

    def test_level_and_limit_passthrough(self):
        client = _make_app()
        seen = {}

        def spy(**kw):
            seen.update(kw)
            return [dict(r_) for r_ in RISKS]
        supply_routes.scm_repo.list_delivery_risks = spy
        client.get("/api/supply/delivery-risks",
                   params={"risk_level": "high", "limit": 50})
        assert seen["risk_level"] == "high"
        assert seen["limit"] == 50

    def test_limit_bounds(self):
        client = _make_app()
        assert client.get("/api/supply/delivery-risks",
                          params={"limit": 501}).status_code == 422


class TestApsReadonlyParams:
    def test_orders_date_passthrough(self):
        client = _make_app()
        seen = {}

        def spy(*a, **k):
            # 路由按位置传参 fetch_sales_orders(customer, start, end)
            seen["start"] = a[1]
            seen["end"] = a[2]
            return [dict(o) for o in SALES_ORDERS]
        supply_routes.fetch_sales_orders = spy
        client.get("/api/supply/orders",
                   params={"start": "2026-01-01", "end": "2026-06-30"})
        assert seen["start"] == "2026-01-01"
        assert seen["end"] == "2026-06-30"

    def test_order_changes_default_range(self):
        client = _make_app()
        data = client.get("/api/supply/order-changes").json()
        assert data["start"] and data["end"]

    def test_motor_noise_no_customer_arg(self):
        """motor-noise-test 不接收 customer，确认可正常调用"""
        client = _make_app()
        data = client.get("/api/supply/motor-noise-test").json()
        assert data["total"] == 1


class TestDefectParetoParams:
    def test_days_bounds(self):
        client = _make_app()
        assert client.get("/api/supply/defect-pareto",
                          params={"days": 0}).status_code == 422
        assert client.get("/api/supply/defect-pareto",
                          params={"days": 31}).status_code == 422

    def test_station_ng_with_line_config(self):
        """LINE_CONFIG 非空 + 桩 SeatTopology/SeatDeviceQuery → 站 NG 正常返回"""
        import types
        import sys as _sys

        class FakeTopo:
            def __init__(self, topology_path=None):
                self.raw_data = {"nodes": {"stations": {}}}

        class FakeQuery:
            def __init__(self, bucket=None, topo=None):
                pass

            def query_device_latest(self, station, lookback="24h"):
                return [{"_field": "ng_tighten_count", "_value": 7}]

        fake_mod = types.ModuleType("seat_topology")
        fake_mod.SeatTopology = FakeTopo
        orig_mod = _sys.modules.get("seat_topology")
        _sys.modules["seat_topology"] = fake_mod
        orig_query = supply_routes.SeatDeviceQuery
        supply_routes.SeatDeviceQuery = FakeQuery
        try:
            client = _make_app(line_config={
                "seat_rail": {"bucket": "seat_rail_line_data",
                               "topology_path": "/fake.json"},
            })
            data = client.get("/api/supply/defect-pareto",
                              params={"line": "seat_rail", "days": 7}).json()
            assert data["alarm_total"] == 7
            assert data["station_ng_pareto"] != []
            assert data["station_ng_pareto"][0]["ng_count"] == 7
        finally:
            supply_routes.SeatDeviceQuery = orig_query
            if orig_mod is not None:
                _sys.modules["seat_topology"] = orig_mod
            else:
                _sys.modules.pop("seat_topology", None)

    def test_unknown_line(self):
        client = _make_app(line_config={})
        data = client.get("/api/supply/defect-pareto",
                          params={"line": "bogus"}).json()
        assert data["line"] == "bogus"
        assert data["station_ng_pareto"] == []

    def test_alarm_agg_error_fallback(self):
        client = _make_app(repo_overrides={
            "_rows": lambda sql, params=None: (_ for _ in ()).throw(RuntimeError("db down")),
        })
        data = client.get("/api/supply/defect-pareto").json()
        assert data["alarm_pareto"] == []
        assert data["alarm_total"] == 0


class TestEventsAndOverviewParams:
    def test_events_event_key_passthrough(self):
        client = _make_app()
        seen = {}

        def spy(**kw):
            seen.update(kw)
            return [{"id": 1}]
        supply_routes.scm_repo.list_scm_events = spy
        client.get("/api/supply/events",
                   params={"domain": "purchase", "event_key": "PO-1", "limit": 10})
        assert seen["domain"] == "purchase"
        assert seen["event_key"] == "PO-1"
        assert seen["limit"] == 10

    def test_events_limit_bounds(self):
        client = _make_app()
        assert client.get("/api/supply/events",
                          params={"limit": 501}).status_code == 422

    def test_overview_partial_failure(self):
        """overview 各聚合独立容错：一处失败不影响其他字段"""
        client = _make_app(repo_overrides={
            "list_delivery_risks": lambda **k: (_ for _ in ()).throw(RuntimeError("db down")),
        })
        data = client.get("/api/supply/overview").json()
        assert data["delivery_risk_summary"] == {}
        assert data["purchase_order_by_status"] == {"in_transit": 1}
        assert data["n_suppliers"] == 1
        assert data["inventory_count"] == 1

    def test_overview_forecast_agg(self):
        client = _make_app()
        data = client.get("/api/supply/overview").json()
        assert data["forecast"]["grand_total"] == 87
        assert data["forecast"]["n_categories"] == 1
        assert data["forecast"]["latest_calculated_at"] == "2026-08-01 02:30:00"
