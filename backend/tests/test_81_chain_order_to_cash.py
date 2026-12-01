"""L4 全链路用例（二）：订单到回款 O2C（Order to Cash）。

本文件是 `docs/20_全链路业务测试技术方案.md` §4 中 **链路 2** 的可执行版本。

验的是「一张客户订单，能不能一路走到钱到账」：

    销售订单（草稿）──► 提交 ──► 审核 ──► 信用校验
        │
        ├─► 下推生产工单 ──► 开工 ──► 逐序报工 ──► 末道自动入库（成品批次）
        │
        └─► 发货单 ──► 审核出库 ──► 应收凭证 ──► 收款核销 ──► 结清

三条纪律（同 `test_80`）：

1. **断言读两端**：接口回吐 + `stock_txn` / `stock_balance` / `finance_invoice`
   库内事实，两边必须同时成立；
2. **业务结论优先**：不断言「接口返回 200」，只断言「数量对得上、金额对得上、
   状态衔接得上」；
3. **不回滚断言**：进度回写、批次生成、信用拦截这些容易被悄悄跳过的副作用，
   都写成硬断言。

错误码口径：``INVALID_STATE=40013``、``RULE_VIOLATION=40014``、
``REPORT_QTY_EXCEEDED=40905``、``FORBIDDEN_PERMISSION=40302``。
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
    _product_with_bom,
    _qty_of,
    _run_through,
    _warehouse_with_stock,
    _work_order,
)

# --------------------------------------------------------------------------- 错误码
INVALID_STATE = 40013
RULE_VIOLATION = 40014
VALIDATION = 40001
NOT_FOUND = 40401
FORBIDDEN_PERMISSION = 40302
REPORT_QTY_EXCEEDED = 40905


# --------------------------------------------------------------------------- 工具
def _d(value: Any) -> Decimal:
    return Decimal(str(value or 0))


def _ar_invoices(shipment_id: int) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM finance_invoice WHERE source_type = 'SHIPMENT' "
        "AND source_id = ? AND direction = 'AR' AND is_deleted = 0 ORDER BY id",
        (shipment_id,))


def _balance_qty(product_id: int, warehouse_id: int) -> Decimal:
    return _d(tdb.scalar(
        "SELECT COALESCE(SUM(qty), 0) FROM stock_balance "
        "WHERE product_id = ? AND warehouse_id = ?", (product_id, warehouse_id), 0))


def _ledger_qty(product_id: int) -> Decimal:
    return _d(tdb.scalar(
        "SELECT COALESCE(SUM(qty * direction), 0) FROM stock_txn WHERE product_id = ?",
        (product_id,), 0))


async def _so_draft(api, *, customer_id: int, product_id: int, qty: float,
                    price: float, warehouse_id: int) -> dict[str, Any]:
    return await api.ok("POST", "/api/v1/sales/orders", json={
        "customerId": customer_id,
        "warehouseId": warehouse_id,
        "lines": [{"productId": product_id, "qty": qty, "price": price}],
    })


async def _so_audited(api, *, customer_id: int, product_id: int, qty: float,
                      price: float, warehouse_id: int) -> dict[str, Any]:
    so = await _so_draft(api, customer_id=customer_id, product_id=product_id,
                         qty=qty, price=price, warehouse_id=warehouse_id)
    assert so["status"] == "DRAFT"
    await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit", json={})
    audited = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit", json={})
    assert audited["status"] == "AUDITED"
    return audited


async def _ship(api, *, so: dict[str, Any], product_id: int, qty: float,
                price: float, warehouse_id: int,
                batch_no: str | None = None) -> dict[str, Any]:
    """创建发货单并审核出库。

    ``batch_no``：批次追踪产品的库存余额是按批号分行的，不传批号时
    校验会去找「无批号」那一行（qty=0）而报「可用库存不足」，
    因此按批出货必须显式带上批号。
    """
    shipment = await api.ok("POST", "/api/v1/sales/shipments", json={
        "soId": so["id"],
        "warehouseId": warehouse_id,
        "lines": [{
            "productId": product_id,
            "soLineId": so["lines"][0]["id"],
            "qty": qty,
            "price": price,
            "batchNo": batch_no,
        }],
    })
    assert shipment["status"] == "DRAFT"
    return await api.ok("POST", f"/api/v1/sales/shipments/{shipment['id']}/audit",
                        json={})


async def _produce(api, *, product_id: int, qty: float) -> tuple[dict, Any]:
    """建工单 → 开工 → 逐序报工 → 完工，返回 (工单, 完工明细)。"""
    wo = await _work_order(api, product_id, qty=qty)
    await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/start", json={})
    await _run_through(api, wo["id"], qty)
    finished = await api.ok("POST", f"/api/v1/work-orders/{wo['id']}/finish", json={})
    return wo, finished


# ============================================================ 主链
def test_chain_o2c_from_sales_order_to_settled_receivable() -> None:
    """主链：订单 → 下推生产 → 完工入库 → 发货出库 → 应收 → 收款结清。"""
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            ctx = await _product_with_bom(api, need=1, material_price="5")
            customer = await f.make_customer(api, name=f"O2C客户{f.uniq('C')}")
            finished = ctx["finished"]["id"]
            component = ctx["component"]["id"]

            stock_before = _d(_qty_of(component))
            assert stock_before > 0, "原料必须先备货，否则领料会失败"

            # ---------- ① 建单：草稿态不允许下推、不允许发货 ----------
            warehouse_id = f.seed_id("warehouse", "WH02")
            so = await _so_draft(api, customer_id=customer["id"],
                                 product_id=finished, qty=10, price=80,
                                 warehouse_id=warehouse_id)
            assert so["status"] == "DRAFT"
            assert _d(so["totalAmount"]) == _d(800), "订单金额 = 10 × 80"
            assert _d(so["lines"][0]["remainQty"]) == _d(10)

            # 下推生产是「批量安排」语义：不合规的行会被吞进 skipped 而不是报错，
            # 所以必须显式断言 created/skipped，否则 200 会伪装成功。
            draft_push = await api.ok(
                "POST", f"/api/v1/sales/orders/{so['id']}/generate-work-orders",
                json={})
            assert draft_push["created"] == 0, "草稿订单不得生成工单"
            assert draft_push["skipped"] == 1
            assert "已审核" in draft_push["skippedDetail"][0]["reason"]
            await api.fail("POST", "/api/v1/sales/shipments", INVALID_STATE, json={
                "soId": so["id"], "warehouseId": warehouse_id,
                "lines": [{"productId": finished, "qty": 1, "price": 80}],
            })

            # ---------- ② 提交 + 审核 ----------
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit", json={})
            so = await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit", json={})
            assert so["status"] == "AUDITED"

            credit = await api.ok("GET", f"/api/v1/sales/orders/{so['id']}/credit")
            assert credit is not None, "审核后必须能查信用占用（额度控制的下游依赖）"

            # ---------- ③ 下推生产：一张订单行 = 一张工单 ----------
            arr = await api.ok(
                "POST", f"/api/v1/sales/orders/{so['id']}/generate-work-orders",
                json={})
            assert arr["skipped"] == 0, f"下推不应被跳过：{arr.get('skippedDetail')}"
            assert arr["created"] == 1
            # 端点返回的是批量汇总（created/skipped），工单主键要从库里按订单回查
            wo_row = tdb.fetch_one(
                "SELECT id FROM work_order WHERE sales_order_id = ?",
                (so["id"],))
            assert wo_row is not None, "下推后必须存在回指该订单的工单"
            wo_id = wo_row["id"]
            wo = await api.ok("GET", f"/api/v1/work-orders/{wo_id}")
            assert _d(wo["planQty"]) == _d(10), "工单数量必须等于订单剩余量"
            assert wo["salesOrderId"] == so["id"], "工单必须回指销售订单（履约追溯）"

            # 重复下推：应被识别为「已全部安排生产」而不是重复投产
            again = await api.ok(
                "POST", f"/api/v1/sales/orders/{so['id']}/generate-work-orders",
                json={})
            assert again["created"] == 0, "重复下推不能生成第二张工单"

            # ---------- ④ 生产完工：领料 → 报工 → 完工入库 ----------
            await api.ok("POST", f"/api/v1/work-orders/{wo_id}/start", json={})
            # 领料是独立动作（不传 lines = 一次领齐待领量），必须真的扣原料库存
            issue = await api.ok(
                "POST", f"/api/v1/work-orders/{wo_id}/issue-material", json={})
            assert issue["orderType"] == "OUT" and issue["bizType"] == "WO_ISSUE"
            assert issue["status"] == "CONFIRMED", "领料单必须直接确认出库"
            await _run_through(api, wo_id, 10)
            wo = await api.ok("POST", f"/api/v1/work-orders/{wo_id}/finish", json={})
            assert wo["status"] in ("FINISHED", "RECEIVED")

            assert _qty_of(finished) == _d(10), "完工后成品库存必须等于产出数量"
            batches = tdb.fetch_all(
                "SELECT * FROM batch WHERE product_id = ? AND qty > 0",
                (finished,))
            assert batches, "完工入库必须生成成品批次，否则发货无法追溯"
            assert sum(_d(row["qty"]) for row in batches) == _d(10)
            assert _qty_of(component) == stock_before - _d(10), \
                "领料必须按 BOM 扣减原料（1:1 用量）"

            # ---------- ⑤ 发货出库 ----------
            ship_warehouse = _warehouse_with_stock(finished)
            lot_no = batches[0]["batch_no"]
            shipment = await _ship(api, so=so, product_id=finished, qty=10,
                                   price=80, warehouse_id=ship_warehouse,
                                   batch_no=lot_no)
            assert shipment["status"] == "AUDITED"
            assert _qty_of(finished) == _d(0), "发 10 出 10，成品必须归零"

            so = await api.ok("GET", f"/api/v1/sales/orders/{so['id']}")
            assert so["status"] == "CLOSED", "全部发货后销售订单必须自动关闭"
            assert _d(so["shippedQty"]) == _d(10)
            assert await api.ok(
                "GET", f"/api/v1/sales/orders/{so['id']}/remaining") == [], \
                "全部发货后不应再有可发明细"

            # ---------- ⑥ 应收凭证 ----------
            receivables = _ar_invoices(shipment["id"])
            assert len(receivables) == 1, "发货审核必须生成且只生成一张应收"
            assert _d(receivables[0]["amount"]) == _d(800), "应收 = 10 × 80"
            assert _d(receivables[0]["amount"]) == _d(shipment["totalAmount"]), \
                "应收金额必须等于发货单金额"
            assert receivables[0]["partner_id"] == customer["id"], \
                "应收的往来单位必须是下单客户"

            # ---------- ⑦ 收款核销 ----------
            receipt_doc = await api.ok(
                "POST", "/api/v1/finance/settlements?direction=RECEIPT", json={
                    "partnerId": customer["id"], "amount": 800, "method": "BANK",
                    "allocations": [{"invoiceId": receivables[0]["id"],
                                     "amount": 800}],
                })
            await api.ok(
                "POST",
                f"/api/v1/finance/settlements/{receipt_doc['id']}/confirm"
                "?direction=RECEIPT", json={})
            ar = await api.ok(
                "GET", f"/api/v1/finance/invoices/{receivables[0]['id']}"
                       "?direction=AR")
            assert ar["status"] == "SETTLED", "足额收款后应收必须结清"

            # ---------- ⑧ 守恒：余额表 == 台账 ----------
            assert _ledger_qty(finished) == _balance_qty(finished, ship_warehouse), \
                "成品余额表与台账净额不一致"
            assert _ledger_qty(component) == _qty_of(component), \
                "原料台账净额必须等于库存结存"

    run(_case())


# ============================================================ 分批发货
def test_chain_o2c_partial_shipment_keeps_order_open() -> None:
    """分批发货：状态必须是「部分执行」，剩余量与应收都按批次推进。"""
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await f.make_product(api, category="FINISHED",
                                           name=f"分批成品{f.uniq('C')}")
            warehouse_id = f.seed_id("warehouse", "WH01")
            await f.make_stock_order(
                api, order_type="IN", confirm=True, warehouse_id=warehouse_id,
                lines=[{"productId": product["id"], "qty": 100, "price": 3}])
            customer = await f.make_customer(api, name=f"分批客户{f.uniq('C')}")

            so = await _so_audited(api, customer_id=customer["id"],
                                   product_id=product["id"], qty=10, price=50,
                                   warehouse_id=warehouse_id)

            # 第一批 4 件
            ship1 = await _ship(api, so=so, product_id=product["id"], qty=4,
                                price=50, warehouse_id=warehouse_id)
            so_now = await api.ok("GET", f"/api/v1/sales/orders/{so['id']}")
            assert so_now["status"] == "PARTIALLY_EXECUTED", \
                "部分发货后订单必须保持打开"
            assert _d(so_now["shippedQty"]) == _d(4)
            assert _d(so_now["lines"][0]["remainQty"]) == _d(6)
            assert so_now["lines"][0]["status"] == "PARTIAL"
            open_lines = await api.ok(
                "GET", f"/api/v1/sales/orders/{so['id']}/remaining")
            assert len(open_lines) == 1 and _d(open_lines[0]["qty"]) == _d(6), \
                "可发明细必须只剩 6 件"

            # 超发：再发 20 件（剩余只有 6）必须被拦
            await api.fail("POST", "/api/v1/sales/shipments", REPORT_QTY_EXCEEDED, json={
                "soId": so["id"], "warehouseId": warehouse_id,
                "lines": [{"productId": product["id"],
                           "soLineId": so["lines"][0]["id"],
                           "qty": 20, "price": 50}],
            })

            # 第二批 6 件，订单关闭
            ship2 = await _ship(api, so=so, product_id=product["id"], qty=6,
                                price=50, warehouse_id=warehouse_id)
            so_now = await api.ok("GET", f"/api/v1/sales/orders/{so['id']}")
            assert so_now["status"] == "CLOSED"
            assert _d(so_now["lines"][0]["remainQty"]) == _d(0)

            assert _qty_of(product["id"]) == _d(90), \
                "两批发货共 10 件，库存 100 → 90"

            amounts = [_d(row["amount"])
                       for row in (_ar_invoices(ship1["id"]) + _ar_invoices(ship2["id"]))]
            assert amounts == [_d(200), _d(300)], "两批应收分别按批次金额入账"
            assert sum(amounts, Decimal("0")) == _d(so["totalAmount"]), \
                "分批应收合计必须等于订单金额"

            summary = await api.ok("GET", "/api/v1/sales/fulfillment/summary")
            assert isinstance(summary["pendingQty"], (int, float))

    run(_case())


# ============================================================ 越权与隔离
def test_chain_o2c_permission_and_tenant_isolation(second_tenant: dict[str, Any]) -> None:
    """销售链的权限边界与租户隔离。"""
    assert second_tenant["tenantId"] != 1

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            product = await f.make_product(api=admin, category="FINISHED",
                                           name=f"隔离成品{f.uniq('C')}")
            customer = await f.make_customer(admin, name=f"隔离客户{f.uniq('C')}")
            warehouse_id = f.seed_id("warehouse", "WH01")
            so = await _so_audited(admin, customer_id=customer["id"],
                                   product_id=product["id"], qty=5, price=10,
                                   warehouse_id=warehouse_id)

            worker = await api_by_role(client, "R3")
            await worker.fail("GET", "/api/v1/sales/orders", FORBIDDEN_PERMISSION)
            await worker.fail("POST", "/api/v1/sales/orders", FORBIDDEN_PERMISSION,
                              json={"customerId": customer["id"], "lines": [
                                  {"productId": product["id"], "qty": 1, "price": 1}]})

            # 仓管员有 sales:view/ship
            keeper = await api_by_role(client, "R4")
            seen = await keeper.ok("GET", f"/api/v1/sales/orders/{so['id']}")
            assert seen["soNo"] == so["soNo"]

            other = await api_second_tenant(client)
            body = await other.fail_any("GET", f"/api/v1/sales/orders/{so['id']}",
                                        NOT_FOUND, FORBIDDEN_PERMISSION)
            assert int(body["code"]) in (NOT_FOUND, FORBIDDEN_PERMISSION)

    run(_case())


# ============================================================ 取消与回滚
def test_chain_o2c_cancel_rules_follow_shipment_state() -> None:
    """仅「未发货」的订单可取消；已发货必须走退货而不是取消。"""
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            product = await f.make_product(api, category="FINISHED",
                                           name=f"取消成品{f.uniq('C')}")
            warehouse_id = f.seed_id("warehouse", "WH01")
            customer = await f.make_customer(api, name=f"取消客户{f.uniq('C')}")

            # ① 草稿单可直接删除
            draft = await _so_draft(api, customer_id=customer["id"],
                                    product_id=product["id"], qty=2, price=10,
                                    warehouse_id=warehouse_id)
            await api.ok("DELETE", f"/api/v1/sales/orders/{draft['id']}")

            # ② 已审核未发货：可取消
            open_so = await _so_audited(api, customer_id=customer["id"],
                                        product_id=product["id"], qty=2, price=10,
                                        warehouse_id=warehouse_id)
            cancelled = await api.ok(
                "POST", f"/api/v1/sales/orders/{open_so['id']}/cancel",
                json={"reason": "客户改期"})
            assert cancelled["status"] == "CANCELLED"

            # ③ 已发货：不能取消
            await f.make_stock_order(
                api, order_type="IN", confirm=True, warehouse_id=warehouse_id,
                lines=[{"productId": product["id"], "qty": 10, "price": 3}])
            shipped_so = await _so_audited(api, customer_id=customer["id"],
                                           product_id=product["id"], qty=3,
                                           price=10, warehouse_id=warehouse_id)
            await _ship(api, so=shipped_so, product_id=product["id"], qty=3,
                        price=10, warehouse_id=warehouse_id)
            await api.fail("POST", f"/api/v1/sales/orders/{shipped_so['id']}/cancel",
                           RULE_VIOLATION, json={"reason": "想取消"})

            # 取消被拒后订单状态不受影响
            after = await api.ok("GET", f"/api/v1/sales/orders/{shipped_so['id']}")
            assert after["status"] == "CLOSED", "被拒的取消不能把已关闭订单改坏"

    run(_case())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
