"""库存主链路 E2E：入库 / 移动平均 / 出库校验 / 作废冲回 / 调拨 / 盘点 / 齐套 / 预警。

对应计划 item 21（``test_08_flow_stock.py``）。核心不变量：
- **结存只能通过出入库单确认变更**（不存在直接写 balance 的接口）；
- 结存 ``qty`` 恒等于该物料流水 ``Σ direction × qty``；
- 出库不改移动加权平均成本，入库按加权公式重算。
"""

from __future__ import annotations

from tests.conftest import api_of, make_client, run, tdb
from tests.factories import (
    make_product,
    make_stock_order,
    make_warehouse,
    make_work_order,
    product_balance,
    seed_id,
    uniq,
)

WH_CODE = "WH01"


def _balance_qty(product_id: int, warehouse_id: int) -> float:
    row = tdb.fetch_one(
        "SELECT COALESCE(SUM(qty), 0) AS qty FROM stock_balance "
        "WHERE product_id = ? AND warehouse_id = ?",
        (product_id, warehouse_id),
    )
    return round(float(row["qty"]), 4)


def _balance_row(product_id: int, warehouse_id: int) -> dict | None:
    return tdb.fetch_one(
        "SELECT * FROM stock_balance WHERE product_id = ? AND warehouse_id = ? "
        "ORDER BY id LIMIT 1",
        (product_id, warehouse_id),
    )


def _txn_sum(product_id: int, warehouse_id: int) -> float:
    row = tdb.fetch_one(
        "SELECT COALESCE(SUM(direction * qty), 0) AS total FROM stock_txn "
        "WHERE product_id = ? AND warehouse_id = ?",
        (product_id, warehouse_id),
    )
    return round(float(row["total"]), 4)


# --------------------------------------------------------------------------- 出入库
def test_balance_changes_only_after_confirm() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse_id = seed_id("warehouse", WH_CODE)

            draft = await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 12, "price": 5}],
            )
            assert draft["status"] == "DRAFT"
            assert float(draft["totalQty"]) == 12.0
            # 草稿不动库存
            assert _balance_qty(product["id"], warehouse_id) == 0.0

            confirmed = await api.ok("POST", f"/api/v1/stock/orders/{draft['id']}/confirm",
                                     json={})
            assert confirmed["status"] == "CONFIRMED"
            assert _balance_qty(product["id"], warehouse_id) == 12.0
            # 结存 == 流水净额
            assert _txn_sum(product["id"], warehouse_id) == 12.0
            txn = tdb.fetch_one(
                "SELECT * FROM stock_txn WHERE product_id = ? ORDER BY id DESC LIMIT 1",
                (product["id"],),
            )
            assert txn["direction"] == 1
            assert float(txn["balance_after"]) == 12.0
            assert txn["txn_no"].startswith("TXN")

    run(_case())


def test_moving_average_cost() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse_id = seed_id("warehouse", WH_CODE)

            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 10, "price": 5}],
                confirm=True,
            )
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 10, "price": 7}],
                confirm=True,
            )
            row = _balance_row(product["id"], warehouse_id)
            assert float(row["qty"]) == 20.0
            assert round(float(row["avg_cost"]), 4) == 6.0  # (10*5 + 10*7) / 20

            await make_stock_order(
                api, order_type="OUT",
                lines=[{"productId": product["id"], "qty": 5, "price": 6}],
                confirm=True,
            )
            row = _balance_row(product["id"], warehouse_id)
            assert float(row["qty"]) == 15.0
            assert round(float(row["avg_cost"]), 6) == 6.0, "出库不应改变移动平均成本"
            assert _balance_qty(product["id"], warehouse_id) == _txn_sum(product["id"], warehouse_id)

    run(_case())


def test_out_of_stock_is_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse_id = seed_id("warehouse", WH_CODE)

            draft = await make_stock_order(
                api, order_type="OUT",
                lines=[{"productId": product["id"], "qty": 3, "price": 1}],
            )
            body = await api.fail("POST", f"/api/v1/stock/orders/{draft['id']}/confirm",
                                  json={}, code=40904)
            detail = body["data"]["detail"]
            assert detail["productId"] == product["id"]
            assert detail["available"] == 0.0
            assert detail["requested"] == 3.0
            # 失败不得留下任何结存/流水
            assert _balance_qty(product["id"], warehouse_id) == 0.0
            assert _txn_sum(product["id"], warehouse_id) == 0.0

    run(_case())


def test_duplicate_confirm_reports_doc_confirmed() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            order = await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 2, "price": 1}],
                confirm=True,
            )
            body = await api.fail("POST", f"/api/v1/stock/orders/{order['id']}/confirm",
                                  json={}, code=40909)
            assert body["data"]["detail"]["current"] == "CONFIRMED"
            # 重复确认不能重复入库
            assert _balance_qty(product["id"], order["warehouseId"]) == 2.0

    run(_case())


def test_void_reverts_stock_and_requires_reason() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse_id = seed_id("warehouse", WH_CODE)
            order = await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 8, "price": 3}],
                confirm=True,
            )
            assert _balance_qty(product["id"], warehouse_id) == 8.0

            await api.fail("POST", f"/api/v1/stock/orders/{order['id']}/void",
                           json={}, code=40002)

            voided = await api.ok("POST", f"/api/v1/stock/orders/{order['id']}/void",
                                  json={"reason": "录错了"})
            assert voided["status"] == "VOID"
            assert voided["voidReason"] == "录错了"
            assert _balance_qty(product["id"], warehouse_id) == 0.0
            assert _txn_sum(product["id"], warehouse_id) == 0.0

            # 作废后不能再确认
            await api.fail("POST", f"/api/v1/stock/orders/{order['id']}/confirm",
                           json={}, code=40013)
            # 也不能重复作废
            await api.fail("POST", f"/api/v1/stock/orders/{order['id']}/void",
                           json={"reason": "again"}, code=40013)

    run(_case())


def test_transfer_moves_between_warehouses() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            source = seed_id("warehouse", WH_CODE)
            target = seed_id("warehouse", "WH02")

            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 10, "price": 4}],
                confirm=True,
            )

            # 同仓调拨非法
            await api.fail("POST", "/api/v1/stock/orders", json={
                "orderType": "TRANSFER", "warehouseId": source, "toWarehouseId": source,
                "lines": [{"productId": product["id"], "qty": 1, "price": 4}],
            }, code=40001)

            transfer = await make_stock_order(
                api, order_type="TRANSFER", warehouse_id=source,
                toWarehouseId=target,
                lines=[{"productId": product["id"], "qty": 4, "price": 4}],
                confirm=True,
            )
            assert transfer["status"] == "CONFIRMED"
            assert _balance_qty(product["id"], source) == 6.0
            assert _balance_qty(product["id"], target) == 4.0
            # 转移不改均价
            assert round(float(_balance_row(product["id"], target)["avg_cost"]), 4) == 4.0

            # 调出超量 → 40904
            too_much = await make_stock_order(
                api, order_type="TRANSFER", warehouse_id=source, toWarehouseId=target,
                lines=[{"productId": product["id"], "qty": 99, "price": 4}],
            )
            await api.fail("POST", f"/api/v1/stock/orders/{too_much['id']}/confirm",
                           json={}, code=40904)

    run(_case())


def test_zero_or_negative_line_qty_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            for qty in (0, -5):
                await api.fail("POST", "/api/v1/stock/orders", json={
                    "orderType": "IN", "warehouseId": seed_id("warehouse", WH_CODE),
                    "lines": [{"productId": product["id"], "qty": qty, "price": 1}],
                }, code=40018)

    run(_case())


# --------------------------------------------------------------------------- 盘点
def test_stocktake_adjusts_balance_by_diff() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 10, "price": 2}],
                warehouse_id=warehouse["id"], confirm=True,
            )

            stocktake = await api.ok("POST", "/api/v1/stock/stocktakes", json={
                "warehouseId": warehouse["id"], "countMode": "PART",
                "productIds": [product["id"]],
            })
            assert stocktake["status"] == "DRAFT"

            # 未开始盘点不能直接完成
            await api.fail("POST", f"/api/v1/stock/stocktakes/{stocktake['id']}/finish",
                           json={}, code=40013)

            detail = await api.ok("GET", f"/api/v1/stock/stocktakes/{stocktake['id']}")
            line = next(item for item in detail["lines"] if item["productId"] == product["id"])
            assert float(line["bookQty"]) == 10.0

            await api.fail(f"PUT", f"/api/v1/stock/stocktakes/{stocktake['id']}/counts",
                           json={"lines": [{"lineId": 999999, "countQty": 1}]}, code=40401)

            counted = await api.ok(
                "PUT", f"/api/v1/stock/stocktakes/{stocktake['id']}/counts",
                json={"lines": [{"lineId": line["id"], "countQty": 7}]},
            )
            assert counted["status"] == "COUNTING"
            assert counted["diffCount"] == 1

            # BR-INV-041：差异率 > 5% 必须填写差异原因
            await api.fail(
                "POST", f"/api/v1/stock/stocktakes/{stocktake['id']}/finish",
                json={}, code=40001,
            )
            finished = await api.ok(
                "POST", f"/api/v1/stock/stocktakes/{stocktake['id']}/finish",
                json={"reason": "实盘短少，待查领用记录"},
            )
            assert finished["status"] == "DONE"
            assert _balance_qty(product["id"], warehouse["id"]) == 7.0
            assert _txn_sum(product["id"], warehouse["id"]) == 7.0

    run(_case())


def test_stocktake_zero_diff_keeps_balance() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 5, "price": 1}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            stocktake = await api.ok("POST", "/api/v1/stock/stocktakes", json={
                "warehouseId": warehouse["id"], "productIds": [product["id"]],
            })
            detail = await api.ok("GET", f"/api/v1/stock/stocktakes/{stocktake['id']}")
            line = detail["lines"][0]
            counted = await api.ok(
                "PUT", f"/api/v1/stock/stocktakes/{stocktake['id']}/counts",
                json={"lines": [{"lineId": line["id"], "countQty": 5}]},
            )
            # 零差异（C-INV-1）：diffCount 记 0 且不产生调整流水
            assert counted["diffCount"] == 0
            before = tdb.scalar("SELECT COUNT(*) FROM stock_txn WHERE biz_type = 'STOCKTAKE'")
            finished = await api.ok(
                "POST", f"/api/v1/stock/stocktakes/{stocktake['id']}/finish", json={},
            )
            assert finished["diffCount"] == 0
            after = tdb.scalar("SELECT COUNT(*) FROM stock_txn WHERE biz_type = 'STOCKTAKE'")
            assert before == after
            assert _balance_qty(product["id"], warehouse["id"]) == 5.0

    run(_case())


# --------------------------------------------------------------------------- 齐套
def test_kitting_calc_need_formula_and_snapshot() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            finished = await make_product(api, category="FINISHED")
            comp_a = await make_product(api, category="RAW")
            comp_b = await make_product(api, category="RAW")
            await api.ok("POST", "/api/v1/boms", json={
                "code": uniq("BOM"), "productId": finished["id"], "baseQty": 1,
                "isDefault": 1, "status": "ACTIVE",
                "lines": [
                    {"materialId": comp_a["id"], "qty": 2, "lossRate": 0},
                    {"materialId": comp_b["id"], "qty": 1, "lossRate": 0.5},
                ],
            })

            # 缺参
            await api.fail("POST", "/api/v1/stock/kitting", json={}, code=40002)
            # maxLevel 非法
            await api.fail("POST", "/api/v1/stock/kitting",
                           json={"productId": finished["id"], "qty": 10, "maxLevel": 0},
                           code=40001)

            calc = await api.ok("POST", "/api/v1/stock/kitting",
                                json={"productId": finished["id"], "qty": 10})
            assert calc["computedAt"]
            assert calc["jobId"] is None
            assert calc["summary"]["totalLines"] == 2
            assert calc["summary"]["kitted"] is False

            needs = {line["productId"]: float(line["needQty"]) for line in calc["lines"]}
            assert needs[comp_a["id"]] == 20.0            # 10 × 2 × (1 + 0)
            assert needs[comp_b["id"]] == 15.0            # 10 × 1 × (1 + 0.5)
            assert all(float(line["availableQty"]) == 0.0 for line in calc["lines"])
            assert all(line["kitted"] is False for line in calc["lines"])

            # 入库后快照重算：A 齐套、B 仍缺
            await make_stock_order(
                api, lines=[{"productId": comp_a["id"], "qty": 30, "price": 1}],
                confirm=True,
            )
            recalc = await api.ok("POST", "/api/v1/stock/kitting",
                                  json={"productId": finished["id"], "qty": 10})
            by_product = {line["productId"]: line for line in recalc["lines"]}
            assert float(by_product[comp_a["id"]]["availableQty"]) == 30.0
            assert by_product[comp_a["id"]]["kitted"] is True
            assert float(by_product[comp_b["id"]]["shortageQty"]) == 15.0
            assert recalc["summary"]["shortageLines"] == 1
            # 旧快照不随库存变动刷新
            assert float(next(
                line for line in calc["lines"] if line["productId"] == comp_a["id"]
            )["availableQty"]) == 0.0

    run(_case())


def test_kitting_by_work_order_matches_get_view() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            finished = await make_product(api, category="FINISHED")
            component = await make_product(api, category="RAW")
            await api.ok("POST", "/api/v1/boms", json={
                "code": uniq("BOM"), "productId": finished["id"], "baseQty": 1,
                "isDefault": 1, "status": "ACTIVE",
                "lines": [{"materialId": component["id"], "qty": 3, "lossRate": 0}],
            })
            await make_stock_order(
                api, lines=[{"productId": component["id"], "qty": 10, "price": 1}],
                confirm=True,
            )
            order = await make_work_order(api, productId=finished["id"], planQty=4)

            calc = await api.ok("POST", "/api/v1/stock/kitting",
                                json={"workOrderIds": [order["id"]]})
            line = calc["lines"][0]
            assert line["productId"] == component["id"]
            assert float(line["needQty"]) == 12.0        # 4 × 3
            assert float(line["shortageQty"]) == 2.0

            view = await api.ok("GET", f"/api/v1/stock/kitting/{order['id']}")
            assert view["ready"] is False
            material = next(item for item in view["items"]
                            if item["productId"] == component["id"])
            assert float(material["stockQty"]) == 10.0
            assert float(material["shortageQty"]) == 2.0

            await api.fail("POST", "/api/v1/stock/kitting",
                           json={"workOrderIds": [999999]}, code=40401)

    run(_case())


# --------------------------------------------------------------------------- 批次与预警
def test_batch_and_serial_numbers_persist_on_lines() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            batch_no = uniq("BT")
            order = await make_stock_order(
                api,
                lines=[{
                    "productId": product["id"], "qty": 3, "price": 2,
                    "batchNo": batch_no, "serialNos": ["SN1", "SN2", "SN3"],
                }],
                confirm=True,
            )
            detail = await api.ok("GET", f"/api/v1/stock/orders/{order['id']}")
            line = detail["lines"][0]
            assert line["batchNo"] == batch_no
            assert line["serialNos"] == ["SN1", "SN2", "SN3"]

            # 批次维度独立成结存行（不与无批次行合并）
            row = tdb.fetch_one(
                "SELECT * FROM stock_balance WHERE product_id = ? AND batch_no = ?",
                (product["id"], batch_no),
            )
            assert float(row["qty"]) == 3.0

            batches = await api.ok("GET", f"/api/v1/stock/batches?batchNo={batch_no}")
            assert any(item["batchNo"] == batch_no for item in batches["list"])

    run(_case())


def test_below_safety_stock_creates_alert_handled_once() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api, safetyStock=100)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 10, "price": 1}],
                confirm=True,
            )
            alerts = await api.ok("GET", "/api/v1/stock/alerts?status=OPEN")
            mine = [item for item in alerts["list"] if item["productId"] == product["id"]]
            assert mine, "低于安全库存应生成预警"
            alert = mine[0]
            assert alert["alertType"] == "BELOW_SAFETY"
            assert float(alert["threshold"]) == 100.0
            assert float(alert["currentQty"]) == 10.0

            handled = await api.ok("POST", f"/api/v1/stock/alerts/{alert['id']}/handle",
                                   json={"note": "已下单补货"})
            assert handled["status"] == "CLOSED"
            assert handled["note"] == "已下单补货"

    run(_case())


def test_summary_matches_balances() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 6, "price": 2.5}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            summary = await api.ok("GET",
                                   f"/api/v1/stock/summary?warehouseId={warehouse['id']}")
            bucket = next(item for item in summary["warehouses"]
                          if item["warehouseId"] == warehouse["id"])
            assert float(bucket["qty"]) == 6.0
            assert round(float(bucket["amount"]), 2) == 15.0
            assert summary["totalQty"] >= 6.0

            balances = await api.ok(
                "GET", f"/api/v1/stock/balances?warehouseId={warehouse['id']}&pageSize=200",
            )
            row = next(item for item in balances["list"]
                       if item["productId"] == product["id"])
            assert float(row["qty"]) == 6.0
            assert float(row["availableQty"]) == 6.0
            assert round(float(row["amount"]), 2) == 15.0
            assert _balance_row(product["id"], warehouse["id"]) is not None

    run(_case())


def test_trace_returns_movement_history() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse_id = seed_id("warehouse", WH_CODE)
            batch_no = uniq("TR")
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 9, "price": 1,
                             "batchNo": batch_no}],
                confirm=True,
            )
            await make_stock_order(
                api, order_type="OUT",
                lines=[{"productId": product["id"], "qty": 4, "price": 1,
                        "batchNo": batch_no}],
                confirm=True,
            )
            inbound = await api.ok(
                "GET", f"/api/v1/stock/trace?productId={product['id']}"
                       f"&batchNo={batch_no}&direction=FORWARD",
            )
            assert len(inbound["list"]) == 1
            assert inbound["list"][0]["direction"] == 1

            outbound = await api.ok(
                "GET", f"/api/v1/stock/trace?productId={product['id']}&batchNo={batch_no}",
            )
            assert [item["direction"] for item in outbound["list"]] == [-1]
            assert _balance_qty(product["id"], warehouse_id) == 5.0

    run(_case())
