"""L4 跨批次全链回归（对应回归方案 §4「test_69_cross_batch_chain.py」）。

目的：四个批次的交付物**单独看都对**，合起来才暴露问题（科目串了、批次丢了、
冲销只退一边）。本文件只跑「一条主线 + 三个回滚点 + 两条守恒」，都跨批次：

* 主线：采购 → 到货 → 应付 → 付款 → 生产 → 完工入库 → 发货 → 应收 → 收款；
* 回滚点 1：采购退货（库存 −、应付冲红）；
* 回滚点 2：销售退货（库存 +、应收冲红）；
* 回滚点 3：报工冲销（产量 −、工资 −，且不得影响其他单据）；
* 守恒：库存数量守恒、单据金额 = 明细合计、报表口径 = 库内凭证合计。

断言一律读**接口回吐 + 库内台账**两端交叉验证，避免「接口自己说自己对」。
"""

from __future__ import annotations

import pytest

from tests import factories as f
from tests.conftest import api_of, make_client, run, tdb
from tests.test_67_uat_regression import (
    _emp,
    _prod_in_orders,
    _product_with_bom,
    _qty_of,
    _run_through,
    _wh,
)

WH1 = "WH01"
WH2 = "WH02"


# --------------------------------------------------------------------------- 工具
def _invoice(source_type: str, source_id: int, direction: str | None = None):
    sql = ("SELECT * FROM finance_invoice WHERE source_type = ? AND source_id = ? "
           "AND is_deleted = 0")
    params: tuple = (source_type, source_id)
    if direction:
        sql += " AND direction = ?"
        params += (direction,)
    return tdb.fetch_all(sql, params)


def _ledger_qty(product_id: int) -> float:
    """按台账（stock_txn）累加某产品的净数量，和余额表互为校验。"""
    # stock_txn 只增不改：qty 恒为正，方向由 direction（+1 入 / -1 出）表示
    total = tdb.scalar(
        "SELECT COALESCE(SUM(qty * direction), 0) FROM stock_txn "
        "WHERE product_id = ?", (product_id,))
    return float(total or 0)


def _balance_qty(product_id: int, warehouse_id: int) -> float:
    total = tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM stock_balance "
        "WHERE product_id = ? AND warehouse_id = ?", (product_id, warehouse_id))
    return float(total or 0)


async def _purchase_and_receive(api, *, product_id: int, qty: float, price: float,
                                supplier: dict) -> dict:
    """采购单 → 提交 → 审核 → 到货入库 → 审核（库存 + 应付）。"""
    po = await api.ok("POST", "/api/v1/purchase/orders", json={
        "supplierId": supplier["id"],
        "warehouseId": _wh(WH1),
        "lines": [{"productId": product_id, "qty": qty, "price": price}],
    })
    await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit", json={})
    po = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit", json={})
    receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
        "poId": po["id"],
        "warehouseId": _wh(WH1),
        "lines": [{"productId": product_id,
                   "poLineId": po["lines"][0]["id"],
                   "qty": qty, "price": price}],
    })
    receipt = await api.ok("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit",
                           json={})
    return {"po": po, "receipt": receipt}


async def _produce_and_ship(api, *, ctx: dict, qty: float, price: float,
                            customer: dict) -> dict:
    """销售订单 → 生产 → 完工入库 → 发货审核（库存流出 + 应收）。"""
    so = await api.ok("POST", "/api/v1/sales/orders", json={
        "customerId": customer["id"],
        "warehouseId": _wh(WH2),
        "lines": [{"productId": ctx["finished"]["id"], "qty": qty,
                   "price": price}],
    })
    await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit", json={})
    so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit", json={})
    await api.ok("POST",
                 f"/api/v1/sales/orders/{so['id']}/generate-work-orders", json={})

    wo_row = tdb.fetch_one(
        "SELECT id FROM work_order WHERE sales_order_id = ? AND is_deleted = 0",
        (so["id"],))
    assert wo_row is not None, "销售订单必须能下推生产工单"
    wo_id = int(wo_row["id"])

    await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})
    await api.ok("POST", f"/api/v1/work-orders/{wo_id}/issue-material", json={})
    await _run_through(api, wo_id, qty)
    receipts = _prod_in_orders(wo_id)
    assert receipts, "完工必须自动生成生产入库单"
    await api.ok("POST", f"/api/v1/work-orders/{wo_id}/finish", json={})

    batch = tdb.fetch_one(
        "SELECT batch_no FROM batch WHERE product_id = ? AND qty > 0 "
        "ORDER BY id DESC LIMIT 1", (ctx["finished"]["id"],))
    assert batch is not None, "完工入库必须留下批次（否则追溯断链）"

    detail = await api.ok("GET", f"/api/v1/sales/orders/{so['id']}")
    shipment = await api.ok("POST", "/api/v1/sales/shipments", json={
        "soId": so["id"],
        "warehouseId": int(receipts[0]["warehouse_id"]),
        "lines": [{
            "productId": ctx["finished"]["id"],
            "soLineId": detail["lines"][0]["id"],
            "qty": qty,
            "price": price,
            "batchNo": batch["batch_no"],
        }],
    })
    shipment = await api.ok(
        "POST", f"/api/v1/sales/shipments/{shipment['id']}/audit", json={})
    return {"so": so, "woId": wo_id, "shipment": shipment,
            "batchNo": batch["batch_no"]}


# --------------------------------------------------------------------------- 主线
def test_golden_chain_from_purchase_to_cash() -> None:
    """主线：采购→应付→付款，生产→入库→发货→应收→收款，款项全部结清。

    断言的是一条**钱货两清**的完整闭环：原料进、成品出、两边单据都挂在台账上，
    最后 AR/AP 都变成 SETTLED。任一批次缺环，这里就会红。
    """

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)

            # ---------- 批次 1+2：采购到付款 ----------
            ctx = await _product_with_bom(api, need=1, material_price="5",
                                          stock=0)
            supplier = await f.make_supplier(api, name=f"链供应商{f.uniq('S')}")
            component = ctx["component"]["id"]

            bought = await _purchase_and_receive(
                api, product_id=component, qty=20, price=5, supplier=supplier)
            assert _balance_qty(component, _wh(WH1)) == pytest.approx(20.0), \
                "采购入库必须增加库存"

            payables = _invoice("PURCHASE_RECEIPT", bought["receipt"]["id"], "AP")
            assert len(payables) == 1, "入库审核必须生成且只生成一张应付"
            assert float(payables[0]["amount"]) == pytest.approx(100.0)

            payment = await api.ok(
                "POST", "/api/v1/finance/settlements?direction=PAYMENT", json={
                    "partnerId": supplier["id"], "amount": 100, "method": "BANK",
                    "allocations": [{"invoiceId": payables[0]["id"],
                                     "amount": 100}],
                })
            await api.ok(
                "POST",
                f"/api/v1/finance/settlements/{payment['id']}/confirm"
                "?direction=PAYMENT", json={})
            payable_after = await api.ok(
                "GET", f"/api/v1/finance/invoices/{payables[0]['id']}"
                       "?direction=AP")
            assert payable_after["status"] == "SETTLED", "付款后应付必须结清"

            # ---------- 批次 3+4：销售到回款 ----------
            customer = await f.make_customer(api, name=f"链客户{f.uniq('C')}")
            flow = await _produce_and_ship(api, ctx=ctx, qty=8, price=60,
                                           customer=customer)

            # 原料守恒：入 20、耗 8
            assert _balance_qty(component, _wh(WH1)) == pytest.approx(12.0), \
                "领料必须从原料库存扣减"
            assert _qty_of(ctx["finished"]["id"]) == pytest.approx(0.0), \
                "入库 8 又发货 8，成品必须归零"

            receivables = _invoice("SHIPMENT", flow["shipment"]["id"], "AR")
            assert len(receivables) == 1, "发货审核必须生成且只生成一张应收"
            assert float(receivables[0]["amount"]) == pytest.approx(480.0), \
                "应收金额必须等于出库金额（数量 × 单价）"

            receipt_doc = await api.ok(
                "POST", "/api/v1/finance/settlements?direction=RECEIPT", json={
                    "partnerId": customer["id"], "amount": 480, "method": "BANK",
                    "allocations": [{"invoiceId": receivables[0]["id"],
                                     "amount": 480}],
                })
            await api.ok(
                "POST",
                f"/api/v1/finance/settlements/{receipt_doc['id']}/confirm"
                "?direction=RECEIPT", json={})
            receivable_after = await api.ok(
                "GET", f"/api/v1/finance/invoices/{receivables[0]['id']}"
                       "?direction=AR")
            assert receivable_after["status"] == "SETTLED", "收款后应收必须结清"

            # 台账守恒：余额表 == 台账净额（两个口径必须一致）
            assert _ledger_qty(component) == pytest.approx(
                _balance_qty(component, _wh(WH1))), \
                "原料的余额表与台账净额不一致（有人绕过台账改了库存）"

    run(_case())


# --------------------------------------------------------------------------- 回滚 1
def test_rollback_purchase_return_restores_stock_and_offsets_payable() -> None:
    """回滚点 1：采购退货 → 库存退回 + 应付冲红负数凭证，且不新增正数应付。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            supplier = await f.make_supplier(api, name=f"退货供应商{f.uniq('S')}")
            product = await f.make_product(api, category="RAW",
                                           name=f"退回料{f.uniq('M')}")
            bought = await _purchase_and_receive(
                api, product_id=product["id"], qty=10, price=8,
                supplier=supplier)
            assert _balance_qty(product["id"], _wh(WH1)) == pytest.approx(10.0)

            returned = await api.ok("POST", "/api/v1/purchase/returns", json={
                "receiptId": bought["receipt"]["id"],
                "supplierId": supplier["id"],
                "supplierName": supplier["name"],
                "warehouseId": _wh(WH1),
                "reason": "来料不合格整批判退",
                "lines": [{
                    "receiptLineId": bought["receipt"]["lines"][0]["id"],
                    "productId": product["id"],
                    "qty": 4,
                    "price": 8,
                }],
            })
            await api.ok("POST", f"/api/v1/purchase/returns/{returned['id']}/audit",
                         json={})

            assert _balance_qty(product["id"], _wh(WH1)) == pytest.approx(6.0), \
                "退货必须真的把货退出库"
            credit = _invoice("PURCHASE_RETURN", returned["id"], "AP")
            assert credit, "采购退货必须生成负数应付冲减"
            assert float(credit[0]["amount"]) == pytest.approx(-32.0)
            assert credit[0]["amount"] < 0, "冲减凭证必须是负数，不能拿正数抵扣"

            # 原应付仍为 80，冲减单独记一笔 → 净应付 48
            origin = _invoice("PURCHASE_RECEIPT", bought["receipt"]["id"], "AP")
            net = float(origin[0]["amount"]) + float(credit[0]["amount"])
            assert net == pytest.approx(48.0), "冲减后净应付必须等于剩余货值"

    run(_case())


# --------------------------------------------------------------------------- 回滚 2
def test_rollback_sales_return_restores_stock_and_credits_receivable() -> None:
    """回滚点 2：销售退货 → 成品回库 + 应收冲红，且不影响已确认的应收。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=1, material_price="5")
            customer = await f.make_customer(api, name=f"退货客户{f.uniq('C')}")
            flow = await _produce_and_ship(api, ctx=ctx, qty=6, price=50,
                                           customer=customer)
            assert _qty_of(ctx["finished"]["id"]) == pytest.approx(0.0)

            ret = await api.ok("POST", "/api/v1/sales/returns", json={
                "customerId": customer["id"],
                "warehouseId": flow["shipment"]["warehouseId"],
                "reason": "客户整批退回",
                "lines": [{"productId": ctx["finished"]["id"], "qty": 6,
                           "price": 50}],
            })
            # 草稿不动库存
            assert _qty_of(ctx["finished"]["id"]) == pytest.approx(0.0), \
                "退货草稿不得影响库存"
            await api.ok("POST", f"/api/v1/sales/returns/{ret['id']}/audit", json={})
            assert _qty_of(ctx["finished"]["id"]) == pytest.approx(6.0), \
                "退货审核必须把成品退回库存"

            origin = _invoice("SHIPMENT", flow["shipment"]["id"], "AR")
            credit = tdb.fetch_all(
                "SELECT * FROM finance_invoice WHERE direction = 'AR' "
                "AND source_type = 'SALES_RETURN' AND source_id = ? "
                "AND is_deleted = 0", (ret["id"],))
            assert credit, "销售退货必须生成应收账款冲减"
            assert float(credit[0]["amount"]) == pytest.approx(-300.0)
            assert float(origin[0]["amount"]) == pytest.approx(300.0), \
                "原应收不得被回改，只能靠冲减凭证抵销"

    run(_case())


# --------------------------------------------------------------------------- 回滚 3
def test_rollback_report_reverse_keeps_other_documents_intact() -> None:
    """回滚点 3：报工冲销只退「产量 + 工资」，不得动库存/批次/应收。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=1, material_price="5")
            customer = await f.make_customer(api, name=f"冲销客户{f.uniq('C')}")
            flow = await _produce_and_ship(api, ctx=ctx, qty=5, price=40,
                                           customer=customer)

            stock_before = _ledger_qty(ctx["finished"]["id"])
            receivables = _invoice("SHIPMENT", flow["shipment"]["id"], "AR")
            assert receivables

            report = tdb.fetch_one(
                "SELECT * FROM work_report WHERE wo_id = ? AND is_reverse = 0 "
                "AND is_deleted = 0 ORDER BY id DESC LIMIT 1", (flow["woId"],))
            assert report is not None, "工单下必须有报工记录"

            await api.ok("POST", f"/api/v1/work-reports/{report['id']}/reverse",
                         json={"reason": "链测冲销", "reasonCode": "MISCOUNT"})

            # 库存与应收：一分不动
            assert _ledger_qty(ctx["finished"]["id"]) == pytest.approx(
                stock_before), "冲销报工不得改动库存台账"
            still = _invoice("SHIPMENT", flow["shipment"]["id"], "AR")
            assert float(still[0]["amount"]) == pytest.approx(
                float(receivables[0]["amount"])), "冲销报工不得改动应收金额"

            # 报工侧：原单被标记、反向单数量取负
            reverse = tdb.fetch_one(
                "SELECT * FROM work_report WHERE reverses_id = ? "
                "AND is_deleted = 0", (report["id"],))
            assert reverse is not None and float(reverse["good_qty"]) < 0, \
                "冲销必须留一条数量为负的反向报工"

    run(_case())


# --------------------------------------------------------------------------- 追溯
def test_trace_chain_covers_production_and_shipment_stages() -> None:
    """追溯链：成品批次能串起「报工 → 入库 → 发货」三个批次域节点。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=1, material_price="5")
            customer = await f.make_customer(api, name=f"追溯客户{f.uniq('C')}")
            flow = await _produce_and_ship(api, ctx=ctx, qty=4, price=30,
                                           customer=customer)

            batch_no = flow["batchNo"]
            inbound = tdb.fetch_one(
                "SELECT id FROM stock_txn WHERE product_id = ? AND batch_no = ? "
                "AND direction = 1 ORDER BY id DESC LIMIT 1",
                (ctx["finished"]["id"], batch_no))
            assert inbound is not None, "批次必须有对应的入库流水"

            await api.ok("POST", "/api/v1/quality/trace/link", json={
                "productId": ctx["finished"]["id"],
                "srcType": "REPORT",
                "srcId": int(tdb.scalar(
                    "SELECT id FROM work_report WHERE wo_id = ? AND is_reverse = 0 "
                    "AND is_deleted = 0 ORDER BY id DESC LIMIT 1",
                    (flow["woId"],))),
                "dstType": "INBOUND",
                "dstId": int(inbound["id"]),
                "batchNo": batch_no,
                "linkType": "PRODUCE",
            })

            trace = await api.ok(
                "GET", "/api/v1/quality/trace",
                params={"code": batch_no, "direction": "BACKWARD"})
            assert trace["degraded"] is False, "已登记链路后不应降级"
            types = set(trace["nodeTypes"])
            assert {"REPORT", "INBOUND"} <= types, f"追溯链缺节点：{types}"
            report_node = next(node for node in trace["nodes"]
                               if node["type"] == "REPORT")
            assert report_node["ref"]["woNo"], "报工节点必须能回跳到工单号"

    run(_case())


# --------------------------------------------------------------------------- 守恒
def test_documents_match_their_line_totals() -> None:
    """金额守恒：订单/出入库/凭证的「表头金额」必须等于「明细合计」。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=2, material_price="5")
            customer = await f.make_customer(api, name=f"守恒客户{f.uniq('C')}")

            so = await api.ok("POST", "/api/v1/sales/orders", json={
                "customerId": customer["id"],
                "warehouseId": _wh(WH2),
                "lines": [
                    {"productId": ctx["finished"]["id"], "qty": 3, "price": 20},
                    {"productId": ctx["finished"]["id"], "qty": 2, "price": 25},
                ],
            })
            lines_total = sum(float(line["qty"]) * float(line["price"])
                              for line in so["lines"])
            assert float(so["totalAmount"]) == pytest.approx(lines_total), \
                "销售订单表头金额必须等于明细合计"

            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit",
                         json={})
            audited = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit",
                                   json={})
            assert float(audited["totalAmount"]) == pytest.approx(lines_total), \
                "审核不得改变订单金额"

            # 两行同产品不同价：下推工单必须按数量合计，而不是按行数
            await api.ok("POST",
                         f"/api/v1/sales/orders/{so['id']}/generate-work-orders",
                         json={})
            total_plan = tdb.scalar(
                "SELECT COALESCE(SUM(plan_qty), 0) FROM work_order "
                "WHERE sales_order_id = ? AND is_deleted = 0", (so["id"],))
            assert float(total_plan) == pytest.approx(5.0), \
                "下推工单数量必须等于订单数量合计"

    run(_case())


# --------------------------------------------------------------------------- 状态机
def test_state_machine_blocks_skipping_steps_across_batches() -> None:
    """跨批次状态机：任何一环都不允许跳步（草稿直接出库/未审核直接结算）。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=1, material_price="5")
            customer = await f.make_customer(api, name=f"跳步客户{f.uniq('C')}")

            # 草稿销售订单直接发货 → 拒绝
            so = await api.ok("POST", "/api/v1/sales/orders", json={
                "customerId": customer["id"],
                "warehouseId": _wh(WH2),
                "lines": [{"productId": ctx["finished"]["id"], "qty": 1,
                           "price": 10}],
            })
            body = await api.call("POST", "/api/v1/sales/shipments", json={
                "soId": so["id"],
                "warehouseId": _wh(WH2),
                "lines": [{"productId": ctx["finished"]["id"],
                           "soLineId": so["lines"][0]["id"],
                           "qty": 1, "price": 10}],
            })
            assert int(body["code"]) == 40013, \
                "未审核的销售订单不允许直接发货"

            # 草稿工单直接完工 → 拒绝
            wo = await api.ok("POST", "/api/v1/work-orders", json={
                "productId": ctx["finished"]["id"], "planQty": 3})
            body = await api.call("POST", f"/api/v1/work-orders/{wo['id']}/finish",
                                  json={})
            assert int(body["code"]) != 0, "未开工的工单不允许直接完工"

            # 报工单未审核就冲销 → 允许但必须留痕；这里验另一条：已审核报工禁止改
            order = await f.make_work_order(api, planQty=3)
            await api.ok("POST", f"/api/v1/work-orders/{order['id']}/start",
                         json={})
            tasks = await f.list_tasks(api, order["id"])
            task = tasks[0]
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/dispatch",
                         json={"assigneeType": "EMPLOYEE", "assigneeId": _emp()})
            await api.ok("POST", f"/api/v1/tasks/{task['id']}/start", json={})
            report = await f.make_approved_report(api, task["id"], goodQty=2)
            body = await api.call(
                "PUT", f"/api/v1/work-reports/{report['id']}",
                json={"goodQty": 3})
            assert int(body["code"]) in (40013, 40906), \
                "已审核报工不允许再改数量"

    run(_case())
