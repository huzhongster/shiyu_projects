"""C01 采购收货 → IQC 不合格 → 让步接收两级审批 → 放行入库 → 应付入账。

链路图
------

::

    PO(已审核) ──收货单(草稿)──▶ IQC 检验(FAIL)
                                    │
                          审核被卡点拦住 (40014)
                                    │
             让步接收：create → submit → tech-approve → customer-approve
                                    │
             检验结论 CONCESSION / 让步单 APPROVED
                                    │
                     审核入库 ──▶ PUR_IN 台账 +N ──▶ 应付 +N×单价

本链路守的四个不变量
--------------------

1. **卡点作用在"审核"而不是"收货"**：收货单可以先建，但没放行就绝不能
   生成库存台账与应付凭证；
2. **放行只有两条路**：检验结论 PASS/CONCESSION，或已审批的让步接收单；
   已过 ``valid_until`` 的让步单不再具备放行效力（D-1 缺陷回归）；
3. **强制放行必须写原因**，原因太短视同未填；
4. **库存与财务同时成立**：``stock_txn`` 净额 == ``stock_balance``，
   应付金额 == 入库单金额；
5. **退货不得凭空产生**：可退量 = 合格入库量 − 已退量，超量在建单时就被拒
   （BR-PUR-014，D-3 缺陷回归）。

三条纪律（与 ``test_80`` / ``test_81`` 一致）
-------------------------------------------

1. **断言读两端**：接口回吐 + 库内事实，两边必须同时成立；
2. **业务结论优先**：不断言 HTTP 200，只断言数量、金额、状态衔接；
3. **不回滚断言**：库存台账、批次放行、应付凭证这类容易被悄悄跳过的副作用，
   全部写成硬断言。
"""

from __future__ import annotations

import datetime as dt

import pytest

from tests.support.chain import (
    MISSING_PARAM,
    NOT_FOUND,
    QTY_RULE,
    RULE_VIOLATION,
    VALIDATION,
    api_by_role,
    api_second_tenant,
    assert_ap,
    assert_stock_conserved,
    assert_stock_order_balanced,
    audit_receipt,
    concession_for_inspection,
    concession_release,
    d,
    db_state,
    f,
    factory,
    gate_off,
    gate_on,
    inspection_from_receipt,
    ledger_of,
    make_client,
    purchase_receipt,
    run,
    tdb,
)

pytestmark = pytest.mark.contract

RECEIPT_QTY = 40
RECEIPT_PRICE = 4.5


def _audit_path(receipt_id: int) -> str:
    return f"/api/v1/purchase/receipts/{receipt_id}/audit"


def _pur_in_order(receipt_id: int) -> int | None:
    value = tdb.scalar(
        "SELECT id FROM stock_order WHERE biz_type = 'PUR_IN' "
        "AND src_doc_id = ? AND is_deleted = 0 ORDER BY id DESC",
        (receipt_id,), 0)
    return int(value) if value else None


# --------------------------------------------------------------------------
# 正向：整条链路一次走通
def test_iqc_fail_blocks_audit_until_concession_approved():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            ctx = await factory(api, customer=False)
            product_id = ctx["component"]["id"]
            batch_no = f"B{f.uniq('IQC')}"
            base_ledger = ledger_of(product_id)

            receipt = await purchase_receipt(
                api, product_id, RECEIPT_QTY, price=RECEIPT_PRICE, batch_no=batch_no)
            inspection = await inspection_from_receipt(
                qc, receipt["id"], defectQty=5, sampleQty=8, ac=0)
            assert inspection["result"] == "FAIL", "样本 8 / 不良 5 / Ac 0 应判不合格"

            # ① 卡点开启：不合格就是不能审核
            with gate_on():
                await api.fail("POST", _audit_path(receipt["id"]),
                               code=RULE_VIOLATION, json={})
                await api.fail("POST", _audit_path(receipt["id"]),
                               code=RULE_VIOLATION, json={})
                assert db_state("purchase_receipt", receipt["id"],
                                "status") == "DRAFT", "被卡点拦下不能改状态"
                assert ledger_of(product_id) == base_ledger, "没放行就不许有入库台账"
                assert _pur_in_order(receipt["id"]) is None

            # ② 让步接收两级审批
            concession = await concession_for_inspection(
                qc, inspection["id"], RECEIPT_QTY)
            assert concession["status"] == "DRAFT"
            released = await concession_release(qc, concession["id"])
            assert released["status"] == "APPROVED"
            assert d(released["releasedQty"]) == d(RECEIPT_QTY)

            # ③ 放行后检验结论翻成 CONCESSION（追溯口径）
            ins = await qc.ok("GET", f"/api/v1/quality/inspections/{inspection['id']}")
            assert ins["result"] == "CONCESSION"
            assert ins["judgementSource"] == "CONCESSION"

            # ④ 再审核：过闸门 → 入库 + 应付
            with gate_on():
                audited = await audit_receipt(api, receipt["id"])
            assert audited["status"] == "AUDITED"

            assert ledger_of(product_id) == base_ledger + d(RECEIPT_QTY)
            assert_stock_conserved(product_id)
            order_id = _pur_in_order(receipt["id"])
            assert order_id, "审核后必须生成采购入库单"
            assert_stock_order_balanced(order_id)

            expected_ap = d(RECEIPT_QTY) * d(RECEIPT_PRICE)
            assert assert_ap(receipt["id"], expected_ap) == expected_ap

    run(scenario())


# --------------------------------------------------------------------------
# 负向 1：技术审批必须写意见
def test_concession_requires_tech_comment():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            ctx = await factory(api, customer=False)
            receipt = await purchase_receipt(api, ctx["component"]["id"], 10, price=4.5)
            inspection = await inspection_from_receipt(
                qc, receipt["id"], defectQty=5, sampleQty=8, ac=0)
            concession = await concession_for_inspection(qc, inspection["id"], 10)
            base = f"/api/v1/quality/concessions/{concession['id']}"
            await qc.ok("POST", f"{base}/submit", json={})

            await qc.fail("POST", f"{base}/tech-approve",
                          code=MISSING_PARAM, json={})
            row = await qc.ok("GET", base)
            assert row["status"] == "PENDING_TECH", "审批失败不能推进状态"

            approved = await qc.ok("POST", f"{base}/tech-approve",
                                   json={"comment": "尺寸在公差带内"})
            assert approved["status"] == "PENDING_CUSTOMER"
            assert approved["techUserName"], "技术审批需留痕审批人"
            assert approved["validUntil"], "通过后必须给出有效期"

    run(scenario())


# --------------------------------------------------------------------------
# 负向 2：D-1 过期让步单不再放行
def test_expired_concession_cannot_release():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            ctx = await factory(api, customer=False)
            product_id = ctx["component"]["id"]
            base_ledger = ledger_of(product_id)
            receipt = await purchase_receipt(api, product_id, 20, price=4.5)
            inspection = await inspection_from_receipt(
                qc, receipt["id"], defectQty=5, sampleQty=8, ac=0)
            concession = await concession_for_inspection(qc, inspection["id"], 20)
            released = await concession_release(qc, concession["id"])
            assert released["status"] == "APPROVED"

            # 放行有效期内本可审核；把有效期改到昨天后必须重新被拦住
            expired = (dt.datetime.now() - dt.timedelta(days=1)).strftime(
                "%Y-%m-%d %H:%M:%S.000000")
            tdb.fixture_write(
                "UPDATE concession_order SET valid_until = ? WHERE id = ?",
                (expired, concession["id"]))
            assert db_state("concession_order", concession["id"],
                            "valid_until") == expired

            with gate_on():
                await api.fail("POST", _audit_path(receipt["id"]),
                               code=RULE_VIOLATION, json={})
            assert db_state("purchase_receipt", receipt["id"], "status") == "DRAFT"
            assert ledger_of(product_id) == base_ledger

    run(scenario())


# --------------------------------------------------------------------------
# 负向 3：强制放行必须写原因（写了才放行）
def test_gate_override_needs_reason():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            ctx = await factory(api, customer=False)
            product_id = ctx["component"]["id"]
            base_ledger = ledger_of(product_id)
            receipt = await purchase_receipt(api, product_id, 12, price=4.5)
            await inspection_from_receipt(
                qc, receipt["id"], defectQty=5, sampleQty=8, ac=0)

            with gate_on():
                # 原因太短（<2 字）视为未填
                await api.fail("POST", _audit_path(receipt["id"]),
                               code=VALIDATION, json={"qcOverrideReason": "特"})
                assert db_state("purchase_receipt", receipt["id"],
                                "status") == "DRAFT"
                assert ledger_of(product_id) == base_ledger

                audited = await api.ok(
                    "POST", _audit_path(receipt["id"]),
                    json={"qcOverrideReason": "客户书面同意让步接收"})
            assert audited["status"] == "AUDITED"
            assert ledger_of(product_id) == base_ledger + d(12)
            assert_stock_conserved(product_id)

    run(scenario())


# --------------------------------------------------------------------------
# 边界：卡点关闭时收货即可入库（不能残留"必须检验"的硬编码）
def test_gate_off_allows_audit_without_inspection():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api, customer=False)
            product_id = ctx["component"]["id"]
            base_ledger = ledger_of(product_id)
            receipt = await purchase_receipt(api, product_id, 8, price=4.5)

            with gate_off():
                audited = await audit_receipt(api, receipt["id"])
            assert audited["status"] == "AUDITED"
            assert ledger_of(product_id) == base_ledger + d(8)
            assert_stock_conserved(product_id)

    run(scenario())


# --------------------------------------------------------------------------
# 负向 4：跨租户写不进去
def test_cross_tenant_concession_write_blocked(second_tenant: dict) -> None:
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            qc = await api_by_role(client, "R5")
            other = await api_second_tenant(client)
            ctx = await factory(api, customer=False)
            receipt = await purchase_receipt(api, ctx["component"]["id"], 10, price=4.5)
            inspection = await inspection_from_receipt(
                qc, receipt["id"], defectQty=5, sampleQty=8, ac=0)

            await other.fail("POST", "/api/v1/quality/concessions", code=NOT_FOUND,
                             json={"inspectionId": inspection["id"], "qty": 10,
                                   "severity": "MINOR", "defectDesc": "越权"})
            await other.fail(
                "GET", f"/api/v1/quality/inspections/{inspection['id']}",
                code=NOT_FOUND)

            mine = await qc.ok("GET",
                               f"/api/v1/quality/inspections/{inspection['id']}")
            assert mine["result"] == "FAIL", "越权请求不能改动检验结论"
            assert tdb.count("concession_order", "inspection_id = ?",
                             (inspection["id"],)) == 0

    run(scenario())


# --------------------------------------------------------------------------
# 负向 5：可退量封顶（D-3 缺陷回归）
def test_purchase_return_qty_capped_by_qualified_qty():
    """BR-PUR-014：可退量 = 合格入库量 − 已退量，超量必须在**建单**时被拒。

    D-3 的原始症状是建单不设限，超退要等审核时由库存 40904 兜底——用户会在
    错误的环节（审核）才看到错误（数量）。回归断言三件事：
    ① 首单超量直接 40018；② 已退量把额度吃掉；③ 额度用尽后再退 1 件也拒。
    """
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api, customer=False)
            product_id = ctx["component"]["id"]
            receipt = await purchase_receipt(
                api, product_id, RECEIPT_QTY, price=RECEIPT_PRICE)
            await audit_receipt(api, receipt["id"])

            line_id = int(tdb.scalar(
                "SELECT id FROM purchase_receipt_line WHERE receipt_id = ? "
                "ORDER BY id LIMIT 1", (receipt["id"],)))
            qualified = d(tdb.scalar(
                "SELECT qualified_qty FROM purchase_receipt_line WHERE id = ?",
                (line_id,)))
            assert qualified == d(RECEIPT_QTY), "审核后合格量应等于收货量"

            base = {
                "supplierId": ctx["supplier"]["id"],
                "warehouseId": receipt["warehouseId"],
                "receiptId": receipt["id"],
                "reason": "来料不良退货",
            }

            def draft(qty: float) -> dict:
                return {**base, "lines": [{
                    "productId": product_id,
                    "receiptLineId": line_id,
                    "qty": qty,
                    "price": RECEIPT_PRICE,
                }]}

            # ① 一张都没退，退 45/40 就是超量
            await api.fail("POST", "/api/v1/purchase/returns", code=QTY_RULE,
                           json=draft(RECEIPT_QTY + 5))
            assert tdb.count("purchase_return", "receipt_id = ?",
                             (receipt["id"],)) == 0, "超量建单不能留下单据"

            # ② 退 30 → 额度只剩 10
            first = await api.ok("POST", "/api/v1/purchase/returns",
                                 json=draft(30))
            assert d(first["totalQty"]) == d(30)
            await api.fail("POST", "/api/v1/purchase/returns", code=QTY_RULE,
                           json=draft(15))

            # ③ 正好退完 10 可以，之后再退 1 件都不行
            rest = await api.ok("POST", "/api/v1/purchase/returns", json=draft(10))
            assert d(rest["totalQty"]) == d(10)
            await api.fail("POST", "/api/v1/purchase/returns", code=QTY_RULE,
                           json=draft(1))

            total_returned = d(tdb.scalar(
                "SELECT COALESCE(SUM(qty), 0) FROM purchase_return_line "
                "WHERE receipt_line_id = ? AND is_deleted = 0", (line_id,)))
            assert total_returned == d(RECEIPT_QTY), "累计退货量不得超过合格入库量"

    run(scenario())
