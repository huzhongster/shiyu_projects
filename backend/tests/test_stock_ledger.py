"""库存台账：入库单确认后的数量与移动加权单价。"""

from __future__ import annotations

from tests.conftest import auth_headers, db_id, make_client, run


async def _inbound(client, headers, warehouse_id: int, product_id: int,
                   qty: float, price: float) -> dict:
    resp = await client.post(
        "/api/v1/stock/orders?confirm=true", headers=headers,
        json={"orderType": "IN", "warehouseId": warehouse_id,
              "lines": [{"productId": product_id, "qty": qty, "price": price}]},
    )
    body = resp.json()
    assert body["code"] == 0, body
    return body["data"]


def test_moving_average_cost() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            warehouse_id = db_id("warehouse", "WH01")
            product_id = db_id("product", "M001")

            before = (await client.get(
                f"/api/v1/stock/balances/product/{product_id}", headers=headers,
            )).json()["data"]
            qty_before = float(before["totalQty"] or 0)
            cost_before = 0.0
            for row in before["list"]:
                if int(row["warehouseId"]) == warehouse_id:
                    cost_before = float(row.get("avgCost") or 0)
                    qty_before = float(row.get("qty") or 0)

            first = await _inbound(client, headers, warehouse_id, product_id, 10, 5)
            assert first["status"] == "CONFIRMED"

            after = (await client.get(
                f"/api/v1/stock/balances/product/{product_id}", headers=headers,
            )).json()["data"]
            row = next(item for item in after["list"]
                       if int(item["warehouseId"]) == warehouse_id)
            assert float(row["qty"]) == qty_before + 10

            # 移动加权：旧金额 + 新金额 / 总数量
            expected = (qty_before * cost_before + 10 * 5) / (qty_before + 10)
            assert abs(float(row["avgCost"]) - expected) < 0.01, (row, expected)

            txns = (await client.get(
                f"/api/v1/stock/transactions?productId={product_id}", headers=headers,
            )).json()["data"]
            assert txns["total"] >= 1

    run(_case())


def test_stock_order_rejects_zero_qty() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            resp = await client.post(
                "/api/v1/stock/orders", headers=headers,
                json={"orderType": "IN", "warehouseId": db_id("warehouse", "WH01"),
                      "lines": [{"productId": db_id("product", "P002"), "qty": 0}]},
            )
            body = resp.json()
            assert resp.status_code == 400
            assert body["code"] != 0

    run(_case())


def test_stock_order_confirm_is_idempotent_guard() -> None:
    """已确认的单据再次确认应被状态机拦下。"""

    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            order = await _inbound(client, headers, db_id("warehouse", "WH01"),
                                   db_id("product", "P002"), 5, 3)
            resp = await client.post(f"/api/v1/stock/orders/{order['id']}/confirm",
                                     headers=headers, json={})
            body = resp.json()
            assert body["code"] != 0
            assert resp.status_code in (400, 409)

    run(_case())
