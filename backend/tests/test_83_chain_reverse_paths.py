"""L4 链路测试 #4：逆向链路（退货 / 冲销 / 作废 / 反核销）。

正向链路（`test_80`/`81`/`82`）验的是「业务能不能推进」，本文件验的是反过来的
一半：**已经落地的账，能不能干净地退回去**。这一半边最容易出事——库存加了两次、
金额冲了两回、单据作废了但台账没回滚。

四条逆向路径：::

    销售退货：发货(AUDITED) ──► 退货单(DRAFT) ──audit──► IN 入库 + 负数应收
    采购退货：收货(AUDITED) ──► 退货单(DRAFT) ──audit──► OUT 出库 + 负数应付
    报工冲销：已审批报工 ──reverse──► 负数报工单（工资为负、工序良品归零）
    库存作废：已确认出入库单 ──void──► 台账冲回 + 批次回滚 + 余额归零

外加两条「钱回头」的动作：收款单作废（反核销）把凭证从 SETTLED 退回 OPEN，
以及凭证作废的前置条件（已核销不允许作废）。

错误码口径：``MISSING_PARAM=40002``、``INVALID_STATE=40013``、
``RULE_VIOLATION=40014``、``QTY_RULE=40018``、
``REPORT_ALREADY_REVERSED=40907``、``STOCK_NOT_ENOUGH=40904``。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from tests import factories as f
from tests.conftest import (
    api_by_role,
    api_of,
    api_second_tenant,
    make_client,
    run,
    tdb,
)
from tests.test_67_uat_regression import (
    _emp,
    _product_with_bom,
    _qty_of,
    _warehouse_with_stock,
    _work_order,
)
from tests.test_80_chain_procure_to_pay import (
    _ap_invoices,
    _po_audited,
    _receive,
)
from tests.test_81_chain_order_to_cash import (
    _ar_invoices,
    _produce,
    _ship,
    _so_audited,
)

# --------------------------------------------------------------------------- 错误码
MISSING_PARAM = 40002
VALIDATION = 40001
INVALID_STATE = 40013
RULE_VIOLATION = 40014
QTY_RULE = 40018
NOT_FOUND = 40401
FORBIDDEN_PERMISSION = 40302
STOCK_NOT_ENOUGH = 40904
REPORT_ALREADY_REVERSED = 40907


# --------------------------------------------------------------------------- 工具
def _d(value: Any) -> Decimal:
    return Decimal(str(value or 0))


def _balance_qty(product_id: int) -> Decimal:
    return _d(tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM stock_balance WHERE product_id = ?",
        (product_id,), 0))


def _ledger_qty(product_id: int) -> Decimal:
    return _d(tdb.scalar(
        "SELECT COALESCE(SUM(qty * direction), 0) FROM stock_txn WHERE product_id = ?",
        (product_id,), 0))


def _batch_qty(product_id: int) -> Decimal:
    return _d(tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM batch WHERE product_id = ?",
        (product_id,), 0))


def _stock_orders(src_doc_type: str, src_doc_id: int) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM stock_order WHERE src_doc_type = ? AND src_doc_id = ? "
        "AND is_deleted = 0 ORDER BY id", (src_doc_type, src_doc_id))


def _invoices(source_type: str, source_id: int, direction: str) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM finance_invoice WHERE source_type = ? AND source_id = ? "
        "AND direction = ? AND is_deleted = 0 ORDER BY id",
        (source_type, source_id, direction))


# ================================================ ① 销售退货：货回仓、应收冲减
def test_chain_sales_return_restores_stock_and_offsets_receivable() -> None:
    """客户退 4 件：库存 +4、应收 −320、可退数量收敛、已审核单不可删不可重审。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=1, material_price="5",
                                          stock=200, steps=2)
            finished = ctx["finished"]["id"]
            customer = await f.make_customer(api, name=f"退货客户{f.uniq('C')}")

            # 备货：10 件成品，落地批次
            await _produce(api, product_id=finished, qty=10)
            assert _qty_of(finished) == _d(10)
            batch_no = tdb.scalar(
                "SELECT batch_no FROM batch WHERE product_id = ? AND qty > 0", (finished,))
            assert batch_no, "成品必须有批次，退货才能按批回流"
            warehouse_id = _warehouse_with_stock(finished)

            # 发货 10 件 → 应收 800
            so = await _so_audited(api, customer_id=customer["id"],
                                   product_id=finished, qty=10, price=80,
                                   warehouse_id=warehouse_id)
            shipment = await _ship(api, so=so, product_id=finished, qty=10,
                                   price=80, warehouse_id=warehouse_id,
                                   batch_no=batch_no)
            assert _qty_of(finished) == _d(0), "发货后成品库存必须清零"
            ar = _ar_invoices(shipment["id"])
            assert len(ar) == 1 and _d(ar[0]["amount"]) == _d(800)

            # ---------- 可退明细：已发 10 / 已退 0 / 可退 10 ----------
            returnable = await api.ok(
                "GET", f"/api/v1/sales/shipments/{shipment['id']}/returnable")
            line = returnable["lines"][0]
            assert _d(line["shippedQty"]) == _d(10)
            assert _d(line["returnedQty"]) == _d(0)
            assert _d(line["returnableQty"]) == _d(10)

            # 超额退货必须在建单时被拒（不是等审核才发现）
            await api.fail("POST", "/api/v1/sales/returns", QTY_RULE, json={
                "customerId": customer["id"], "warehouseId": warehouse_id,
                "sourceShipmentId": shipment["id"],
                "lines": [{"productId": finished, "qty": 11, "price": 80,
                           "batchNo": batch_no}],
            })

            # ---------- 建退货单（草稿不动物流） ----------
            draft = await api.ok("POST", "/api/v1/sales/returns", json={
                "customerId": customer["id"], "warehouseId": warehouse_id,
                "sourceShipmentId": shipment["id"],
                "reason": "客户尺寸不符",
                "lines": [{"productId": finished, "qty": 4, "price": 80,
                           "batchNo": batch_no}],
            })
            assert draft["status"] == "DRAFT"
            assert _d(draft["totalAmount"]) == _d(320)
            assert _qty_of(finished) == _d(0), "草稿退货单不能提前加库存"

            # 草稿也占用可退额度 → 可退只剩 6
            returnable = await api.ok(
                "GET", f"/api/v1/sales/shipments/{shipment['id']}/returnable")
            assert _d(returnable["lines"][0]["returnedQty"]) == _d(4)
            assert _d(returnable["lines"][0]["returnableQty"]) == _d(6)

            # ---------- 审核：入库 + 负数应收 ----------
            audited = await api.ok(
                "POST", f"/api/v1/sales/returns/{draft['id']}/audit", json={})
            assert audited["status"] == "AUDITED"

            orders = _stock_orders("SALES_RETURN", draft["id"])
            assert len(orders) == 1
            assert orders[0]["order_type"] == "IN", "销售退货必须入成品仓"
            assert orders[0]["status"] == "CONFIRMED"
            assert _qty_of(finished) == _d(4), "退货审核后库存回到 4 件"

            credit = _invoices("SALES_RETURN", draft["id"], "AR")
            assert len(credit) == 1
            assert _d(credit[0]["amount"]) == _d(-320), \
                "退货必须开负数应收来冲减客户欠款"
            assert _ledger_qty(finished) == _balance_qty(finished), \
                "退货之后余额表与台账必须仍然一致"

            # ---------- 幂等 / 不可逆：重复审核、删除已审核单都要被拒 ----------
            await api.fail("POST", f"/api/v1/sales/returns/{draft['id']}/audit",
                           INVALID_STATE, json={})
            assert _qty_of(finished) == _d(4), "重复审核不能把库存加两次"
            assert len(_stock_orders("SALES_RETURN", draft["id"])) == 1
            await api.fail("DELETE", f"/api/v1/sales/returns/{draft['id']}",
                           INVALID_STATE)

            # ---------- 反核销：收款 800 → 结清 → 作废收款单 → 回到未收 ----------
            payment = await api.ok(
                "POST", "/api/v1/finance/settlements?direction=RECEIPT", json={
                    "partnerId": customer["id"], "amount": 800, "method": "BANK",
                    "allocations": [{"invoiceId": ar[0]["id"], "amount": 800}],
                })
            await api.ok(
                "POST",
                f"/api/v1/finance/settlements/{payment['id']}/confirm?direction=RECEIPT",
                json={})
            settled = await api.ok(
                "GET", f"/api/v1/finance/invoices/{ar[0]['id']}?direction=AR")
            assert settled["status"] == "SETTLED"

            # 已核销的凭证不允许直接作废（必须先反核销）
            await api.fail(
                "POST", f"/api/v1/finance/invoices/{ar[0]['id']}/cancel?direction=AR",
                INVALID_STATE, json={"reason": "客户退货"})

            await api.ok(
                "POST",
                f"/api/v1/finance/settlements/{payment['id']}/cancel?direction=RECEIPT",
                json={"reason": "收款账户录错"})
            reopened = await api.ok(
                "GET", f"/api/v1/finance/invoices/{ar[0]['id']}?direction=AR")
            assert reopened["status"] == "OPEN", "反核销后应收必须回到未收"
            assert _d(reopened["settledAmount"]) == _d(0)
            assert _d(tdb.scalar(
                "SELECT settled_amount FROM finance_invoice WHERE id = ?",
                (ar[0]["id"],))) == _d(0), "库内已核销金额也必须真的回滚"

            # 反核销之后才允许作废凭证
            cancelled = await api.ok(
                "POST", f"/api/v1/finance/invoices/{ar[0]['id']}/cancel?direction=AR",
                json={"reason": "客户已退货"})
            assert cancelled["status"] == "CANCELLED"

    run(_case())


# ============================================ ② 采购退货：料退回、应付冲减
def test_chain_purchase_return_offsets_payable_and_respects_stock_limit() -> None:
    """退 4 件给供应商：库存 −4、应付 −80；再退 7 件在建单时就被可退量校验挡下。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            supplier = await f.make_supplier(api, name=f"退货供应商{f.uniq('S')}")
            material = await f.make_product(api, name=f"退货物料{f.uniq('M')}",
                                            category="MATERIAL")

            po = await _po_audited(api, supplier_id=supplier["id"],
                                   product_id=material["id"], qty=10, price=20)
            receipt = await _receive(api, po=po, product_id=material["id"],
                                     qty=10, price=20)
            assert _balance_qty(material["id"]) == _d(10)
            ap = _ap_invoices(receipt["id"])
            assert len(ap) == 1 and _d(ap[0]["amount"]) == _d(200)

            # ---------- 可退明细 ----------
            returnable = await api.ok(
                "GET", f"/api/v1/purchase/receipts/{receipt['id']}/returnable")
            item = returnable["lines"][0]
            assert _d(item["qty"]) == _d(10)
            assert _d(item["returnedQty"]) == _d(0)
            assert _d(item["returnableQty"]) == _d(10)

            common = {"supplierId": supplier["id"],
                      "warehouseId": returnable["warehouseId"],
                      "receiptId": receipt["id"]}

            # ---------- 退货 4 件 ----------
            draft = await api.ok("POST", "/api/v1/purchase/returns", json={
                **common, "reason": "来料尺寸超差",
                "lines": [{"productId": material["id"], "qty": 4, "price": 20,
                           "receiptLineId": item["receiptLineId"]}],
            })
            assert draft["status"] == "DRAFT"
            assert _balance_qty(material["id"]) == _d(10), "草稿退货单不动物流"

            audited = await api.ok(
                "POST", f"/api/v1/purchase/returns/{draft['id']}/audit", json={})
            assert audited["status"] == "AUDITED"

            orders = _stock_orders("PURCHASE_RETURN", draft["id"])
            assert len(orders) == 1 and orders[0]["order_type"] == "OUT"
            assert orders[0]["status"] == "CONFIRMED"
            assert _balance_qty(material["id"]) == _d(6), "退货必须真的出库"

            payable = _invoices("PURCHASE_RETURN", draft["id"], "AP")
            assert len(payable) == 1
            assert _d(payable[0]["amount"]) == _d(-80), \
                "采购退货必须开负数应付来冲减对供应商的欠款"

            returnable = await api.ok(
                "GET", f"/api/v1/purchase/receipts/{receipt['id']}/returnable")
            assert _d(returnable["lines"][0]["returnedQty"]) == _d(4)
            assert _d(returnable["lines"][0]["returnableQty"]) == _d(6)

            # ---------- 超量退货：建单即被可退量校验拦下（BR-PUR-014） ----------
            # D-3 修复后与销售退货口径一致：建单时就回 40018，不再依赖出库时
            # 的负库存校验（40904）兜底——用户不该在审核环节才发现数量超了。
            await api.fail("POST", "/api/v1/purchase/returns", QTY_RULE, json={
                **common, "reason": "超量退货",
                "lines": [{"productId": material["id"], "qty": 7, "price": 20,
                           "receiptLineId": item["receiptLineId"]}],
            })
            assert _balance_qty(material["id"]) == _d(6), "被拒的退货不能动库存"

            # 草稿退货单依然可删，且删掉后不占可退量额度
            spare = await api.ok("POST", "/api/v1/purchase/returns", json={
                **common, "reason": "计划变更",
                "lines": [{"productId": material["id"], "qty": 2, "price": 20,
                           "receiptLineId": item["receiptLineId"]}],
            })
            await api.ok("DELETE", f"/api/v1/purchase/returns/{spare['id']}")
            returnable = await api.ok(
                "GET", f"/api/v1/purchase/receipts/{receipt['id']}/returnable")
            assert _d(returnable["lines"][0]["returnableQty"]) == _d(6), \
                "删掉的草稿退货单不能占额度"

            # ---------- 付款结清：200 原应付 ----------
            payment = await api.ok(
                "POST", "/api/v1/finance/settlements?direction=PAYMENT", json={
                    "partnerId": supplier["id"], "amount": 200, "method": "BANK",
                    "allocations": [{"invoiceId": ap[0]["id"], "amount": 200}],
                })
            await api.ok(
                "POST",
                f"/api/v1/finance/settlements/{payment['id']}/confirm?direction=PAYMENT",
                json={})
            assert (await api.ok(
                "GET", f"/api/v1/finance/invoices/{ap[0]['id']}?direction=AP")
            )["status"] == "SETTLED"
            assert _ledger_qty(material["id"]) == _balance_qty(material["id"])

    run(_case())


# ============================================= ③ 报工冲销：正负相抵、重复冲销拒绝
def test_chain_report_reverse_nets_to_zero() -> None:
    """冲销生成负数报工单：工序良品归零、工资相抵，同一张单不能冲两次。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=1, stock=200, steps=1)
            wo = await _work_order(api, ctx["finished"]["id"], qty=10)
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/plan", json={})
            await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})

            tasks = await f.list_tasks(api, wo["id"])
            task = tasks[0]
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE", "assigneeId": _emp()})
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
            report = await f.make_approved_report(api, task["id"], goodQty=10,
                                                  defectQty=0)
            gained = await api.ok("GET", f"/api/v1/work-orders/{wo['id']}/progress")
            assert _d(gained["goodQty"]) == _d(10)
            assert _d(gained["outputQty"]) == _d(10), "单工序 = 末道工序，产出即良品"

            # 冲销原因必填
            await api.fail("POST", f"/api/v1/work-reports/{report['id']}/reverse",
                           MISSING_PARAM, json={})

            # ---------- 冲销：生成负数报工单 ----------
            negative = await api.ok(
                "POST", f"/api/v1/work-reports/{report['id']}/reverse",
                json={"reason": "报工数量录错"})
            assert _d(negative["goodQty"]) == _d(-10), "冲销单必须是负数报工"
            assert negative["id"] != report["id"], "冲销是新增单据，不是改原单"

            row = tdb.fetch_one(
                "SELECT SUM(good_qty) AS good, SUM(wage_amount) AS wage "
                "FROM work_report WHERE task_id = ? AND is_deleted = 0",
                (task["id"],))
            assert _d(row["good"]) == _d(0), "同一工序的良品合计必须归零"
            assert _d(row["wage"]) == _d(0), "计件工资必须正负相抵"

            lost = await api.ok("GET", f"/api/v1/work-orders/{wo['id']}/progress")
            assert _d(lost["goodQty"]) == _d(0), "工单良品汇总必须回滚"
            assert _d(lost["outputQty"]) == _d(0)
            # 冲销单的审批状态是 NONE、原单是 REVERSED，两者都不计入统计口径
            assert lost["reportCount"] == 0, "冲销之后「计入统计的报工数」必须是 0" 

            # ---------- 不可重复冲销 ----------
            await api.fail("POST", f"/api/v1/work-reports/{report['id']}/reverse",
                           REPORT_ALREADY_REVERSED, json={"reason": "再冲一次"})
            await api.fail("POST", f"/api/v1/work-reports/{negative['id']}/reverse",
                           REPORT_ALREADY_REVERSED, json={"reason": "冲销单不可再冲"})
            count = tdb.scalar(
                "SELECT COUNT(*) FROM work_report WHERE task_id = ? AND is_deleted = 0",
                (task["id"],), 0)
            assert int(count) == 2, "两张单（正 + 负），不能多生成第三张"

    run(_case())


# ============================================ ④ 库存作废：台账冲回、批次回滚
def test_chain_stock_order_void_reverts_ledger_and_batch() -> None:
    """作废一张已确认入库单：余额、台账、批次三处同步回滚；草稿单不可作废。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await f.make_product(api, name=f"作废物料{f.uniq('M')}",
                                          category="MATERIAL")

            order = await f.make_stock_order(
                api, order_type="IN", confirm=True,
                lines=[{"productId": product["id"], "qty": 10, "price": 5,
                        "batchNo": f.uniq("B")}])
            assert order["status"] == "CONFIRMED"
            assert _balance_qty(product["id"]) == _d(10)
            assert _batch_qty(product["id"]) == _d(10)

            # 作废原因必填
            await api.fail("POST", f"/api/v1/stock/orders/{order['id']}/void",
                           MISSING_PARAM, json={})
            assert _balance_qty(product["id"]) == _d(10), "被拒的作废不能动库存"

            voided = await api.ok("POST", f"/api/v1/stock/orders/{order['id']}/void",
                                  json={"reason": "录错仓库"})
            assert voided["status"] == "VOID"
            assert _balance_qty(product["id"]) == _d(0)
            assert _batch_qty(product["id"]) == _d(0), "作废后批次量必须回滚"
            assert _ledger_qty(product["id"]) == _d(0), "台账必须冲回为 0"

            # 重复作废 / 作废草稿单
            await api.fail("POST", f"/api/v1/stock/orders/{order['id']}/void",
                           INVALID_STATE, json={"reason": "再来一次"})
            draft = await f.make_stock_order(
                api, order_type="IN", confirm=False,
                lines=[{"productId": product["id"], "qty": 3, "price": 5}])
            assert draft["status"] == "DRAFT"
            await api.fail("POST", f"/api/v1/stock/orders/{draft['id']}/void",
                           INVALID_STATE, json={"reason": "草稿不能作废"})
            assert _balance_qty(product["id"]) == _d(0)

    run(_case())


# ================================================= ⑤ 逆向链路的权限与租户隔离
def test_chain_reverse_paths_permission_and_tenant_isolation(second_tenant) -> None:
    """退货/作废/反核销都属于高权限动作；跨租户一律取不到别人的单据。"""

    async def _case() -> None:
        assert second_tenant["tenantId"] != 1
        async with make_client() as client:
            admin = await api_of(client)
            customer = await f.make_customer(admin, name=f"隔离客户{f.uniq('C')}")
            product = await f.make_product(admin, name=f"隔离物料{f.uniq('M')}")
            draft = await admin.ok("POST", "/api/v1/sales/returns", json={
                "customerId": customer["id"],
                "warehouseId": f.seed_id("warehouse", "WH01"),
                "lines": [{"productId": product["id"], "qty": 1, "price": 10}],
            })

            # 工人（R3）没有任何销售/库存写权限
            worker = await api_by_role(client, "R3")
            await worker.fail("POST", "/api/v1/sales/returns", FORBIDDEN_PERMISSION,
                              json={"customerId": customer["id"],
                                    "warehouseId": f.seed_id("warehouse", "WH01"),
                                    "lines": [{"productId": product["id"],
                                               "qty": 1, "price": 10}]})
            await worker.fail("GET", "/api/v1/sales/returns", FORBIDDEN_PERMISSION)

            # 仓管员（R4）有 sales:return，可以看也可以建
            keeper = await api_by_role(client, "R4")
            listed = await keeper.ok("GET", "/api/v1/sales/returns?pageSize=5")
            assert "list" in listed and "total" in listed

            # 第二租户：同 id 取不到
            other = await api_second_tenant(client)
            await other.fail_any("GET", f"/api/v1/sales/returns/{draft['id']}",
                                 NOT_FOUND, FORBIDDEN_PERMISSION)

    run(_case())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
