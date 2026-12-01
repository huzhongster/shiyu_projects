"""购销单据的多单位接线（F-PLT-002 / BR-PLT-020 / BR-PLT-021）。

覆盖六个写入口：采购订单、采购入库、采购退货、销售订单、发货单、销售退货。
口径统一为：

* ``qty`` 恒为主单位数量，参与合计、剩余量校验与库存记账；
* ``inputQty / inputUnitId / inputUnitName / unitRateSnapshot`` 保存录入端快照，
  事后改换率不影响历史单据（BR-PLT-021）；
* 采购入库的合格/不良数量同样先折算到主单位，保证
  ``qty == qualifiedQty + defectQty`` 在主单位口径下成立。
"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import api_of, make_client, run

pytestmark = pytest.mark.contract

EPS = 1e-6
RATE = 500


async def _length_pair(api) -> tuple[dict, dict]:
    """主单位「米」+ 辅助单位「卷」，1 卷 = 500 米。"""
    base = await f.make_unit(api, name="米", dimension="LENGTH", decimalPlaces=2, isBase=1)
    aux = await f.make_unit(
        api,
        name="卷",
        dimension="LENGTH",
        decimalPlaces=0,
        rate=RATE,
        baseUnitId=base["id"],
    )
    return base, aux


async def _multi_product(api, base_id: int, aux_id: int, name: str) -> dict:
    product = await f.make_product(api, name=name, unitId=base_id, unitMode="MULTI")
    await api.ok(
        "PUT",
        f"/api/v1/products/{product['id']}/units",
        json={"rows": [{"unitId": aux_id, "rate": RATE}]},
    )
    return product


def _assert_converted(line: dict, *, input_qty: float, base_id: int, aux_id: int) -> None:
    assert abs(float(line["inputQty"]) - input_qty) < EPS, line
    assert int(line["inputUnitId"]) == aux_id, line
    assert int(line["unitId"]) == base_id, line
    assert abs(float(line["unitRateSnapshot"]) - RATE) < EPS, line
    assert abs(float(line["qty"]) - input_qty * RATE) < EPS, line


def test_purchase_order_line_converts_aux_unit(seeded):
    """采购订单：2 卷 ⇒ 主单位 1000 米，合计也按主单位。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            base, aux = await _length_pair(api)
            product = await _multi_product(api, base["id"], aux["id"], "钢丝")

            order = await f.make_purchase_order(
                api,
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 2,
                        "unitId": aux["id"],
                        "price": 10,
                    }
                ],
            )
            _assert_converted(
                order["lines"][0], input_qty=2, base_id=base["id"], aux_id=aux["id"]
            )
            assert abs(float(order["totalQty"]) - 1000) < EPS, order
            # 金额按主单位数量 × 单价
            assert abs(float(order["totalAmount"]) - 10000) < EPS, order

    run(scenario())


def test_purchase_receipt_converts_qualified_and_defect(seeded):
    """采购入库：2 卷到货分 1.5 卷合格 + 0.5 卷不良，主单位口径闭合。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            base, aux = await _length_pair(api)
            product = await _multi_product(api, base["id"], aux["id"], "铜线")

            order = await f.make_purchase_order(
                api,
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 2,
                        "unitId": aux["id"],
                        "price": 10,
                    }
                ],
            )
            po_line = order["lines"][0]
            await api.ok("POST", f"/api/v1/purchase/orders/{order['id']}/audit")

            receipt = await api.ok(
                "POST",
                "/api/v1/purchase/receipts",
                json={
                    "poId": order["id"],
                    "warehouseId": f.seed_id("warehouse", "WH01"),
                    "lines": [
                        {
                            "productId": product["id"],
                            "poLineId": po_line["id"],
                            "qty": 2,
                            "qualifiedQty": 1.5,
                            "defectQty": 0.5,
                            "disposal": "RETURN",
                            "price": 10,
                            "unitId": aux["id"],
                        }
                    ],
                },
            )
            line = receipt["lines"][0]
            _assert_converted(
                line, input_qty=2, base_id=base["id"], aux_id=aux["id"]
            )
            assert abs(float(line["qualifiedQty"]) - 750) < EPS, line
            assert abs(float(line["defectQty"]) - 250) < EPS, line
            assert abs(
                float(line["qualifiedQty"]) + float(line["defectQty"]) - float(line["qty"])
            ) < EPS, line
            assert abs(float(receipt["totalQty"]) - 1000) < EPS, receipt

            # 审核后仅合格品入库，库存同样记主单位
            await api.ok("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit")
            balance = await f.product_balance(
                product["id"], f.seed_id("warehouse", "WH01")
            )
            assert balance is not None, "审核后应生成库存余额"
            assert abs(float(balance["qty"]) - 750) < EPS, balance

            # 不良品自动退货单同样是主单位
            returns = await api.ok("GET", "/api/v1/purchase/returns?pageSize=50")
            auto = [
                row
                for row in returns["list"]
                if row.get("receiptId") == receipt["id"]
            ]
            assert auto, returns
            detail = await api.ok("GET", f"/api/v1/purchase/returns/{auto[0]['id']}")
            ret_line = detail["lines"][0]
            assert abs(float(ret_line["qty"]) - 250) < EPS, ret_line

    run(scenario())


def test_sales_order_and_shipment_convert_aux_unit(seeded):
    """销售订单 + 发货：2 卷 ⇒ 订单 1000 米、发货扣减 1000 米。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            base, aux = await _length_pair(api)
            warehouse_id = f.seed_id("warehouse", "WH02")
            product = await _multi_product(api, base["id"], aux["id"], "电缆")

            # 备货：先入 3000 米
            await f.make_stock_order(
                api,
                order_type="IN",
                warehouse_id=warehouse_id,
                confirm=True,
                lines=[{"productId": product["id"], "qty": 3000, "price": 5}],
            )

            order = await f.make_sales_order(
                api,
                warehouseId=warehouse_id,
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 2,
                        "unitId": aux["id"],
                        "price": 100,
                    }
                ],
            )
            so_line = order["lines"][0]
            _assert_converted(
                so_line, input_qty=2, base_id=base["id"], aux_id=aux["id"]
            )
            assert abs(float(order["totalQty"]) - 1000) < EPS, order
            await api.ok("POST", f"/api/v1/sales/orders/{order['id']}/audit")

            shipment = await api.ok(
                "POST",
                "/api/v1/sales/shipments",
                json={
                    "soId": order["id"],
                    "warehouseId": warehouse_id,
                    "lines": [
                        {
                            "productId": product["id"],
                            "soLineId": so_line["id"],
                            "qty": 2,
                            "unitId": aux["id"],
                            "price": 100,
                        }
                    ],
                },
            )
            ship_line = shipment["lines"][0]
            _assert_converted(
                ship_line, input_qty=2, base_id=base["id"], aux_id=aux["id"]
            )

            await api.ok("POST", f"/api/v1/sales/shipments/{shipment['id']}/audit")
            balance = await f.product_balance(product["id"], warehouse_id)
            assert balance is not None
            assert abs(float(balance["qty"]) - 2000) < EPS, balance

    run(scenario())


def test_sales_return_converts_aux_unit(seeded):
    """销售退货：退回 1 卷 ⇒ 主单位 500 米。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            base, aux = await _length_pair(api)
            warehouse_id = f.seed_id("warehouse", "WH02")
            product = await _multi_product(api, base["id"], aux["id"], "光缆")

            await f.make_stock_order(
                api,
                order_type="IN",
                warehouse_id=warehouse_id,
                confirm=True,
                lines=[{"productId": product["id"], "qty": 2000, "price": 5}],
            )
            order = await f.make_sales_order(
                api,
                warehouseId=warehouse_id,
                lines=[
                    {
                        "productId": product["id"],
                        "qty": 2,
                        "unitId": aux["id"],
                        "price": 100,
                    }
                ],
            )
            await api.ok("POST", f"/api/v1/sales/orders/{order['id']}/audit")
            shipment = await api.ok(
                "POST",
                "/api/v1/sales/shipments",
                json={
                    "soId": order["id"],
                    "warehouseId": warehouse_id,
                    "lines": [
                        {
                            "productId": product["id"],
                            "soLineId": order["lines"][0]["id"],
                            "qty": 2,
                            "unitId": aux["id"],
                            "price": 100,
                        }
                    ],
                },
            )
            await api.ok("POST", f"/api/v1/sales/shipments/{shipment['id']}/audit")

            ret = await api.ok(
                "POST",
                "/api/v1/sales/returns",
                json={
                    "customerId": order["customerId"],
                    "warehouseId": warehouse_id,
                    "sourceShipmentId": shipment["id"],
                    "lines": [
                        {
                            "productId": product["id"],
                            "qty": 1,
                            "unitId": aux["id"],
                            "price": 100,
                        }
                    ],
                },
            )
            _assert_converted(
                ret["lines"][0], input_qty=1, base_id=base["id"], aux_id=aux["id"]
            )

    run(scenario())


def test_base_unit_input_keeps_rate_one(seeded):
    """不传 unitId 时按主单位处理，快照 rate = 1（向后兼容）。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            order = await f.make_purchase_order(api)
            line = order["lines"][0]
            assert abs(float(line["unitRateSnapshot"]) - 1) < EPS, line
            assert abs(float(line["inputQty"]) - float(line["qty"])) < EPS, line

    run(scenario())
