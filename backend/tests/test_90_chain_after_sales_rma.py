"""C05 售后闭环：客诉 → 一键追溯 → 同批影响面 → 售后退货 → 红字入库。

链路图
------

::

    生产完工入库（落批次 B-xxx）
        │
    销售发货（带批次 B-xxx）──▶ 审核 ──▶ 出库 + 应收 AR=180
        │
    客诉登记（带 batchNo）──▶ /trace 一键追溯（能指回批次）
        │                  └─▶ /impact 同批影响面（哪些客户、多少数量）
        │
    售后工单（RETURN, qty=2）──▶ SUBMIT → APPROVE → START
        │
    COMPLETE(createDocument) ──▶ 自动生成销售退货单（DRAFT，批次随单）
        │
    销售退货单 audit ──▶ 红字入库（库存 +2，批次回补）

本链路守的四个不变量
--------------------

1. **追溯不断链**：客诉必须能按批次指回具体流向（无批次号一律 40002）；
2. **影响面可量化**：同批次发货明细 = 影响面，数量必须等于实际发出量；
3. **单据自动联**：售后完工必须留下销退单号（``linkType`` / ``linkNo``）；
4. **库存守恒**：红字入库后 ``台账 == 余额``，且批次数量回到手。

三条纪律（与 ``test_80``~``test_83`` 一致）
------------------------------------------

1. **断言读两端**：接口回吐 + ``stock_txn`` / ``finance_invoice`` 库内事实；
2. **业务结论优先**：断言批次号、影响数量、联单号，而不是 HTTP 200；
3. **不回滚断言**：应收是否冲减属于钱的口径，单独用 D-4 用例盯住（见文件末）。
"""

from __future__ import annotations

import pytest

from tests.support.chain import (
    MISSING_PARAM,
    NOT_FOUND,
    QTY_RULE,
    RULE_VIOLATION,
    VALIDATION,
    after_sales_order,
    api_by_role,
    api_second_tenant,
    assert_stock_conserved,
    complaint,
    d,
    f,
    factory,
    ledger_of,
    make_client,
    prod_in_orders,
    rma_return,
    run,
    tdb,
    wo_to_finished,
    wo_to_running,
)

pytestmark = pytest.mark.contract

SHIP_QTY = 6
SHIP_PRICE = 30
RETURN_QTY = 2


def _batch_of(product_id: int) -> dict:
    row = tdb.fetch_one(
        "SELECT batch_no, qty FROM batch WHERE product_id = ? AND qty > 0 "
        "ORDER BY id DESC LIMIT 1", (product_id,))
    assert row is not None, "成品必须落批次，否则售后追溯无从下手"
    return row


async def _produce_and_ship(api, ctx: dict, *, qty: float = SHIP_QTY,
                            price: float = SHIP_PRICE) -> dict:
    """销售订单 → 生产完工入库 → 带批次发货审核（回吐出库 + 应收）。"""
    finished = ctx["finished"]["id"]
    customer = ctx["customer"]
    so = await f.make_sales_order(api, customerId=customer["id"], lines=[
        {"productId": finished, "qty": qty, "price": price}])
    await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit", json={})
    await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit", json={})

    wo, _tasks = await wo_to_running(api, finished, qty=qty)
    await wo_to_finished(api, wo)
    receipts = prod_in_orders(wo["id"])
    assert receipts, "完工必须自动生成生产入库单"
    warehouse_id = int(receipts[0]["warehouse_id"])

    batch_no = _batch_of(finished)["batch_no"]
    detail = await api.ok("GET", f"/api/v1/sales/orders/{so['id']}")
    shipment = await api.ok("POST", "/api/v1/sales/shipments", json={
        "soId": so["id"],
        "warehouseId": warehouse_id,
        "lines": [{
            "productId": finished,
            "soLineId": detail["lines"][0]["id"],
            "qty": qty,
            "price": price,
            "batchNo": batch_no,
        }],
    })
    shipment = await api.ok("POST",
                            f"/api/v1/sales/shipments/{shipment['id']}/audit",
                            json={})
    return {"so": so, "wo": wo, "shipment": shipment, "batchNo": batch_no,
            "warehouseId": warehouse_id}


# --------------------------------------------------------------------------
# 正向：客诉 → 追溯 → 影响面 → 售后退货 → 红字入库
def test_return_chain_from_complaint_to_restock():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            finished = ctx["finished"]["id"]
            flow = await _produce_and_ship(api, ctx)
            batch_no = flow["batchNo"]
            assert ledger_of(finished) == d(0), "发完 6 件后成品应为 0"

            row = await complaint(
                api, customer_id=ctx["customer"]["id"], batch_no=batch_no,
                product_id=finished, qty=RETURN_QTY, category="APPEARANCE",
                severity="L2")
            assert row["responseDueAt"], "分级后必须算出首次响应时限"

            trace = await api.ok(
                "GET", f"/api/v1/after-sales/complaints/{row['id']}/trace")
            assert trace["code"] == batch_no, "追溯必须落在客诉登记的批次上"
            assert trace["complaintNo"] == row["complaintNo"]

            impact = await api.ok(
                "GET", f"/api/v1/after-sales/complaints/{row['id']}/impact")
            assert impact["batchNo"] == batch_no
            assert impact["shipmentCount"] == 1
            assert impact["customerCount"] == 1
            assert d(impact["totalQty"]) == d(SHIP_QTY), "影响面 = 同批发出量"
            assert d(impact["customers"][0]["qty"]) == d(SHIP_QTY)
            assert impact["shipments"][0]["shipmentNo"] == \
                flow["shipment"]["shipmentNo"]
            assert impact["shipments"][0]["status"] == "AUDITED"

            order = await after_sales_order(
                api, orderType="RETURN", reason="成品外观划伤", qty=RETURN_QTY,
                complaintId=row["id"], customerId=ctx["customer"]["id"],
                productId=finished, batchNo=batch_no,
                linkType="SHIPMENT", linkId=flow["shipment"]["id"],
                linkNo=flow["shipment"]["shipmentNo"])
            assert order["status"] == "DRAFT"
            assert order["linkType"] == "SHIPMENT"
            completed = await rma_return(api, order["id"],
                                        warehouse_id=flow["warehouseId"])
            assert completed["status"] == "COMPLETED"
            assert completed["linkType"] == "SALES_RETURN"
            assert completed["linkNo"], "售后完工必须留下销退单号"

            ret = await api.ok("GET", f"/api/v1/sales/returns/{completed['linkId']}")
            assert ret["status"] == "DRAFT", "自动生成的销退单先落草稿，等审核"
            assert d(ret["totalQty"]) == d(RETURN_QTY)
            assert ret["lines"][0]["batchNo"] == batch_no, "批次必须随退货单回补"
            assert ret["sourceShipmentNo"] == flow["shipment"]["shipmentNo"]

            audited = await api.ok(
                "POST", f"/api/v1/sales/returns/{completed['linkId']}/audit", json={})
            assert audited["status"] == "AUDITED"
            assert ledger_of(finished) == d(RETURN_QTY), "红字入库必须回补 2 件"
            assert_stock_conserved(finished)
            assert d(_batch_qty(finished)) >= d(RETURN_QTY), "批次数量要跟着回来"

    run(scenario())


def _batch_qty(product_id: int):
    return tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM batch WHERE product_id = ?",
        (product_id,), 0)


# --------------------------------------------------------------------------
# 负向 1：没有批次号就没有追溯，也没有影响面
def test_impact_requires_batch_no():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            row = await complaint(api, customer_id=ctx["customer"]["id"],
                                  product_id=ctx["finished"]["id"])
            await api.fail("GET",
                           f"/api/v1/after-sales/complaints/{row['id']}/impact",
                           code=MISSING_PARAM)
            await api.fail("GET",
                           f"/api/v1/after-sales/complaints/{row['id']}/trace",
                           code=MISSING_PARAM)

    run(scenario())


# --------------------------------------------------------------------------
# 负向 2：关闭客诉的两道前置（回访 + 改进措施已验证）
def test_complaint_close_needs_visit_and_verified_improvement():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            row = await complaint(api, customer_id=ctx["customer"]["id"])
            cid = row["id"]
            for event in ("ACCEPT", "ANALYZE", "PROCESS", "RESPOND"):
                await api.ok("POST",
                             f"/api/v1/after-sales/complaints/{cid}/{event}", json={})

            await api.fail("POST", f"/api/v1/after-sales/complaints/{cid}/CLOSE",
                           code=VALIDATION, json={})
            await api.ok("POST", f"/api/v1/after-sales/complaints/{cid}/visit",
                         json={"satisfaction": 4, "visitNote": "客户认可"})

            item = await api.ok(
                "POST", f"/api/v1/after-sales/complaints/{cid}/improvements",
                json={"content": "增加外观检验工位", "deptName": "质量部"})
            await api.fail("POST", f"/api/v1/after-sales/complaints/{cid}/CLOSE",
                           code=RULE_VIOLATION, json={})

            await api.ok("PUT", f"/api/v1/after-sales/improvements/{item['id']}",
                         json={"status": "DOING"})
            await api.ok("PUT", f"/api/v1/after-sales/improvements/{item['id']}",
                         json={"status": "DONE"})
            await api.ok(
                "POST", f"/api/v1/after-sales/improvements/{item['id']}/verify",
                json={"passed": True, "verifyNote": "抽检 20 件无划伤"})
            closed = await api.ok(
                "POST", f"/api/v1/after-sales/complaints/{cid}/CLOSE", json={})
            assert closed["status"] == "CLOSED"
            assert closed["improvements"][0]["status"] == "VERIFIED"

    run(scenario())


# --------------------------------------------------------------------------
# 负向 3：退货数量不得超过已发数量（可退量按发货单核算）
def test_return_qty_capped_by_shipment():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            finished = ctx["finished"]["id"]
            flow = await _produce_and_ship(api, ctx)

            body = {
                "customerId": ctx["customer"]["id"],
                "warehouseId": flow["warehouseId"],
                "sourceShipmentId": flow["shipment"]["id"],
                "reason": "超量退货",
                "lines": [{"productId": finished, "qty": SHIP_QTY + 2,
                           "price": SHIP_PRICE}],
            }
            await api.fail("POST", "/api/v1/sales/returns", code=QTY_RULE, json=body)

            body["lines"][0]["qty"] = SHIP_QTY
            ok = await api.ok("POST", "/api/v1/sales/returns", json=body)
            assert d(ok["totalQty"]) == d(SHIP_QTY)

            # 已经退满，再退一件仍然要被拒
            body["lines"][0]["qty"] = 1
            await api.fail("POST", "/api/v1/sales/returns", code=QTY_RULE, json=body)

    run(scenario())


# --------------------------------------------------------------------------
# 负向 4：跨租户看不到别人的客诉，也不能推别人的售后单
def test_cross_tenant_after_sales_blocked(second_tenant: dict) -> None:
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            other = await api_second_tenant(client)
            ctx = await factory(api)
            row = await complaint(api, customer_id=ctx["customer"]["id"],
                                  product_id=ctx["finished"]["id"],
                                  batch_no="TENANT-ISOLATION")
            order = await after_sales_order(
                api, orderType="REPAIR", reason="跨租户验证", qty=1,
                complaintId=row["id"], customerId=ctx["customer"]["id"],
                productId=ctx["finished"]["id"])

            await other.fail("GET",
                             f"/api/v1/after-sales/complaints/{row['id']}",
                             code=NOT_FOUND)
            await other.fail("GET",
                             f"/api/v1/after-sales/orders/{order['id']}",
                             code=NOT_FOUND)
            await other.fail("POST",
                             f"/api/v1/after-sales/orders/{order['id']}/SUBMIT",
                             code=NOT_FOUND, json={})
            assert tdb.scalar("SELECT status FROM after_sales_order WHERE id = ?",
                              (order["id"],)) == "DRAFT"

    run(scenario())


# --------------------------------------------------------------------------
# 已知缺口 D-4：售后自动生成的销退单金额为 0，审核后不冲减应收
@pytest.mark.xfail(
    strict=True,
    reason=("D-4 售后退货单金额恒为 0，审核不生成红字应收；"
            "修好后本用例会 xpass 并让门禁失败，届时请同步更新 docs/21 缺陷台账"),
)
def test_rma_return_should_offset_receivable():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            flow = await _produce_and_ship(api, ctx)
            customer_id = ctx["customer"]["id"]

            ar_before = d(tdb.scalar(
                "SELECT COALESCE(SUM(amount), 0) FROM finance_invoice "
                "WHERE direction = 'AR' AND partner_id = ? AND is_deleted = 0",
                (customer_id,), 0))
            assert ar_before == d(SHIP_QTY) * d(SHIP_PRICE)

            row = await complaint(api, customer_id=customer_id,
                                  batch_no=flow["batchNo"],
                                  product_id=ctx["finished"]["id"],
                                  qty=RETURN_QTY)
            order = await after_sales_order(
                api, orderType="RETURN", reason="客诉退货", qty=RETURN_QTY,
                complaintId=row["id"], customerId=customer_id,
                productId=ctx["finished"]["id"], batchNo=flow["batchNo"])
            completed = await rma_return(api, order["id"],
                                        warehouse_id=flow["warehouseId"])
            await api.ok("POST",
                         f"/api/v1/sales/returns/{completed['linkId']}/audit",
                         json={})

            ar_after = d(tdb.scalar(
                "SELECT COALESCE(SUM(amount), 0) FROM finance_invoice "
                "WHERE direction = 'AR' AND partner_id = ? AND is_deleted = 0",
                (customer_id,), 0))
            assert ar_after == ar_before - d(RETURN_QTY) * d(SHIP_PRICE), \
                "退货 2 × 30 应冲减应收 60"

    run(scenario())
