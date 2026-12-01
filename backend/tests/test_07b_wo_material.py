"""工单领料 / 退料（WO-10）接口契约。

领退料不建明细表，而是各生成一张**已确认**的库存单：
- 领料 → ``biz_type=WO_ISSUE``，方向 **OUT**（扣减库存）；
- 退料 → ``biz_type=WO_RETURN``，方向 **IN**（增加库存）。

历史缺陷：退料曾把方向写在 payload 的 ``orderType`` 上，被
``create_and_confirm(order_type=...)`` 的默认值覆盖，导致退料在**扣减**库存。
这里的断言直接读库内余额，确保方向不会再被写反。
"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support.api import Api

pytestmark = pytest.mark.contract


async def _prepare(api: Api, *, need_qty: float = 5, plan_qty: int = 10,
                   stock: float = 100) -> dict:
    """建「成品 + BOM 单物料 + 原料入库 + 工单」，返回上下文字典。"""
    finished = await f.make_product(api, category="FINISHED")
    component = await f.make_product(api, category="RAW")
    warehouse_id = f.seed_id("warehouse", "WH01")
    await api.ok("POST", "/api/v1/boms", json={
        "code": f.uniq("BOM"),
        "productId": finished["id"],
        "baseQty": 1,
        "isDefault": 1,
        "status": "ACTIVE",
        "lines": [{"materialId": component["id"], "qty": need_qty, "lossRate": 0,
                   "warehouseId": warehouse_id}],
    })
    await f.make_stock_order(
        api,
        lines=[{"productId": component["id"], "qty": stock, "price": 1}],
        warehouse_id=warehouse_id,
        confirm=True,
    )
    order = await f.make_work_order(api, productId=finished["id"], planQty=plan_qty)
    return {
        "wo": order,
        "component": component,
        "warehouseId": warehouse_id,
        "requireQty": need_qty * plan_qty,
    }


def _summary_item(summary: dict, product_id: int) -> dict:
    for item in summary["items"]:
        if int(item["productId"]) == int(product_id):
            return item
    raise AssertionError(f"摘要里没有物料 {product_id}: {summary['items']}")


async def _balance(product_id: int, warehouse_id: int) -> float:
    row = await f.product_balance(product_id, warehouse_id)
    return float(row["qty"] if row else 0)


def test_materials_summary_derives_from_bom(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _prepare(api, need_qty=3, plan_qty=8, stock=40)

            summary = await api.ok("GET",
                                   f"/api/v1/work-orders/{ctx['wo']['id']}/materials")
            assert summary["woId"] == ctx["wo"]["id"]
            assert summary["woNo"] == ctx["wo"]["woNo"]
            item = _summary_item(summary, ctx["component"]["id"])
            assert float(item["requireQty"]) == 24.0          # 8 × 3
            assert float(item["issuedQty"]) == 0.0
            assert float(item["remainingQty"]) == 24.0
            assert float(item["stockQty"]) == 40.0
            assert summary["summary"]["allIssued"] is False
            assert summary["summary"]["remainingTotal"] == 24.0

    run(scenario())


def test_issue_material_moves_stock_out_and_marks_all_issued(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _prepare(api, need_qty=2, plan_qty=5, stock=30)
            wo_id = ctx["wo"]["id"]
            product_id = ctx["component"]["id"]
            warehouse_id = ctx["warehouseId"]

            # 不传 lines = 一次领齐待领量
            doc = await api.ok(
                "POST", f"/api/v1/work-orders/{wo_id}/issue-material",
                json={"warehouseId": warehouse_id, "remark": "整单领料"},
            )
            assert doc["orderType"] == "OUT"
            assert doc["bizType"] == "WO_ISSUE"
            assert doc["status"] == "CONFIRMED"
            assert await _balance(product_id, warehouse_id) == 20.0    # 30 - 10

            summary = await api.ok("GET",
                                   f"/api/v1/work-orders/{wo_id}/materials")
            item = _summary_item(summary, product_id)
            assert float(item["issuedQty"]) == 10.0
            assert float(item["remainingQty"]) == 0.0
            assert summary["summary"]["allIssued"] is True

            # 已领齐后再领 → 40014 「没有待领物料」
            await api.fail("POST", f"/api/v1/work-orders/{wo_id}/issue-material",
                           json={}, code=40014)

    run(scenario())


def test_issue_material_rejects_over_qty_and_foreign_material(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _prepare(api, need_qty=2, plan_qty=5, stock=50)
            wo_id = ctx["wo"]["id"]
            product_id = ctx["component"]["id"]
            warehouse_id = ctx["warehouseId"]

            body = await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/issue-material",
                json={"lines": [{"productId": product_id, "qty": 999}]},
                code=40018,
            )
            failed = body["data"]["detail"]["failed"]
            assert failed and failed[0]["productId"] == product_id
            assert "超出" in failed[0]["message"]
            # 超领不生成「半张单据」
            assert await _balance(product_id, warehouse_id) == 50.0

            stranger = await f.make_product(api, category="RAW")
            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/issue-material",
                json={"lines": [{"productId": stranger["id"], "qty": 1}]},
                code=40018,
            )
            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/issue-material",
                json={"lines": [{"productId": product_id, "qty": 0}]},
                code=40018,
            )
            # 明细缺物料
            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/issue-material",
                json={"lines": [{"qty": 1}]},
                code=40002,
            )

    run(scenario())


def test_return_material_moves_stock_in(seeded) -> None:
    """退料必须是入库：早期实现方向写反会扣减库存。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _prepare(api, need_qty=2, plan_qty=5, stock=30)
            wo_id = ctx["wo"]["id"]
            product_id = ctx["component"]["id"]
            warehouse_id = ctx["warehouseId"]

            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/issue-material",
                         json={"warehouseId": warehouse_id})
            assert await _balance(product_id, warehouse_id) == 20.0

            # 空明细 → 40002
            await api.fail("POST", f"/api/v1/work-orders/{wo_id}/return-material",
                           json={"lines": []}, code=40002)

            doc = await api.ok(
                "POST", f"/api/v1/work-orders/{wo_id}/return-material",
                json={"lines": [{"productId": product_id, "qty": 4}],
                      "warehouseId": warehouse_id, "remark": "余料退回"},
            )
            assert doc["orderType"] == "IN"
            assert doc["bizType"] == "WO_RETURN"
            assert await _balance(product_id, warehouse_id) == 24.0    # 20 + 4

            summary = await api.ok("GET",
                                   f"/api/v1/work-orders/{wo_id}/materials")
            item = _summary_item(summary, product_id)
            assert float(item["netIssuedQty"]) == 6.0            # 10 - 4
            assert float(item["remainingQty"]) == 4.0
            assert summary["summary"]["allIssued"] is False

            # 退货量不得超过已领量
            await api.fail(
                "POST", f"/api/v1/work-orders/{wo_id}/return-material",
                json={"lines": [{"productId": product_id, "qty": 99}],
                      "warehouseId": warehouse_id},
                code=40018,
            )
            assert await _balance(product_id, warehouse_id) == 24.0

    run(scenario())


def test_material_flow_is_idempotent_per_confirmed_order(seeded) -> None:
    """多次分次领料累加，且单据都挂到 ``stock_order.wo_id`` 上。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _prepare(api, need_qty=2, plan_qty=5, stock=30)
            wo_id = ctx["wo"]["id"]
            product_id = ctx["component"]["id"]
            warehouse_id = ctx["warehouseId"]

            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/issue-material",
                         json={"lines": [{"productId": product_id, "qty": 3}],
                               "warehouseId": warehouse_id})
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/issue-material",
                         json={"lines": [{"productId": product_id, "qty": 2}],
                               "warehouseId": warehouse_id})

            summary = await api.ok("GET",
                                   f"/api/v1/work-orders/{wo_id}/materials")
            item = _summary_item(summary, product_id)
            assert float(item["issuedQty"]) == 5.0
            assert float(item["remainingQty"]) == 5.0
            assert await _balance(product_id, warehouse_id) == 25.0

            docs = await api.ok("GET", "/api/v1/stock/orders",
                                params={"woId": wo_id, "pageSize": 50})
            rows = docs["list"]
            assert len(rows) == 2
            assert {row["bizType"] for row in rows} == {"WO_ISSUE"}

            detail = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert detail["materialSummary"]["summary"]["issuedTotal"] == 5.0
            assert len(detail["materials"]) == 1

    run(scenario())
