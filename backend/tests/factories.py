"""数据工厂：所有夹具都走真实接口创建，保证业务规则同时被覆盖。

每个工厂函数接收 :class:`tests.support.api.Api` 作为"当前操作人"，
``**overrides`` 可直接覆盖/追加请求体字段，返回接口回吐的 ``data`` 字典。

编码类字段（code / 工单号）自动追加进程内自增后缀，避免跨用例唯一性冲突。
"""

from __future__ import annotations

import itertools
import uuid
from typing import Any

from tests.conftest import tdb
from tests.support.api import Api

_seq = itertools.count(1)


def uniq(prefix: str) -> str:
    """生成全局唯一短编码（自增 + 随机后缀，兼容并行用例）。"""
    return f"{prefix}{next(_seq)}{uuid.uuid4().hex[:4].upper()}"


def seed_id(table: str, code: str | None = None, *,
            columns: tuple[str, ...] = ("code", "emp_no", "no", "name")) -> int:
    """取播种数据的主键。"""
    available = tdb.table_columns(table)
    column = next((name for name in columns if name in available), None)
    if code is not None and column is not None:
        found = tdb.scalar(
            f"SELECT id FROM {table} WHERE {column} = ? ORDER BY id LIMIT 1", (code,)
        )
        if found is not None:
            return int(found)
    first = tdb.first_id(table)
    assert first is not None, f"{table} 表没有数据"
    return int(first)


# --------------------------------------------------------------------------- 基础数据
async def make_unit(api: Api, **overrides: Any) -> dict[str, Any]:
    payload = {"code": uniq("U"), "name": "测试单位", "dimension": "COUNT",
               "decimalPlaces": 0, "status": "ACTIVE"}
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/units", json=payload)


async def make_product(api: Api, **overrides: Any) -> dict[str, Any]:
    payload = {
        "code": uniq("PT"),
        "name": "测试产品",
        "spec": "TEST",
        "unitId": seed_id("unit", "PCS"),
        "category": "FINISHED",
        "status": "ACTIVE",
    }
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/products", json=payload)


async def make_customer(api: Api, **overrides: Any) -> dict[str, Any]:
    payload = {"code": uniq("CU"), "name": "测试客户", "status": "ACTIVE"}
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/customers", json=payload)


async def make_supplier(api: Api, **overrides: Any) -> dict[str, Any]:
    payload = {"code": uniq("SU"), "name": "测试供应商", "status": "ACTIVE"}
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/suppliers", json=payload)


async def make_warehouse(api: Api, **overrides: Any) -> dict[str, Any]:
    payload = {"code": uniq("WH"), "name": "测试仓", "type": "RAW", "status": "ACTIVE"}
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/warehouses", json=payload)


async def make_pay_scheme(api: Api, **overrides: Any) -> dict[str, Any]:
    payload = {"code": uniq("PS"), "name": "测试方案", "template": "PIECE",
               "metric": "QTY", "unitPrice": "1.5000", "status": "ACTIVE"}
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/pay-schemes", json=payload)


# --------------------------------------------------------------------------- 生产
async def make_work_order(api: Api, **overrides: Any) -> dict[str, Any]:
    payload = {"productId": seed_id("product", "P001"), "planQty": 20}
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/work-orders", json=payload)


async def start_work_order(api: Api, wo_id: int) -> dict[str, Any]:
    return await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})


async def list_tasks(api: Api, wo_id: int) -> list[dict[str, Any]]:
    return await api.ok("GET", f"/api/v1/work-orders/{wo_id}/tasks")


async def make_running_task(
    api: Api,
    *,
    plan_qty: int = 20,
    assignee_id: int | None = None,
    **overrides: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """建单 → 开工 → 派工 → 任务开工，返回 ``(工单, 任务)``。"""
    order = await make_work_order(api, planQty=plan_qty, **overrides)
    await start_work_order(api, order["id"])
    tasks = await list_tasks(api, order["id"])
    assert tasks, "工单开工后应生成工序任务"
    task = tasks[0]
    employee_id = assignee_id or seed_id("employee", "E001")
    await api.ok("POST", f"/api/v1/tasks/{task['id']}/dispatch",
                 json={"assigneeType": "EMPLOYEE", "assigneeId": employee_id})
    task = await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
    return order, task


async def make_report(api: Api, task_id: int, **overrides: Any) -> dict[str, Any]:
    payload = {
        "taskId": task_id,
        "reporterId": seed_id("employee", "E001"),
        "goodQty": 5,
        "defectQty": 0,
    }
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/work-reports", json=payload)


async def make_approved_report(api: Api, task_id: int, **overrides: Any) -> dict[str, Any]:
    report = await make_report(api, task_id, **overrides)
    await api.ok("POST", f"/api/v1/work-reports/{report['id']}/submit", json={})
    return await api.ok("POST", f"/api/v1/work-reports/{report['id']}/approve", json={})


# --------------------------------------------------------------------------- 库存
async def make_stock_order(
    api: Api,
    *,
    order_type: str = "IN",
    lines: list[dict[str, Any]] | None = None,
    warehouse_id: int | None = None,
    confirm: bool = False,
    **overrides: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "orderType": order_type,
        "warehouseId": warehouse_id or seed_id("warehouse", "WH01"),
        "lines": lines or [{"productId": seed_id("product", "P002"), "qty": 10, "price": 5}],
    }
    payload.update(overrides)
    suffix = "?confirm=true" if confirm else ""
    return await api.ok("POST", f"/api/v1/stock/orders{suffix}", json=payload)


async def product_balance(product_id: int, warehouse_id: int) -> dict[str, Any] | None:
    """直接从库内读余额（用于不变量断言，避免依赖接口口径）。"""
    return tdb.fetch_one(
        "SELECT * FROM stock_balance WHERE product_id = ? AND warehouse_id = ?",
        (product_id, warehouse_id),
    )


# --------------------------------------------------------------------------- 购销
async def make_purchase_order(api: Api, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "supplierId": seed_id("supplier", "S001"),
        "warehouseId": seed_id("warehouse", "WH01"),
        "lines": [{"productId": seed_id("product", "M001"), "qty": 100, "price": 4.5}],
    }
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/purchase/orders", json=payload)


async def make_sales_order(api: Api, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "customerId": seed_id("customer", "C001"),
        "warehouseId": seed_id("warehouse", "WH02"),
        "lines": [{"productId": seed_id("product", "P001"), "qty": 10, "price": 100}],
    }
    payload.update(overrides)
    return await api.ok("POST", "/api/v1/sales/orders", json=payload)


__all__ = [
    "list_tasks",
    "make_approved_report",
    "make_customer",
    "make_pay_scheme",
    "make_product",
    "make_purchase_order",
    "make_report",
    "make_running_task",
    "make_sales_order",
    "make_stock_order",
    "make_supplier",
    "make_unit",
    "make_warehouse",
    "make_work_order",
    "product_balance",
    "seed_id",
    "start_work_order",
    "uniq",
]
