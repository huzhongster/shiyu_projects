# -*- coding: utf-8 -*-
"""
/api/supply/* 供应链管理接口测试
==================================
纯 Mock 数据层（不依赖真实 MySQL / InfluxDB / APS 数仓），验证：

  1. 需求预测：实时计算（fetch_sales_orders + forecast_demand 打桩）、历史结果
  2. 采购单：列表分页、详情 404、新建校验、状态更新 404
  3. 供应商：列表、详情 404、新建校验、评分录入校验
  4. 交付风险：清单 + Counter 汇总
  5. APS 只读接口：库存/在途/外协/BOM/产线资源/订单/变更/异常/电机噪音
  6. 不良品帕累托：告警聚合 + 工位 NG（LINE_CONFIG 打桩跳过工位部分）
  7. 事件日志 + 总览聚合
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
    for name, val in _ORIG_REPO.items():
        setattr(supply_routes.scm_repo, name, val)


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


def _make_app():
    app = FastAPI()
    app.include_router(supply_routes.router)
    supply_routes.fetch_sales_orders = lambda *a, **k: list(SALES_ORDERS)
    supply_routes.fetch_inventory = lambda *a, **k: [{"material_code": "M06", "qty": 500}]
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
    r.update_purchase_order = (
        lambda po_number, data: 1 if po_number == PO["po_number"] else 0
    )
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

    # 不良品帕累托：LINE_CONFIG 置空 → 跳过工位 NG（真实 SeatTopology 不打桩）
    supply_routes.LINE_CONFIG = {}
    return TestClient(app)


class TestForecast:
    def test_live_forecast(self):
        client = _make_app()
        resp = client.get("/api/supply/forecast", params={"customer": "lixiang_l9"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["customer"] == "lixiang_l9"
        assert data["order_window"]["n_orders"] == 1
        assert data["summary"]["grand_total_forecast"] == 87
        assert data["categories"][0]["category"] == "主驾驶座椅"

    def test_forecast_results(self):
        client = _make_app()
        data = client.get("/api/supply/forecast/results").json()
        assert data["total"] == 1
        assert data["latest_calculated_at"] == "2026-08-01 02:30:00"

    def test_forecast_tolerates_db_down(self):
        client = _make_app()
        supply_routes.fetch_sales_orders = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down"))
        resp = client.get("/api/supply/forecast")
        assert resp.status_code == 200
        assert resp.json()["order_window"]["n_orders"] == 0


class TestPurchaseOrders:
    def test_list(self):
        client = _make_app()
        data = client.get("/api/supply/purchase-orders").json()
        assert data["total"] == 1
        assert data["items"][0]["po_number"] == PO["po_number"]

    def test_detail_ok_and_404(self):
        client = _make_app()
        assert client.get(f"/api/supply/purchase-orders/{PO['po_number']}").status_code == 200
        assert client.get("/api/supply/purchase-orders/PO-NOT-FOUND").status_code == 404

    def test_create_validation(self):
        client = _make_app()
        assert client.post("/api/supply/purchase-orders", json={}).status_code == 400
        ok = client.post("/api/supply/purchase-orders", json={"po_number": "PO-20260802-001"})
        assert ok.status_code == 200

    def test_update_ok_and_404(self):
        client = _make_app()
        ok = client.patch(f"/api/supply/purchase-orders/{PO['po_number']}",
                          json={"status": "received", "received_qty": 1000})
        assert ok.status_code == 200
        nf = client.patch("/api/supply/purchase-orders/PO-NOT-FOUND",
                          json={"status": "received"})
        assert nf.status_code == 404


class TestSuppliers:
    def test_list_and_detail(self):
        client = _make_app()
        data = client.get("/api/supply/suppliers").json()
        assert data["total"] == 1 and data["items"][0]["supplier_code"] == "S05"
        assert client.get("/api/supply/suppliers/S05").status_code == 200
        assert client.get("/api/supply/suppliers/S99").status_code == 404

    def test_create_validation(self):
        client = _make_app()
        assert client.post("/api/supply/suppliers", json={}).status_code == 400
        ok = client.post("/api/supply/suppliers",
                         json={"supplier_code": "S09", "name": "新供应商"})
        assert ok.status_code == 200

    def test_score_validation(self):
        client = _make_app()
        assert client.post("/api/supply/suppliers/scores", json={}).status_code == 400
        ok = client.post("/api/supply/suppliers/scores",
                         json={"supplier_code": "S05",
                               "evaluated_at": "2026-08-01 10:00:00",
                               "total_score": 96.5, "level": "A"})
        assert ok.status_code == 200


class TestDeliveryRisks:
    def test_list_with_summary(self):
        client = _make_app()
        data = client.get("/api/supply/delivery-risks").json()
        assert data["total"] == 2
        assert data["summary"] == {"high": 1, "medium": 0, "low": 1}

    def test_filter_level(self):
        client = _make_app()
        data = client.get("/api/supply/delivery-risks",
                          params={"risk_level": "high"}).json()
        assert data["total"] == 2  # repo 桩不真实过滤，仅验证接口可调


class TestApsReadonly:
    def test_all_endpoints(self):
        client = _make_app()
        for path in ("/inventory", "/intransit", "/outsourcing", "/bom",
                     "/line-resources", "/orders", "/order-changes",
                     "/anomalies", "/motor-noise-test"):
            resp = client.get(f"/api/supply{path}")
            assert resp.status_code == 200, path
            assert resp.json()["total"] >= 0

    def test_aps_tolerates_db_down(self):
        client = _make_app()
        supply_routes.fetch_inventory = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down"))
        resp = client.get("/api/supply/inventory")
        assert resp.status_code == 200
        assert resp.json()["items"] == []


class TestDefectPareto:
    def test_alarm_pareto(self):
        client = _make_app()
        data = client.get("/api/supply/defect-pareto",
                          params={"line": "seat_rail", "days": 7}).json()
        assert data["alarm_total"] == 7
        pareto = data["alarm_pareto"]
        assert pareto[0]["alarm_type"] == "red_run_8"
        assert pareto[0]["count"] == 5
        # 接口对 ratio 保留 4 位小数
        assert pareto[0]["ratio"] == round(5 / 7, 4)
        assert data["station_ng_pareto"] == []  # LINE_CONFIG 置空跳过工位 NG


class TestEventsAndOverview:
    def test_events(self):
        client = _make_app()
        data = client.get("/api/supply/events", params={"domain": "purchase"}).json()
        assert data["total"] == 1
        assert data["items"][0]["domain"] == "purchase"

    def test_overview(self):
        client = _make_app()
        data = client.get("/api/supply/overview").json()
        assert data["customer"] == "lixiang_l9"
        assert data["purchase_order_by_status"] == {"in_transit": 1}
        assert data["delivery_risk_summary"] == {"high": 1, "low": 1}
        assert data["n_suppliers"] == 1
        assert data["forecast"]["grand_total"] == 87
        assert data["inventory_count"] == 1
        assert data["intransit_count"] == 1
