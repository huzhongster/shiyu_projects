"""采购模块增强能力：不良品处置、可退货明细、采购明细/补货/履约洞察。

覆盖 PRD 验收点：
- AC-PUR-010/011：入库 ``合格数 + 不良数 = 数量``，审核只入库合格数，
  不良品选择「退货」时自动生成草稿退货单；
- BR-PUR-030：可关闭未到货明细的剩余数量，关闭后不再计入在途；
- AC-PUR-020：补货建议 = ``安全库存 + 在制需求 + 占用 - 在库 - 在途``（不取整）；
- 履约跟踪：在途/逾期风险分布与汇总口径一致。
"""

from __future__ import annotations

from tests.conftest import api_by_role, make_client, run, tdb
from tests.factories import make_supplier, seed_id


def _wh() -> int:
    return seed_id("warehouse", "WH01")


def _steel() -> int:
    return seed_id("product", "M001")


def _balance_qty(product_id: int, warehouse_id: int) -> float:
    row = tdb.fetch_one(
        "SELECT COALESCE(SUM(qty), 0) AS qty FROM stock_balance "
        "WHERE product_id = ? AND warehouse_id = ?",
        (product_id, warehouse_id),
    )
    return round(float(row["qty"]), 4)


async def _audited_order(api, *, qty: float, price: float = 4.5) -> dict:
    po = await api.ok("POST", "/api/v1/purchase/orders", json={
        "supplierId": seed_id("supplier", "S001"),
        "warehouseId": _wh(),
        "lines": [{"productId": _steel(), "qty": qty, "price": price}],
    })
    await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit")
    return await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit")


# --------------------------------------------------------------------------
# AC-PUR-010 / AC-PUR-011：不良品入库
def test_receipt_defect_only_stocks_qualified_and_auto_returns():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await _audited_order(api, qty=200)
            before = _balance_qty(_steel(), _wh())

            receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
                "poId": po["id"], "warehouseId": _wh(),
                "lines": [{
                    "productId": _steel(),
                    "poLineId": po["lines"][0]["id"],
                    "qty": 100, "price": 4.5,
                    "qualifiedQty": 80, "defectQty": 20,
                    "disposal": "RETURN",
                }],
            })
            assert float(receipt["totalQty"]) == 100
            assert _balance_qty(_steel(), _wh()) == before, "草稿入库单不影响库存"

            await api.ok("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit")
            assert _balance_qty(_steel(), _wh()) == before + 80, "只入库合格数"

            order = await api.ok("GET", f"/api/v1/purchase/orders/{po['id']}")
            assert float(order["receivedQty"]) == 100
            assert order["status"] == "PARTIALLY_EXECUTED"
            assert float(order["remainQty"]) == 100
            assert order["progress"] == 50

            returns = await api.ok(
                "GET", f"/api/v1/purchase/returns?receiptId={receipt['id']}"
            )
            rows = returns["list"]
            assert len(rows) == 1, "不良品选择退货应自动生成一张退货单"
            auto = rows[0]
            assert auto["status"] == "DRAFT"
            assert auto["receiptId"] == receipt["id"]
            assert float(auto["totalQty"]) == 20

    run(scenario())


def test_receipt_defect_sum_must_equal_qty():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await _audited_order(api, qty=50)
            await api.fail("POST", "/api/v1/purchase/receipts", code=40019, json={
                "poId": po["id"], "warehouseId": _wh(),
                "lines": [{
                    "productId": _steel(),
                    "poLineId": po["lines"][0]["id"],
                    "qty": 10, "price": 4.5,
                    "qualifiedQty": 8, "defectQty": 1,
                }],
            })

    run(scenario())


def test_receipt_audit_requires_disposal_for_defect():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await _audited_order(api, qty=50)
            receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
                "poId": po["id"], "warehouseId": _wh(),
                "lines": [{
                    "productId": _steel(),
                    "poLineId": po["lines"][0]["id"],
                    "qty": 10, "price": 4.5,
                    "qualifiedQty": 8, "defectQty": 2,
                }],
            })
            await api.fail(
                "POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit", code=40014
            )

    run(scenario())


def test_returnable_lists_remaining_after_partial_return():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await _audited_order(api, qty=100)
            receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
                "poId": po["id"], "warehouseId": _wh(),
                "lines": [{
                    "productId": _steel(),
                    "poLineId": po["lines"][0]["id"],
                    "qty": 100, "price": 4.5,
                }],
            })
            receipt = await api.ok(
                "POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit"
            )
            view = await api.ok(
                "GET", f"/api/v1/purchase/receipts/{receipt['id']}/returnable"
            )
            assert len(view["lines"]) == 1
            line = view["lines"][0]
            assert float(line["returnableQty"]) == 100
            assert float(line["returnedQty"]) == 0

            await api.ok("POST", "/api/v1/purchase/returns", json={
                "receiptId": receipt["id"],
                "supplierId": receipt["supplierId"],
                "warehouseId": _wh(),
                "reason": "来料尺寸超差",
                "lines": [{
                    "productId": _steel(),
                    "receiptLineId": line["receiptLineId"],
                    "qty": 30, "price": 4.5,
                }],
            })
            view = await api.ok(
                "GET", f"/api/v1/purchase/receipts/{receipt['id']}/returnable"
            )
            line = view["lines"][0]
            assert float(line["returnedQty"]) == 30
            assert float(line["returnableQty"]) == 70

    run(scenario())


# --------------------------------------------------------------------------
# BR-PUR-030：关闭未到货数量
def test_close_line_removes_line_from_fulfillment():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await _audited_order(api, qty=60)
            line_id = po["lines"][0]["id"]

            before = await api.ok("GET", "/api/v1/purchase/fulfillment?page=1&pageSize=200")
            assert any(row["poLineId"] == line_id for row in before["list"])

            detail = await api.ok(
                "POST", f"/api/v1/purchase/items/{line_id}/close",
                json={"reason": "剩余数量不再到货"},
            )
            assert detail["status"] == "CLOSED"
            assert float(detail["lines"][0]["closedQty"]) == 60
            assert float(detail["lines"][0]["remainQty"]) == 0
            assert detail["lines"][0]["lineStatusLabel"] == "已关闭"

            after = await api.ok("GET", "/api/v1/purchase/fulfillment?page=1&pageSize=200")
            assert not any(row["poLineId"] == line_id for row in after["list"])

    run(scenario())


# --------------------------------------------------------------------------
# AC-PUR-020：补货建议口径
def test_replenishment_suggest_formula():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            page = await api.ok(
                "GET", "/api/v1/purchase/replenishment?page=1&pageSize=100"
            )
            assert page["list"], "应至少有一条补货建议"
            for row in page["list"]:
                safety = float(row["safetyStock"])
                on_hand = float(row["onHandQty"])
                locked = float(row["lockedQty"])
                wip = float(row["wipQty"])
                on_way = float(row["onWayQty"])
                demand = float(row["demandQty"])
                supply = float(row["supplyQty"])
                suggest = float(row["suggestQty"])
                assert round(demand, 4) == round(safety + wip + locked, 4)
                assert round(supply, 4) == round(on_hand + on_way, 4)
                assert round(suggest, 4) == round(max(0.0, demand - supply), 4)
                assert suggest > 0, "默认只返回缺口行"

            summary = await api.ok("GET", "/api/v1/purchase/replenishment/summary")
            assert summary["shortageCount"] == len(page["list"])

    run(scenario())


def test_replenishment_generate_creates_draft_orders():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            supplier = await make_supplier(api)
            result = await api.ok("POST", "/api/v1/purchase/replenishment/generate", json={
                "warehouseId": _wh(),
                "items": [
                    {"productId": _steel(), "qty": 12, "price": 4.5,
                     "supplierId": supplier["id"]},
                    {"productId": _steel(), "qty": 0, "price": 4.5,
                     "supplierId": supplier["id"]},
                    {"productId": _steel(), "qty": 5, "price": 4.5},
                ],
            })
            assert len(result["created"]) == 1
            created = result["created"][0]
            assert created["supplierId"] == supplier["id"]
            assert created["lineCount"] == 1
            assert float(created["totalQty"]) == 12
            assert len(result["skipped"]) == 2, "零数量与缺供应商都应跳过"

            order = await api.ok("GET", f"/api/v1/purchase/orders/{created['poId']}")
            assert order["status"] == "DRAFT", "补货生成的是草稿，需人工审核"

    run(scenario())


# --------------------------------------------------------------------------
# 采购明细 / 履约 汇总口径
def test_fulfillment_summary_matches_rows():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            page = await api.ok("GET", "/api/v1/purchase/fulfillment?page=1&pageSize=200")
            summary = await api.ok("GET", "/api/v1/purchase/fulfillment/summary")
            rows = page["list"]
            assert summary["lineCount"] == len(rows)
            assert summary["normal"] + summary["warn"] + summary["overdue"] == len(rows)
            total_remain = round(sum(float(row["remainQty"]) for row in rows), 4)
            assert round(float(summary["remainQty"]), 4) == total_remain
            for row in rows:
                assert float(row["remainQty"]) > 0, "履约跟踪只保留未到货行"
                assert row["risk"] in ("normal", "warn", "overdue")

    run(scenario())


def test_purchase_items_filter_by_order():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            po = await _audited_order(api, qty=30)
            page = await api.ok(
                "GET", f"/api/v1/purchase/items?poId={po['id']}&page=1&pageSize=50"
            )
            assert len(page["list"]) == 1
            row = page["list"][0]
            assert row["poNo"] == po["poNo"]
            assert float(row["qty"]) == 30
            assert float(row["remainQty"]) == 30
            assert row["lineStatusLabel"] == "未到货"

            summary = await api.ok(
                "GET", f"/api/v1/purchase/items/summary?poId={po['id']}"
            )
            assert summary["lineCount"] == 1
            assert summary["openLineCount"] == 1
            assert round(float(summary["remainQty"]), 4) == 30

    run(scenario())
