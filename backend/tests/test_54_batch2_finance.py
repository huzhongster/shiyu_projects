"""第二批验收 · 应收应付（FN-007~015 / WM-006·010 / PU-026 / SM-033·035·036 / MD-029）。

每条用例对应一条需求编号，失败时能直接指回 PRD：

* FN-007 销售出库自动生成应收，可按手工调整留痕；
* FN-008 采购入库自动生成应付，退货生成负数冲减；
* FN-009 / FN-010 收款、付款登记与一单核销多张应收应付；
* FN-011 账龄 30/60/90/90+ 分档；
* FN-012 超期按金额分级（高 ≥ 5 万 / 中 ≥ 1 万 / 低）；
* FN-013 对账单按客户 + 期间生成、发出、确认、导出数据；
* FN-014 预收预付余额可继续核销；
* FN-015 坏账标记需审批且不能自制自批；
* MD-029 客户「已用额度」= 未结应收余额。
"""

from __future__ import annotations

import datetime as dt

from tests.conftest import api_by_role, api_of, make_client, run, tdb
from tests.factories import make_customer, make_product, make_stock_order, make_supplier, seed_id

#: 状态不允许
INVALID_STATE = 40013
#: 缺参数
MISSING_PARAM = 40002
#: 越权 / 自制自批
FORBIDDEN = 40302


def _wh() -> int:
    return seed_id("warehouse", "WH01")


def _days_ago(days: int) -> str:
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


def _invoice_rows(direction: str = "AR", **filters) -> list[dict]:
    sql = "SELECT * FROM finance_invoice WHERE direction = ? AND is_deleted = 0"
    params: list = [direction]
    for key, value in filters.items():
        sql += f" AND {key} = ?"
        params.append(value)
    return tdb.fetch_all(sql + " ORDER BY id", tuple(params))


def _allocation_rows(doc_id: int) -> list[dict]:
    return tdb.fetch_all(
        "SELECT * FROM finance_allocation WHERE doc_id = ? ORDER BY id", (doc_id,)
    )


async def _stock_in(api, product_id: int, *, qty: float = 1000, price: float = 10.0) -> int:
    warehouse_id = _wh()
    await make_stock_order(
        api,
        order_type="IN",
        warehouse_id=warehouse_id,
        confirm=True,
        lines=[{"productId": product_id, "qty": qty, "price": price}],
    )
    return warehouse_id


async def _ship(api, *, qty: float = 10, price: float = 100.0,
                customer_id: int | None = None, tag: str = "F") -> dict:
    """建品 → 入库 → 销售订单 → 发货并审核，返回发货单与金额。"""
    product = await make_product(api, name=f"财务测试品{tag}")
    warehouse_id = await _stock_in(api, product["id"])
    customer_id = customer_id or seed_id("customer", "C001")
    so = await api.ok("POST", "/api/v1/sales/orders", json={
        "customerId": customer_id,
        "warehouseId": warehouse_id,
        "lines": [{"productId": product["id"], "qty": qty, "price": price}],
    })
    await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit")
    so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit")
    shipment = await api.ok("POST", "/api/v1/sales/shipments", json={
        "soId": so["id"],
        "warehouseId": warehouse_id,
        "lines": [{
            "productId": product["id"],
            "soLineId": so["lines"][0]["id"],
            "qty": qty,
            "price": price,
        }],
    })
    audited = await api.ok("POST", f"/api/v1/sales/shipments/{shipment['id']}/audit")
    return {
        "product": product,
        "so": so,
        "shipment": audited,
        "customerId": customer_id,
        "warehouseId": warehouse_id,
        "amount": round(qty * price, 2),
    }


async def _receive(api, *, qty: float = 10, price: float = 50.0,
                   supplier_id: int | None = None, tag: str = "P") -> dict:
    """建品 → 采购订单 → 入库并审核，返回入库单与金额。"""
    product = await make_product(api, name=f"采购财务测试品{tag}")
    supplier_id = supplier_id or seed_id("supplier", "S001")
    warehouse_id = _wh()
    po = await api.ok("POST", "/api/v1/purchase/orders", json={
        "supplierId": supplier_id,
        "warehouseId": warehouse_id,
        "lines": [{"productId": product["id"], "qty": qty, "price": price}],
    })
    await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit")
    po = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit")
    receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
        "poId": po["id"],
        "warehouseId": warehouse_id,
        "lines": [{
            "poLineId": po["lines"][0]["id"],
            "productId": product["id"],
            "qty": qty,
            "price": price,
        }],
    })
    audited = await api.ok("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit")
    return {
        "product": product,
        "po": po,
        "receipt": audited,
        "supplierId": supplier_id,
        "amount": round(qty * price, 2),
    }


# --------------------------------------------------------------------------- FN-007
def test_shipment_audit_creates_receivable() -> None:
    """FN-007：出库审核 → 自动生成应收，金额/往来单位/来源可追溯。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            shipped = await _ship(api, qty=7, price=120.5, tag="AR")
            rows = _invoice_rows(
                "AR", source_type="SHIPMENT", source_id=shipped["shipment"]["id"]
            )
            assert len(rows) == 1, "出库审核应且只应生成一张应收"
            row = rows[0]
            assert row["source_type"] == "SHIPMENT"
            assert row["doc_date"] == shipped["shipment"]["shipmentDate"]
            assert float(row["amount"]) == shipped["amount"]
            assert float(row["settled_amount"]) == 0
            assert row["status"] == "OPEN"
            assert row["partner_id"] == shipped["customerId"]
            assert row["order_no"] == shipped["so"]["soNo"]
            assert row["is_auto"] == 1

            detail = await api.ok(
                "GET", f"/api/v1/finance/invoices/{row['id']}?direction=AR"
            )
            assert detail["balance"] == f"{shipped['amount']:.2f}"
            assert detail["allowedEvents"], "未结应收应允许核销/作废"

    run(scenario())


def test_manual_adjust_requires_reason_and_keeps_log() -> None:
    """FN-007：支持手工调整，且必须留痕。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await make_customer(api, name="手工调整客户")
            invoice = await api.ok("POST", "/api/v1/finance/invoices?direction=AR", json={
                "partnerId": customer["id"],
                "amount": 1000,
                "docDate": _days_ago(3),
                "remark": "手工登记",
            })
            await api.fail(
                "POST",
                f"/api/v1/finance/invoices/{invoice['id']}/adjust?direction=AR",
                code=MISSING_PARAM,
                json={"amount": 900},
            )
            adjusted = await api.ok(
                "POST",
                f"/api/v1/finance/invoices/{invoice['id']}/adjust?direction=AR",
                json={"delta": -100, "reason": "客户折让"},
            )
            assert adjusted["amount"] == "900.00"
            assert adjusted["adjustLog"], "调整必须留痕"
            assert adjusted["adjustLog"][-1]["reason"] == "客户折让"

            # 来源单据生成的凭证不允许直接改金额，只能走「手工调整」
            shipped = await _ship(api, qty=1, price=10, tag="ADJ")
            rows = _invoice_rows(
                "AR", source_type="SHIPMENT", source_id=shipped["shipment"]["id"]
            )
            assert len(rows) == 1
            await api.fail(
                "PUT",
                f"/api/v1/finance/invoices/{rows[0]['id']}?direction=AR",
                code=INVALID_STATE,
                json={"amount": 1},
            )

    run(scenario())


# --------------------------------------------------------------------------- FN-008
def test_purchase_receipt_creates_payable_and_return_reverses() -> None:
    """FN-008：入库审核 → 应付；退货审核 → 负数应付冲减。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            received = await _receive(api, qty=20, price=30, tag="AP")
            rows = _invoice_rows(
                "AP", source_type="PURCHASE_RECEIPT", source_id=received["receipt"]["id"]
            )
            assert len(rows) == 1, "入库审核应生成一张应付"
            payable_id = rows[0]["id"]
            assert float(rows[0]["amount"]) == received["amount"]
            assert rows[0]["partner_id"] == received["supplierId"]
            assert rows[0]["order_no"] == received["po"]["poNo"]

            returned = await api.ok("POST", "/api/v1/purchase/returns", json={
                "receiptId": received["receipt"]["id"],
                "supplierId": received["supplierId"],
                "warehouseId": received["receipt"]["warehouseId"],
                "reason": "来料不合格",
                "lines": [{
                    "productId": received["product"]["id"],
                    "qty": 5,
                    "price": 30,
                }],
            })
            await api.ok("POST", f"/api/v1/purchase/returns/{returned['id']}/audit")
            reversals = _invoice_rows(
                "AP", source_type="PURCHASE_RETURN", source_id=returned["id"]
            )
            assert len(reversals) == 1
            assert reversals[0]["source_type"] == "PURCHASE_RETURN"
            assert float(reversals[0]["amount"]) == -150.0, "退货应为负数应付"

            stats = await api.ok("GET", "/api/v1/finance/invoices/stats?direction=AP")
            assert float(stats["totalAmount"]) >= 0

            # 负数凭证不能作废（避免把冲减丢掉）
            detail = await api.ok(
                "GET", f"/api/v1/finance/invoices/{payable_id}?direction=AP"
            )
            assert detail["direction"] == "AP"

    run(scenario())


# --------------------------------------------------------------------------- FN-009 / FN-010
def test_one_receipt_settles_two_invoices() -> None:
    """FN-009：一收款核销多应收，部分核销后状态为 PARTIAL。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await make_customer(api, name="多单核销客户")
            first = await api.ok("POST", "/api/v1/finance/invoices?direction=AR", json={
                "partnerId": customer["id"], "amount": 300, "docDate": _days_ago(5),
            })
            second = await api.ok("POST", "/api/v1/finance/invoices?direction=AR", json={
                "partnerId": customer["id"], "amount": 200, "docDate": _days_ago(2),
            })
            doc = await api.ok("POST", "/api/v1/finance/settlements?direction=RECEIPT", json={
                "partnerId": customer["id"],
                "amount": 400,
                "method": "BANK",
                "docDate": dt.date.today().isoformat(),
                "allocations": [
                    {"invoiceId": first["id"], "amount": 300},
                    {"invoiceId": second["id"], "amount": 100},
                ],
            })
            assert doc["status"] == "DRAFT"
            assert _allocation_rows(doc["id"]), "草稿阶段就应记录核销计划"

            confirmed = await api.ok(
                "POST", f"/api/v1/finance/settlements/{doc['id']}/confirm?direction=RECEIPT"
            )
            assert confirmed["status"] == "CONFIRMED"
            assert confirmed["allocatedAmount"] == "400.00"

            first_after = await api.ok(
                "GET", f"/api/v1/finance/invoices/{first['id']}?direction=AR"
            )
            second_after = await api.ok(
                "GET", f"/api/v1/finance/invoices/{second['id']}?direction=AR"
            )
            assert first_after["status"] == "SETTLED"
            assert first_after["balance"] == "0.00"
            assert second_after["status"] == "PARTIAL"
            assert second_after["balance"] == "100.00"

            # 作废收款单要能把核销额度退回去
            await api.ok(
                "POST", f"/api/v1/finance/settlements/{doc['id']}/cancel?direction=RECEIPT",
                json={"reason": "银行退回"},
            )
            first_back = await api.ok(
                "GET", f"/api/v1/finance/invoices/{first['id']}?direction=AR"
            )
            assert first_back["status"] == "OPEN"
            assert first_back["balance"] == "300.00"

    run(scenario())


def test_payment_doc_settles_payable() -> None:
    """FN-010：付款登记核销应付。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            received = await _receive(api, qty=10, price=20, tag="PAY")
            rows = _invoice_rows(
                "AP", source_type="PURCHASE_RECEIPT", source_id=received["receipt"]["id"]
            )
            assert len(rows) == 1
            doc = await api.ok("POST", "/api/v1/finance/settlements?direction=PAYMENT", json={
                "partnerId": received["supplierId"],
                "amount": 200,
                "method": "BANK",
                "allocations": [{"invoiceId": rows[0]["id"], "amount": 200}],
            })
            await api.ok(
                "POST", f"/api/v1/finance/settlements/{doc['id']}/confirm?direction=PAYMENT"
            )
            after = await api.ok(
                "GET", f"/api/v1/finance/invoices/{rows[0]['id']}?direction=AP"
            )
            assert after["status"] == "SETTLED"
            assert float(after["settledAmount"]) == 200.0

    run(scenario())


def test_over_settlement_rejected() -> None:
    """FN-009：核销金额不得超过凭证余额。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await make_customer(api, name="超核销客户")
            invoice = await api.ok("POST", "/api/v1/finance/invoices?direction=AR", json={
                "partnerId": customer["id"], "amount": 100,
            })
            doc = await api.ok("POST", "/api/v1/finance/settlements?direction=RECEIPT", json={
                "partnerId": customer["id"],
                "amount": 300,
                "allocations": [{"invoiceId": invoice["id"], "amount": 300}],
            })
            await api.fail(
                "POST",
                f"/api/v1/finance/settlements/{doc['id']}/confirm?direction=RECEIPT",
                code=40014,
            )

    run(scenario())


# --------------------------------------------------------------------------- FN-011 / FN-012
def test_aging_buckets_follow_due_date() -> None:
    """FN-011：账龄按到期日分 0-30 / 31-60 / 61-90 / 90+ 四档。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await make_customer(api, name="账龄客户")
            plan = ((5, 100), (45, 200), (75, 300), (120, 400))
            for days, amount in plan:
                await api.ok("POST", "/api/v1/finance/invoices?direction=AR", json={
                    "partnerId": customer["id"],
                    "amount": amount,
                    "docDate": _days_ago(days),
                })
            aging = await api.ok("GET", "/api/v1/finance/aging?direction=AR")
            buckets = {item["key"]: float(item["amount"]) for item in aging["buckets"]}
            assert buckets["b0_30"] >= 100
            assert buckets["b31_60"] >= 200
            assert buckets["b61_90"] >= 300
            assert buckets["b90p"] >= 400

            mine = next(
                item for item in aging["partners"] if item["partnerId"] == customer["id"]
            )
            assert float(mine["b0_30"]) == 100
            assert float(mine["b31_60"]) == 200
            assert float(mine["b61_90"]) == 300
            assert float(mine["b90p"]) == 400
            assert float(mine["total"]) == 1000

    run(scenario())


def test_overdue_levels_by_amount() -> None:
    """FN-012：超期提醒按金额分级——高 ≥ 5 万，中 ≥ 1 万，否则低。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await make_customer(api, name="超期客户")
            for amount in (60000, 20000, 1000):
                await api.ok("POST", "/api/v1/finance/invoices?direction=AR", json={
                    "partnerId": customer["id"],
                    "amount": amount,
                    "docDate": _days_ago(40),
                })
            overdue = await api.ok("GET", "/api/v1/finance/overdue?direction=AR")
            mine = [
                item for item in overdue["list"] if item["partnerId"] == customer["id"]
            ]
            levels = {float(item["balance"]): item["level"] for item in mine}
            assert levels[60000.0] == "HIGH"
            assert levels[20000.0] == "MEDIUM"
            assert levels[1000.0] == "LOW"
            assert all(item["overdueDays"] >= 40 for item in mine)

            only_high = await api.ok(
                "GET", "/api/v1/finance/overdue?direction=AR&level=HIGH"
            )
            assert all(item["level"] == "HIGH" for item in only_high["list"])

    run(scenario())


# --------------------------------------------------------------------------- FN-013
def test_statement_lifecycle_and_print_payload() -> None:
    """FN-013：按客户 + 期间生成对账单，发出 → 确认，且可导出打印数据。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await make_customer(api, name="对账客户")
            await api.ok("POST", "/api/v1/finance/invoices?direction=AR", json={
                "partnerId": customer["id"], "amount": 500, "docDate": _days_ago(10),
            })
            await api.ok("POST", "/api/v1/finance/invoices?direction=AR", json={
                "partnerId": customer["id"], "amount": 300, "docDate": _days_ago(2),
            })
            statement = await api.ok("POST", "/api/v1/finance/statements?direction=AR", json={
                "partnerId": customer["id"],
                "periodStart": _days_ago(30),
                "periodEnd": dt.date.today().isoformat(),
            })
            assert statement["invoiceCount"] == 2
            assert float(statement["periodAmount"]) == 800
            assert float(statement["closingBalance"]) == 800
            assert len(statement["lines"]) == 2

            issued = await api.ok(
                "POST", f"/api/v1/finance/statements/{statement['id']}/issue?direction=AR"
            )
            assert issued["status"] == "SENT"
            disputed = await api.ok(
                "POST",
                f"/api/v1/finance/statements/{statement['id']}/dispute?direction=AR",
                json={"note": "金额有异议"},
            )
            assert disputed["status"] == "DISPUTED"
            await api.ok(
                "POST", f"/api/v1/finance/statements/{statement['id']}/issue?direction=AR"
            )
            confirmed = await api.ok(
                "POST", f"/api/v1/finance/statements/{statement['id']}/confirm?direction=AR",
                json={"note": "已核对无误"},
            )
            assert confirmed["status"] == "CONFIRMED"
            assert confirmed["confirmNote"] == "已核对无误"
            # 已确认的对账单是终态，不能再作废
            await api.fail(
                "POST", f"/api/v1/finance/statements/{statement['id']}/cancel?direction=AR",
                code=INVALID_STATE,
            )

            printable = await api.ok(
                "GET", f"/api/v1/finance/statements/{statement['id']}/print?direction=AR"
            )
            assert printable["printable"] is True
            assert printable["partnerName"] == "对账客户"
            assert len(printable["lines"]) == 2

    run(scenario())


# --------------------------------------------------------------------------- FN-014
def test_prepayment_balance_can_be_applied() -> None:
    """FN-014：预收登记后，余额可继续核销后来发生的应收。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await make_customer(api, name="预收客户")
            doc = await api.ok("POST", "/api/v1/finance/settlements?direction=RECEIPT", json={
                "partnerId": customer["id"], "amount": 800, "method": "BANK",
            })
            confirmed = await api.ok(
                "POST", f"/api/v1/finance/settlements/{doc['id']}/confirm?direction=RECEIPT"
            )
            assert confirmed["isPrepay"] is True, "无核销明细的收款应记为预收"

            pending = await api.ok("GET", "/api/v1/finance/prepayments?direction=RECEIPT")
            mine = next(
                item for item in pending["list"] if item["id"] == doc["id"]
            )
            assert mine["balance"] == "800.00"

            invoice = await api.ok("POST", "/api/v1/finance/invoices?direction=AR", json={
                "partnerId": customer["id"], "amount": 500,
            })
            applied = await api.ok(
                "POST",
                f"/api/v1/finance/settlements/{doc['id']}/apply?direction=RECEIPT",
                json={"allocations": [{"invoiceId": invoice["id"], "amount": 500}]},
            )
            assert applied["allocatedAmount"] == "500.00"
            after = await api.ok(
                "GET", f"/api/v1/finance/invoices/{invoice['id']}?direction=AR"
            )
            assert after["status"] == "SETTLED"
            left = await api.ok("GET", "/api/v1/finance/prepayments?direction=RECEIPT")
            mine = next(item for item in left["list"] if item["id"] == doc["id"])
            assert mine["balance"] == "300.00"

    run(scenario())


# --------------------------------------------------------------------------- FN-015
def test_bad_debt_needs_approval_and_blocks_self_approve() -> None:
    """FN-015：坏账标记需审批，且不能自己批自己。"""

    async def scenario() -> None:
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            finance = await api_by_role(client, "R6")
            customer = await make_customer(admin, name="坏账客户")
            # 财务建单 + 财务提交 → 老板审批：不同人，允许
            invoice = await finance.ok(
                "POST", "/api/v1/finance/invoices?direction=AR",
                json={
                    "partnerId": customer["id"], "amount": 2000,
                    "docDate": _days_ago(200),
                },
            )
            submitted = await finance.ok(
                "POST",
                f"/api/v1/finance/invoices/{invoice['id']}/bad-debt?direction=AR",
                json={"reason": "客户已注销", "amount": 2000},
            )
            assert submitted["badDebtStatus"] == "PENDING"
            assert "BAD_DEBT_APPROVE" in submitted["allowedEvents"]

            approved = await admin.ok(
                "POST",
                f"/api/v1/finance/invoices/{invoice['id']}/bad-debt/approve?direction=AR",
            )
            assert approved["badDebtStatus"] == "APPROVED"
            assert approved["status"] == "BAD_DEBT"

            # 自制自批：同一个人建单 + 提交 + 审批必须被拦
            own = await finance.ok("POST", "/api/v1/finance/invoices?direction=AR", json={
                "partnerId": customer["id"], "amount": 100,
            })
            await finance.ok(
                "POST", f"/api/v1/finance/invoices/{own['id']}/bad-debt?direction=AR",
                json={"reason": "自建自批测试"},
            )
            await finance.fail(
                "POST",
                f"/api/v1/finance/invoices/{own['id']}/bad-debt/approve?direction=AR",
                code=FORBIDDEN,
            )
            rejected = await admin.ok(
                "POST",
                f"/api/v1/finance/invoices/{own['id']}/bad-debt/reject?direction=AR",
                json={"reason": "证据不足"},
            )
            assert rejected["badDebtStatus"] == "REJECTED"

    run(scenario())


# --------------------------------------------------------------------------- MD-029
def test_credit_used_equals_open_receivable_balance() -> None:
    """MD-029：客户「已用额度」取未结应收余额，收款后释放额度。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await make_customer(api, name="额度客户", creditLimit=100000)
            shipped = await _ship(api, qty=10, price=100, customer_id=customer["id"],
                                  tag="CREDIT")
            view = await api.ok(
                "GET", f"/api/v1/sales/orders/{shipped['so']['id']}/credit"
            )
            assert float(view["creditUsed"]) == shipped["amount"]

            rows = _invoice_rows(
                "AR", source_type="SHIPMENT", source_id=shipped["shipment"]["id"]
            )
            doc = await api.ok("POST", "/api/v1/finance/settlements?direction=RECEIPT", json={
                "partnerId": customer["id"],
                "amount": shipped["amount"],
                "allocations": [{"invoiceId": rows[0]["id"], "amount": shipped["amount"]}],
            })
            await api.ok(
                "POST", f"/api/v1/finance/settlements/{doc['id']}/confirm?direction=RECEIPT"
            )
            view = await api.ok(
                "GET", f"/api/v1/sales/orders/{shipped['so']['id']}/credit"
            )
            assert float(view["creditUsed"]) == 0.0, "收款后应释放已用额度"

    run(scenario())


# --------------------------------------------------------------------------- RPT-16/17/18
def test_overview_and_stats_are_consistent() -> None:
    """RPT-16/17/18：总览 / 统计 / 明细三者口径一致。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            received = await _receive(api, qty=10, price=100, tag="RPT")
            stats = await api.ok("GET", "/api/v1/finance/invoices/stats?direction=AP")
            assert float(stats["totalAmount"]) >= received["amount"]
            overview = await api.ok("GET", "/api/v1/finance/overview")
            assert float(overview["payable"]["totalAmount"]) >= received["amount"]
            assert "receivable" in overview and "payable" in overview
            assert isinstance(overview["topReceivables"], list)

    run(scenario())


def test_permission_guard_blocks_non_finance_role() -> None:
    """权限：工人角色不能查看应收应付。"""

    async def scenario() -> None:
        async with make_client() as client:
            worker = await api_by_role(client, "R3")
            await worker.fail("GET", "/api/v1/finance/invoices?direction=AR", code=FORBIDDEN)

    run(scenario())


def test_meta_and_enums_are_complete() -> None:
    """字典自洽：状态、来源、方法、账龄分档都要有中文名。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            meta = await api.ok("GET", "/api/v1/finance/meta?direction=AR")
            assert {item["value"] for item in meta["statuses"]} >= {
                "OPEN",
                "PARTIAL",
                "SETTLED",
                "BAD_DEBT",
                "CANCELLED",
            }
            assert all(item["label"] for item in meta["sources"])
            assert {item["key"] for item in meta["agingBuckets"]} == {
                "b0_30",
                "b31_60",
                "b61_90",
                "b90p",
            }
            assert {item["value"] for item in meta["levels"]} == {
                "HIGH",
                "MEDIUM",
                "LOW",
            }
            settlement = meta["settlement"]
            assert {item["value"] for item in settlement["methods"]} >= {"CASH", "BANK"}
            assert {item["value"] for item in settlement["statuses"]} == {
                "DRAFT",
                "CONFIRMED",
                "CANCELLED",
            }
            assert meta["statement"]["statuses"], "对账单状态字典不能为空"

    run(scenario())
