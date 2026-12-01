"""库存模块（INV-01 ~ INV-10）接口测试。

覆盖本轮库存增强新增/变更的契约与规则：

- 结存 / 流水 / 预警列表返回物料与仓库名称，数值按列精度序列化为字符串；
- 恒等式接口（``/stock/transactions/identity``）满足「流水累加 = 结存」（AC-INV-001）；
- 库存总览 KPI（INV-01 / INV-10）；
- 草稿单据可改可删（BR-INV-010），已确认单据不可改；
- 预警自动开启 / 自动关闭 / 批量处置（BR-INV-003）；
- 盘点单取消（BR-INV-040 简化版）、差异率 > 5% 必填原因（BR-INV-041）；
- 批次台账随出入库与作废同步（BR-INV-012）。
"""

from __future__ import annotations

import re

from tests.conftest import api_of, make_client, run, tdb
from tests.factories import (
    make_product,
    make_stock_order,
    make_warehouse,
    product_balance,
    seed_id,
)

WH_CODE = "WH01"
DECIMAL4 = re.compile(r"^-?\d+\.\d{4}$")
DECIMAL2 = re.compile(r"^-?\d+\.\d{2}$")


def _balance_qty(product_id: int, warehouse_id: int) -> float:
    row = tdb.fetch_one(
        "SELECT COALESCE(SUM(qty), 0) AS qty FROM stock_balance "
        "WHERE product_id = ? AND warehouse_id = ?",
        (product_id, warehouse_id),
    )
    return round(float(row["qty"]), 4)


def _d4(value: str) -> float:
    """断言是 4 位定点字符串并转回 float（便于比较）。"""
    assert DECIMAL4.match(value), value
    return round(float(value), 4)


# --------------------------------------------------------------------------- A1 结存
def test_balance_page_carries_product_fields() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api, safetyStock=100)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 30, "price": 4}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            balances = await api.ok(
                "GET", f"/api/v1/stock/balances?warehouseId={warehouse['id']}&pageSize=200"
            )
            row = next(item for item in balances["list"]
                       if item["productId"] == product["id"])
            # 物料与仓库名称直出（前端 INV-01 表格不再二次查询）
            assert row["productCode"] == product["code"]
            assert row["productName"] == product["name"]
            assert row["warehouseName"] == warehouse["name"]
            assert row["unit"]
            # 数值统一列精度字符串
            assert DECIMAL4.match(row["qty"]), row["qty"]
            assert DECIMAL4.match(row["availableQty"]), row["availableQty"]
            assert DECIMAL4.match(row["safetyStock"]), row["safetyStock"]
            assert DECIMAL2.match(row["amount"]), row["amount"]
            # 30 < 安全库存 100
            assert row["belowSafety"] is True

    run(_case())


def test_balance_page_include_zero_switch() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 5, "price": 1}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            # 先出库清零，形成 qty = 0 的结存行
            await make_stock_order(
                api, order_type="OUT",
                lines=[{"productId": product["id"], "qty": 5, "price": 1}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            assert _balance_qty(product["id"], warehouse["id"]) == 0.0

            zero = await api.ok(
                "GET", f"/api/v1/stock/balances?warehouseId={warehouse['id']}"
                       "&includeZero=1&pageSize=200"
            )
            assert any(item["productId"] == product["id"] for item in zero["list"])

            non_zero = await api.ok(
                "GET", f"/api/v1/stock/balances?warehouseId={warehouse['id']}"
                       "&includeZero=0&pageSize=200"
            )
            assert all(item["productId"] != product["id"] for item in non_zero["list"])

    run(_case())


def test_balances_of_product_keeps_aggregate_numbers() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 4, "price": "2.5"}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            data = await api.ok("GET", f"/api/v1/stock/balances/product/{product['id']}")
            # 列值：字符串；聚合值：JSON 数字（口径见 var/doc-gaps.md）
            assert isinstance(data["totalQty"], (int, float))
            assert isinstance(data["totalAmount"], (int, float))
            assert float(data["totalQty"]) == 4.0
            assert DECIMAL4.match(data["list"][0]["qty"])

    run(_case())


# --------------------------------------------------------------------------- A5 恒等式
def test_txn_identity_matches_balance() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            # 100@10 + 100@12 → 结存 200，移动平均 11.00（AC-INV-001）
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 100, "price": 10}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 100, "price": 12}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            row = await product_balance(product["id"], warehouse["id"])
            assert round(float(row["qty"]), 4) == 200.0
            assert round(float(row["avg_cost"]), 4) == 11.0

            data = await api.ok(
                "GET", f"/api/v1/stock/transactions/identity?productId={product['id']}"
                       f"&warehouseId={warehouse['id']}"
            )
            assert _d4(data["closingQty"]) == _d4(data["balanceQty"])
            assert float(data["diffQty"]) == 0.0
            assert data["ok"] is True
            assert float(data["inQty"]) == 200.0
            assert float(data["outQty"]) == 0.0

            # 缺少 productId 应报参数错误
            await api.fail("GET", "/api/v1/stock/transactions/identity", code=40001)

    run(_case())


def test_overview_returns_kpis() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api, safetyStock=50)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 20, "price": 3}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            data = await api.ok("GET", f"/api/v1/stock/overview?warehouseId={warehouse['id']}")
            for key in ("skuCount", "totalQty", "totalAmount", "zeroSkuCount",
                        "belowSafetyCount", "openAlertCount", "warehouseCount",
                        "todayInQty", "todayOutQty", "byWarehouse"):
                assert key in data, key
            assert data["skuCount"] >= 1
            assert float(data["totalQty"]) >= 20.0
            assert data["belowSafetyCount"] >= 1
            assert data["openAlertCount"] >= 1
            bucket = next(item for item in data["byWarehouse"]
                          if item["warehouseId"] == warehouse["id"])
            assert bucket["warehouseName"] == warehouse["name"]
            assert float(bucket["qty"]) == 20.0

    run(_case())


# --------------------------------------------------------------------------- A2 单据编辑
def test_draft_can_be_updated_and_deleted() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            draft = await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 3, "price": 2}],
                warehouse_id=warehouse["id"],
            )
            assert draft["status"] == "DRAFT"

            updated = await api.ok(
                "PUT", f"/api/v1/stock/orders/{draft['id']}",
                json={"remark": "改数量", "lines": [
                    {"productId": product["id"], "qty": 7, "price": 2.5}
                ]},
            )
            assert float(updated["totalQty"]) == 7.0
            assert float(updated["totalAmount"]) == 17.5
            assert updated["remark"] == "改数量"
            # 草稿不改库存
            assert _balance_qty(product["id"], warehouse["id"]) == 0.0

            deleted = await api.ok("DELETE", f"/api/v1/stock/orders/{draft['id']}")
            assert deleted["deleted"] is True
            await api.fail("GET", f"/api/v1/stock/orders/{draft['id']}", code=40401)

    run(_case())


def test_confirmed_order_rejects_update_and_delete() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            order = await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 5, "price": 1}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            await api.fail(
                "PUT", f"/api/v1/stock/orders/{order['id']}",
                json={"lines": [{"productId": product["id"], "qty": 9, "price": 1}]},
                code=40013,
            )
            await api.fail("DELETE", f"/api/v1/stock/orders/{order['id']}", code=40013)

    run(_case())


def test_transfer_same_warehouse_rejected() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            await api.fail(
                "POST", "/api/v1/stock/orders",
                json={
                    "orderType": "TRANSFER",
                    "warehouseId": warehouse["id"],
                    "toWarehouseId": warehouse["id"],
                    "lines": [{"productId": product["id"], "qty": 1, "price": 1}],
                },
                code=40001,
            )

    run(_case())


# --------------------------------------------------------------------------- A3 预警
def test_alert_opens_and_closes_automatically() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api, safetyStock=100)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 10, "price": 1}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            alerts = await api.ok("GET", "/api/v1/stock/alerts?status=OPEN&pageSize=200")
            mine = [item for item in alerts["list"] if item["productId"] == product["id"]]
            assert mine, "低于安全库存应生成预警"
            alert = mine[0]
            assert alert["level"] == "CRITICAL" or alert["level"] == "WARN"
            assert float(alert["gapQty"]) == 90.0
            assert alert["alertTypeLabel"]

            # 补货后自动闭环
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 200, "price": 1}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            refreshed = await api.ok("GET", "/api/v1/stock/alerts?pageSize=200")
            row = next(item for item in refreshed["list"] if item["id"] == alert["id"])
            assert row["status"] == "CLOSED"
            assert "自动关闭" in (row["note"] or "")

    run(_case())


def test_alert_batch_handle_reports_partial_failure() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api, safetyStock=100)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 1, "price": 1}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            alerts = await api.ok("GET", "/api/v1/stock/alerts?status=OPEN&pageSize=200")
            mine = [item for item in alerts["list"] if item["productId"] == product["id"]]
            assert mine
            target = mine[0]["id"]

            result = await api.ok(
                "POST", "/api/v1/stock/alerts/handle-batch",
                json={"ids": [target, 99999999], "status": "IGNORED", "note": "暂不处理"},
            )
            assert result["success"] == [target]
            assert result["failed"] and result["failed"][0]["id"] == 99999999

            refreshed = await api.ok("GET", "/api/v1/stock/alerts?pageSize=200")
            row = next(item for item in refreshed["list"] if item["id"] == target)
            assert row["status"] == "IGNORED"

            await api.fail("POST", "/api/v1/stock/alerts/handle-batch", json={}, code=40002)

    run(_case())


# --------------------------------------------------------------------------- A4 盘点
def test_invalid_count_mode_rejected() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            warehouse = await make_warehouse(api)
            await api.fail(
                "POST", "/api/v1/stock/stocktakes",
                json={"warehouseId": warehouse["id"], "countMode": "WHATEVER"},
                code=40007,
            )

    run(_case())


def test_stocktake_can_be_cancelled() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 8, "price": 1}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            stocktake = await api.ok("POST", "/api/v1/stock/stocktakes", json={
                "warehouseId": warehouse["id"], "productIds": [product["id"]],
            })
            detail = await api.ok("GET", f"/api/v1/stock/stocktakes/{stocktake['id']}")
            assert detail["statusLabel"]
            assert detail["countModeLabel"]
            assert detail["diffRate"] == "0.0000"

            cancelled = await api.ok(
                "POST", f"/api/v1/stock/stocktakes/{stocktake['id']}/cancel",
                json={"reason": "仓库临时封库"},
            )
            assert cancelled["status"] == "VOID"
            # 取消不改库存
            assert _balance_qty(product["id"], warehouse["id"]) == 8.0
            await api.fail(
                "POST", f"/api/v1/stock/stocktakes/{stocktake['id']}/cancel", json={},
                code=40013,
            )

    run(_case())


def test_stocktake_diff_rate_requires_reason() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 10, "price": 2}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            stocktake = await api.ok("POST", "/api/v1/stock/stocktakes", json={
                "warehouseId": warehouse["id"], "countMode": "PARTIAL",
                "productIds": [product["id"]],
            })
            detail = await api.ok("GET", f"/api/v1/stock/stocktakes/{stocktake['id']}")
            line = next(item for item in detail["lines"]
                        if item["productId"] == product["id"])
            await api.ok(
                "PUT", f"/api/v1/stock/stocktakes/{stocktake['id']}/counts",
                json={"lines": [{"lineId": line["id"], "countQty": 6}]},
            )
            # 差异率 40% > 5%，未填原因拒绝完成（BR-INV-041）
            failed = await api.fail(
                "POST", f"/api/v1/stock/stocktakes/{stocktake['id']}/finish", json={},
                code=40001,
            )
            assert failed["data"]["detail"]["field"] == "reason"

            finished = await api.ok(
                "POST", f"/api/v1/stock/stocktakes/{stocktake['id']}/finish",
                json={"reason": "现场短少"},
            )
            assert finished["status"] == "DONE"
            detail = await api.ok("GET", f"/api/v1/stock/stocktakes/{stocktake['id']}")
            assert float(detail["diffQty"]) == 4.0
            assert float(detail["diffRate"]) == 0.4
            assert float(detail["diffAmount"]) == 8.0
            assert _balance_qty(product["id"], warehouse["id"]) == 6.0

    run(_case())


# --------------------------------------------------------------------------- A2 批次台账
def test_batch_ledger_tracks_in_out_and_void() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api, traceMode="BATCH")
            warehouse = await make_warehouse(api)
            batch_no = "BT-INV-0001"
            await make_stock_order(
                api,
                lines=[{"productId": product["id"], "qty": 100, "price": 3,
                        "batchNo": batch_no}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            row = tdb.fetch_one(
                "SELECT * FROM batch WHERE batch_no = ? AND product_id = ?",
                (batch_no, product["id"]),
            )
            assert row is not None and round(float(row["qty"]), 4) == 100.0
            assert row["status"] == "ACTIVE"

            out = await make_stock_order(
                api, order_type="OUT",
                lines=[{"productId": product["id"], "qty": 40, "price": 3,
                        "batchNo": batch_no}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            row = tdb.fetch_one(
                "SELECT * FROM batch WHERE batch_no = ? AND product_id = ?",
                (batch_no, product["id"]),
            )
            assert round(float(row["qty"]), 4) == 60.0

            # 作废出库单 → 批次台账回滚
            await api.ok("POST", f"/api/v1/stock/orders/{out['id']}/void",
                         json={"reason": "拣错批次"})
            row = tdb.fetch_one(
                "SELECT * FROM batch WHERE batch_no = ? AND product_id = ?",
                (batch_no, product["id"]),
            )
            assert round(float(row["qty"]), 4) == 100.0
            assert _balance_qty(product["id"], warehouse["id"]) == 100.0

    run(_case())


def test_warehouse_filter_on_txn_page() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 12, "price": 1}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            page = await api.ok(
                "GET", f"/api/v1/stock/transactions?productId={product['id']}"
                       f"&warehouseId={warehouse['id']}&pageSize=200"
            )
            assert page["total"] == 1
            txn = page["list"][0]
            assert txn["warehouseName"] == warehouse["name"]
            assert txn["directionLabel"] == "入库"
            assert txn["bizTypeLabel"]
            assert DECIMAL4.match(txn["balanceAfter"])

    run(_case())


def test_stock_order_list_labels() -> None:
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await make_product(api)
            warehouse = await make_warehouse(api)
            await make_stock_order(
                api, lines=[{"productId": product["id"], "qty": 2, "price": 1}],
                warehouse_id=warehouse["id"], confirm=True,
            )
            page = await api.ok(
                "GET", f"/api/v1/stock/orders?orderType=IN&pageSize=200"
            )
            assert page["total"] >= 1
            item = page["list"][0]
            assert item["orderTypeLabel"] == "入库"
            assert item["statusLabel"]
            assert item["bizTypeLabel"]

    run(_case())
