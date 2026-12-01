"""购销主链路 E2E：采购订单→入库→退货、销售订单→发货→退货、超发与信用额度。

对应计划 Phase 6 item 22（``test_09_flow_ps.py``）。核心不变量：
- 采购入库审核**才**增加库存，并回写订单 ``received_qty`` / 行状态；
- 采购退货审核生成 ``PUR_RETURN`` 出库并冲减库存；
- 销售发货审核生成 ``SALES_OUT`` 出库并回写订单 ``shipped_qty``；
- 入库/发货数量不得超过订单剩余数量（`40905`），超发 ≤5% 需 ``sales:over-ship``；
- 客户信用额度超限时提交订单需 ``sales:credit-override``（`40014`）。
"""

from __future__ import annotations

from tests.conftest import api_by_role, make_client, run, tdb
from tests.factories import (
    make_customer,
    make_stock_order,
    seed_id,
    uniq,
)

def _wh() -> int:
    return seed_id("warehouse", "WH01")


def _wh2() -> int:
    return seed_id("warehouse", "WH02")


def _seal() -> int:
    return seed_id("product", "P002")


def _steel() -> int:
    return seed_id("product", "M001")


# --------------------------------------------------------------------------
# helpers
def _balance_qty(product_id: int, warehouse_id: int) -> float:
    row = tdb.fetch_one(
        "SELECT COALESCE(SUM(qty), 0) AS qty FROM stock_balance "
        "WHERE product_id = ? AND warehouse_id = ?",
        (product_id, warehouse_id),
    )
    return round(float(row["qty"]), 4)


def _last_stock_order(src_doc_type: str, src_doc_id: int) -> dict | None:
    return tdb.fetch_one(
        "SELECT * FROM stock_order WHERE src_doc_type = ? AND src_doc_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (src_doc_type, src_doc_id),
    )


# --------------------------------------------------------------------------
# 采购：入库
def test_purchase_receipt_increases_stock_and_writes_back():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await api.ok("POST", "/api/v1/purchase/orders", json={
                "supplierId": seed_id("supplier", "S001"),
                "warehouseId": _wh(),
                "lines": [{"productId": _steel(), "qty": 100, "price": 4.5}],
            })
            await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit")
            po = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit")
            before = _balance_qty(_steel(), _wh())

            receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
                "poId": po["id"], "warehouseId": _wh(),
                "lines": [{
                    "productId": _steel(),
                    "poLineId": po["lines"][0]["id"],
                    "qty": 40, "price": 4.5,
                }],
            })
            assert float(receipt["totalQty"]) == 40
            after_create = _balance_qty(_steel(), _wh())
            assert after_create == before, "入库单草稿不应影响库存"

            audited = await api.ok(
                "POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit"
            )
            assert audited["status"] == "AUDITED"
            assert audited["stockOrderId"], "审核后应回写库存单 id"
            assert _balance_qty(_steel(), _wh()) == before + 40

            order = await api.ok("GET", f"/api/v1/purchase/orders/{po['id']}")
            assert float(order["receivedQty"]) == 40
            assert float(order["lines"][0]["receivedQty"]) == 40
            assert order["lines"][0]["status"] == "PARTIAL"
            assert order["status"] in ("PARTIALLY_EXECUTED", "AUDITED")

            stock_order = _last_stock_order("PURCHASE_RECEIPT", receipt["id"])
            assert stock_order is not None and stock_order["biz_type"] == "PUR_IN"
            assert stock_order["status"] == "CONFIRMED"

    run(scenario())


def test_receipt_requires_audited_order():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            draft = await api.ok("POST", "/api/v1/purchase/orders", json={
                "supplierId": seed_id("supplier", "S001"),
                "warehouseId": _wh(),
                "lines": [{"productId": _steel(), "qty": 10, "price": 4.5}],
            })
            await api.fail("POST", "/api/v1/purchase/receipts", code=40013, json={
                "poId": draft["id"], "warehouseId": _wh(),
                "lines": [{"productId": _steel(), "qty": 5, "price": 4.5}],
            })

    run(scenario())


def test_receipt_cannot_exceed_remaining_qty():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await api.ok("POST", "/api/v1/purchase/orders", json={
                "supplierId": seed_id("supplier", "S001"),
                "warehouseId": _wh(),
                "lines": [{"productId": _steel(), "qty": 20, "price": 4.5}],
            })
            await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit")
            po = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit")
            body = await api.fail("POST", "/api/v1/purchase/receipts", code=40905, json={
                "poId": po["id"], "warehouseId": _wh(),
                "lines": [{
                    "productId": _steel(),
                    "poLineId": po["lines"][0]["id"],
                    "qty": 21, "price": 4.5,
                }],
            })
            assert body["data"]["detail"]["poLineId"] == po["lines"][0]["id"]
            assert float(body["data"]["detail"]["remaining"]) == 20

    run(scenario())


def test_receipt_qualified_and_defect_qty_persisted():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await api.ok("POST", "/api/v1/purchase/orders", json={
                "supplierId": seed_id("supplier", "S001"),
                "warehouseId": _wh(),
                "lines": [{"productId": _steel(), "qty": 10, "price": 4.5}],
            })
            await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit")
            po = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit")
            receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
                "poId": po["id"], "warehouseId": _wh(),
                "lines": [{
                    "productId": _steel(),
                    "poLineId": po["lines"][0]["id"],
                    "qty": 10, "price": 4.5,
                    "qualifiedQty": 8, "defectQty": 2,
                }],
            })
            line = receipt["lines"][0]
            assert float(line["qualifiedQty"]) == 8
            assert float(line["defectQty"]) == 2

    run(scenario())


# --------------------------------------------------------------------------
# 采购：退货
def test_purchase_return_audit_reduces_stock():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await api.ok("POST", "/api/v1/purchase/orders", json={
                "supplierId": seed_id("supplier", "S001"),
                "warehouseId": _wh(),
                "lines": [{"productId": _steel(), "qty": 30, "price": 4.5}],
            })
            await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit")
            po = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit")
            receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
                "poId": po["id"], "warehouseId": _wh(),
                "lines": [{
                    "productId": _steel(),
                    "poLineId": po["lines"][0]["id"],
                    "qty": 30, "price": 4.5,
                }],
            })
            await api.ok("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit")
            before = _balance_qty(_steel(), _wh())

            ret = await api.ok("POST", "/api/v1/purchase/returns", json={
                "supplierId": seed_id("supplier", "S001"),
                "warehouseId": _wh(),
                "reason": "来料不良",
                "lines": [{"productId": _steel(), "qty": 5, "price": 4.5}],
            })
            assert _balance_qty(_steel(), _wh()) == before, "退货草稿不应影响库存"
            await api.ok("POST", f"/api/v1/purchase/returns/{ret['id']}/audit")
            assert _balance_qty(_steel(), _wh()) == before - 5

            stock_order = _last_stock_order("PURCHASE_RETURN", ret["id"])
            assert stock_order is not None
            assert stock_order["biz_type"] == "PUR_RETURN"
            assert stock_order["order_type"] == "OUT"

    run(scenario())


def test_purchase_return_without_stock_rejected():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            product = await api.ok("POST", "/api/v1/products", json={
                "code": uniq("RT"), "name": "退货专用料", "unitId":
                seed_id("unit", "PCS"),
                "type": "MATERIAL", "status": "ACTIVE",
            })
            ret = await api.ok("POST", "/api/v1/purchase/returns", json={
                "supplierId": seed_id("supplier", "S001"),
                "warehouseId": _wh(),
                "lines": [{"productId": product["id"], "qty": 3, "price": 1}],
            })
            await api.fail(
                "POST", f"/api/v1/purchase/returns/{ret['id']}/audit",
                code=40904,
            )

    run(scenario())


# --------------------------------------------------------------------------
# 采购订单状态机边界
def test_purchase_order_cannot_cancel_after_receipt():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await api.ok("POST", "/api/v1/purchase/orders", json={
                "supplierId": seed_id("supplier", "S001"),
                "warehouseId": _wh(),
                "lines": [{"productId": _steel(), "qty": 10, "price": 4.5}],
            })
            await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit")
            po = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit")
            receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
                "poId": po["id"], "warehouseId": _wh(),
                "lines": [{
                    "productId": _steel(),
                    "poLineId": po["lines"][0]["id"],
                    "qty": 4, "price": 4.5,
                }],
            })
            await api.ok("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit")
            await api.fail(
                "POST", f"/api/v1/purchase/orders/{po['id']}/cancel",
                code=40014, json={"reason": "不想买了"},
            )

    run(scenario())


def test_purchase_order_delete_only_draft():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            draft = await api.ok("POST", "/api/v1/purchase/orders", json={
                "supplierId": seed_id("supplier", "S001"),
                "warehouseId": _wh(),
                "lines": [{"productId": _steel(), "qty": 1, "price": 4.5}],
            })
            await api.ok("DELETE", f"/api/v1/purchase/orders/{draft['id']}")

            audited = await api.ok("POST", "/api/v1/purchase/orders", json={
                "supplierId": seed_id("supplier", "S001"),
                "warehouseId": _wh(),
                "lines": [{"productId": _steel(), "qty": 1, "price": 4.5}],
            })
            await api.ok("POST", f"/api/v1/purchase/orders/{audited['id']}/submit")
            await api.ok("POST", f"/api/v1/purchase/orders/{audited['id']}/audit")
            await api.fail(
                "DELETE", f"/api/v1/purchase/orders/{audited['id']}", code=40013
            )

    run(scenario())


# --------------------------------------------------------------------------
# 销售：发货
def test_shipment_requires_audited_order():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            so = await api.ok("POST", "/api/v1/sales/orders", json={
                "customerId": seed_id("customer", "C001"),
                "warehouseId": _wh2(),
                "lines": [{"productId": _seal(), "qty": 5, "price": 50}],
            })
            await api.fail("POST", "/api/v1/sales/shipments", code=40013, json={
                "soId": so["id"], "warehouseId": _wh2(),
                "lines": [{"productId": _seal(), "qty": 1, "price": 50}],
            })

    run(scenario())


def test_shipment_audit_reduces_stock_and_writes_back():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await make_stock_order(
                api, order_type="IN", warehouse_id=_wh2(),
                lines=[{"productId": _seal(), "qty": 100, "price": 30}],
                confirm=True,
            )
            so = await api.ok("POST", "/api/v1/sales/orders", json={
                "customerId": seed_id("customer", "C001"),
                "warehouseId": _wh2(),
                "lines": [{"productId": _seal(), "qty": 10, "price": 50}],
            })
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit")
            so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit")
            before = _balance_qty(_seal(), _wh2())

            shipment = await api.ok("POST", "/api/v1/sales/shipments", json={
                "soId": so["id"], "warehouseId": _wh2(),
                "lines": [{
                    "productId": _seal(),
                    "soLineId": so["lines"][0]["id"],
                    "qty": 6, "price": 50,
                }],
            })
            assert _balance_qty(_seal(), _wh2()) == before, "发货单草稿不应影响库存"
            audited = await api.ok(
                "POST", f"/api/v1/sales/shipments/{shipment['id']}/audit"
            )
            assert audited["stockOrderId"]
            assert _balance_qty(_seal(), _wh2()) == before - 6

            order = await api.ok("GET", f"/api/v1/sales/orders/{so['id']}")
            assert float(order["shippedQty"]) == 6
            assert order["lines"][0]["status"] == "PARTIAL"

            stock_order = _last_stock_order("SHIPMENT", shipment["id"])
            assert stock_order is not None
            assert stock_order["biz_type"] == "SALES_OUT"
            assert stock_order["order_type"] == "OUT"

    run(scenario())


def test_over_ship_within_tolerance_allowed_for_admin():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await make_stock_order(
                api, order_type="IN", warehouse_id=_wh2(),
                lines=[{"productId": _seal(), "qty": 50, "price": 30}],
                confirm=True,
            )
            so = await api.ok("POST", "/api/v1/sales/orders", json={
                "customerId": seed_id("customer", "C001"),
                "warehouseId": _wh2(),
                "lines": [{"productId": _seal(), "qty": 10, "price": 50}],
            })
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit")
            so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit")
            # 10.5 = 超发 5%，管理员拥有 sales:over-ship（*）
            shipment = await api.ok("POST", "/api/v1/sales/shipments", json={
                "soId": so["id"], "warehouseId": _wh2(),
                "lines": [{
                    "productId": _seal(),
                    "soLineId": so["lines"][0]["id"],
                    "qty": 10.5, "price": 50,
                }],
            })
            assert float(shipment["totalQty"]) == 10.5

    run(scenario())


def test_over_ship_beyond_tolerance_rejected():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await make_stock_order(
                api, order_type="IN", warehouse_id=_wh2(),
                lines=[{"productId": _seal(), "qty": 50, "price": 30}],
                confirm=True,
            )
            so = await api.ok("POST", "/api/v1/sales/orders", json={
                "customerId": seed_id("customer", "C001"),
                "warehouseId": _wh2(),
                "lines": [{"productId": _seal(), "qty": 10, "price": 50}],
            })
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit")
            so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit")
            body = await api.fail("POST", "/api/v1/sales/shipments", code=40905, json={
                "soId": so["id"], "warehouseId": _wh2(),
                "lines": [{
                    "productId": _seal(),
                    "soLineId": so["lines"][0]["id"],
                    "qty": 12, "price": 50,
                }],
            })
            assert float(body["data"]["detail"]["remaining"]) == 10
            assert float(body["data"]["detail"]["overShipLimit"]) == 10.5

    run(scenario())


def test_over_ship_requires_permission():
    async def scenario():
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            keeper = await api_by_role(client, "R4")
            await make_stock_order(
                admin, order_type="IN", warehouse_id=_wh2(),
                lines=[{"productId": _seal(), "qty": 50, "price": 30}],
                confirm=True,
            )
            so = await admin.ok("POST", "/api/v1/sales/orders", json={
                "customerId": seed_id("customer", "C001"),
                "warehouseId": _wh2(),
                "lines": [{"productId": _seal(), "qty": 10, "price": 50}],
            })
            await admin.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit")
            so = await admin.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit")
            # R4 有 sales:ship，但没有 sales:over-ship → 5% 超发也拒绝
            await keeper.fail("POST", "/api/v1/sales/shipments", code=40905, json={
                "soId": so["id"], "warehouseId": _wh2(),
                "lines": [{
                    "productId": _seal(),
                    "soLineId": so["lines"][0]["id"],
                    "qty": 10.5, "price": 50,
                }],
            })

    run(scenario())


# --------------------------------------------------------------------------
# 销售：退货 + 信用额度
def test_sales_return_audit_increases_stock():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await make_stock_order(
                api, order_type="IN", warehouse_id=_wh2(),
                lines=[{"productId": _seal(), "qty": 50, "price": 30}],
                confirm=True,
            )
            so = await api.ok("POST", "/api/v1/sales/orders", json={
                "customerId": seed_id("customer", "C001"),
                "warehouseId": _wh2(),
                "lines": [{"productId": _seal(), "qty": 10, "price": 50}],
            })
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit")
            so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit")
            shipment = await api.ok("POST", "/api/v1/sales/shipments", json={
                "soId": so["id"], "warehouseId": _wh2(),
                "lines": [{
                    "productId": _seal(),
                    "soLineId": so["lines"][0]["id"],
                    "qty": 10, "price": 50,
                }],
            })
            await api.ok("POST", f"/api/v1/sales/shipments/{shipment['id']}/audit")
            before = _balance_qty(_seal(), _wh2())

            ret = await api.ok("POST", "/api/v1/sales/returns", json={
                "customerId": seed_id("customer", "C001"),
                "warehouseId": _wh2(),
                "reason": "客户退货",
                "lines": [{"productId": _seal(), "qty": 4, "price": 50}],
            })
            assert _balance_qty(_seal(), _wh2()) == before, "退货草稿不应影响库存"
            await api.ok("POST", f"/api/v1/sales/returns/{ret['id']}/audit")
            assert _balance_qty(_seal(), _wh2()) == before + 4

            stock_order = _last_stock_order("SALES_RETURN", ret["id"])
            assert stock_order is not None
            assert stock_order["order_type"] == "IN"
            assert stock_order["biz_type"] == "SALES_RETURN"

    run(scenario())


def test_credit_limit_blocks_submit_unless_force():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await make_customer(api, creditLimit=50)
            so = await api.ok("POST", "/api/v1/sales/orders", json={
                "customerId": customer["id"],
                "warehouseId": _wh2(),
                "lines": [{"productId": _seal(), "qty": 10, "price": 100}],
            })
            body = await api.fail(
                "POST", f"/api/v1/sales/orders/{so['id']}/submit", code=40014
            )
            assert float(body["data"]["detail"]["creditLimit"]) == 50
            assert float(body["data"]["detail"]["projected"]) == 1000

            # 管理员带 * 权限 + force=true → 允许提交
            forced = await api.ok(
                "POST", f"/api/v1/sales/orders/{so['id']}/submit",
                json={"force": True},
            )
            assert forced["status"] == "PENDING_AUDIT"

    run(scenario())


def test_shipment_delete_only_draft():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await make_stock_order(
                api, order_type="IN", warehouse_id=_wh2(),
                lines=[{"productId": _seal(), "qty": 20, "price": 30}],
                confirm=True,
            )
            so = await api.ok("POST", "/api/v1/sales/orders", json={
                "customerId": seed_id("customer", "C001"),
                "warehouseId": _wh2(),
                "lines": [{"productId": _seal(), "qty": 5, "price": 50}],
            })
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit")
            so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit")
            shipment = await api.ok("POST", "/api/v1/sales/shipments", json={
                "soId": so["id"], "warehouseId": _wh2(),
                "lines": [{
                    "productId": _seal(),
                    "soLineId": so["lines"][0]["id"],
                    "qty": 2, "price": 50,
                }],
            })
            await api.ok("DELETE", f"/api/v1/sales/shipments/{shipment['id']}")

            second = await api.ok("POST", "/api/v1/sales/shipments", json={
                "soId": so["id"], "warehouseId": _wh2(),
                "lines": [{
                    "productId": _seal(),
                    "soLineId": so["lines"][0]["id"],
                    "qty": 2, "price": 50,
                }],
            })
            await api.ok("POST", f"/api/v1/sales/shipments/{second['id']}/audit")
            await api.fail(
                "DELETE", f"/api/v1/sales/shipments/{second['id']}", code=40013
            )

    run(scenario())
