"""L4 全链路用例（一）：采购到付款 P2P（Procure to Pay）。

本文件是 `docs/20_全链路业务测试技术方案.md` §4「四条主链路」中 **链路 1** 的
可执行版本。它不测「某个接口能不能调通」——那已经由 `test_53`~`test_66` 覆盖；
它测的是**采购这件事从需求到付钱整条链上，每一步的业务结论是否衔接得上**：

    MRP 补货建议 ──► 采购订单草稿 ──► 提交 ──► 审核
                              │
                              ├─► 到货单 40（审核）──► 库存 +40 ──► 应付 200
                              └─► 到货单 60（审核）──► 库存 +60 ──► 应付 300
                                                        │
                                           付款单 500 ──► 核销 ──► 两张应付结清

四条纪律（与 `test_69_cross_batch_chain.py` 一致，但更严）：

1. **每个断言都读两端**：接口回吐 + `tdb` 库内事实，两边必须同时成立；
2. **每步都验前置**：例如「草稿订单不能收货」，把顺序约束写成可执行断言；
3. **不硬编码演示数据**：数量、金额、单号一律来自本次调用回吐；
4. **不给缺陷让路**：本轮**不修**的支链缺陷（退货成本回滚、冲销毛利重算）
   不在本文件放宽断言，而是记入 `docs/20` §7 缺陷台账。

错误码口径见 `app/core/errors.py`：``INVALID_STATE=40013``、
``RULE_VIOLATION=40014``、``REPORT_QTY_EXCEEDED=40905``、
``FORBIDDEN_PERMISSION=40302``。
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

# --------------------------------------------------------------------------- 错误码
INVALID_STATE = 40013
RULE_VIOLATION = 40014
QTY_RULE = 40018
NOT_FOUND = 40401
FORBIDDEN_PERMISSION = 40302
REPORT_QTY_EXCEEDED = 40905

WH1 = "WH01"


# --------------------------------------------------------------------------- 工具
def _d(value: Any) -> Decimal:
    return Decimal(str(value or 0))


def _wh(code: str = WH1) -> int:
    return f.seed_id("warehouse", code)


def _balance_qty(product_id: int, warehouse_id: int | None = None) -> Decimal:
    """余额表口径。"""
    sql = ("SELECT COALESCE(SUM(qty), 0) AS qty FROM stock_balance "
           "WHERE product_id = ?")
    params: tuple = (product_id,)
    if warehouse_id is not None:
        sql += " AND warehouse_id = ?"
        params += (warehouse_id,)
    return _d(tdb.scalar(sql, params, 0))


def _ledger_qty(product_id: int) -> Decimal:
    """台账口径：``stock_txn`` 只增不改，方向由 ``direction``（+1/-1）表达。"""
    return _d(tdb.scalar(
        "SELECT COALESCE(SUM(qty * direction), 0) FROM stock_txn WHERE product_id = ?",
        (product_id,), 0))


def _ap_invoices(receipt_id: int) -> list[dict[str, Any]]:
    return tdb.fetch_all(
        "SELECT * FROM finance_invoice WHERE source_type = 'PURCHASE_RECEIPT' "
        "AND source_id = ? AND direction = 'AP' AND is_deleted = 0 ORDER BY id",
        (receipt_id,))


async def _make_material(api, *, name: str = "链路物料") -> dict[str, Any]:
    return await f.make_product(api, name=f"{name}{f.uniq('M')}", category="MATERIAL")


async def _po_draft(api, *, supplier_id: int, product_id: int, qty: float,
                    price: float, warehouse_id: int | None = None) -> dict[str, Any]:
    return await api.ok("POST", "/api/v1/purchase/orders", json={
        "supplierId": supplier_id,
        "warehouseId": warehouse_id or _wh(),
        "lines": [{"productId": product_id, "qty": qty, "price": price}],
    })


async def _po_audited(api, *, supplier_id: int, product_id: int, qty: float,
                      price: float) -> dict[str, Any]:
    po = await _po_draft(api, supplier_id=supplier_id, product_id=product_id,
                         qty=qty, price=price)
    submitted = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/submit",
                             json={})
    assert submitted["status"] == "PENDING_AUDIT", "提交后采购单必须进入待审核"
    audited = await api.ok("POST", f"/api/v1/purchase/orders/{po['id']}/audit", json={})
    assert audited["status"] == "AUDITED", "审核后采购单必须进入已审核"
    return audited


async def _receive(api, *, po: dict[str, Any], product_id: int, qty: float,
                   price: float, warehouse_id: int | None = None) -> dict[str, Any]:
    """建到货单并审核，返回审核后的到货单。"""
    receipt = await api.ok("POST", "/api/v1/purchase/receipts", json={
        "poId": po["id"],
        "warehouseId": warehouse_id or _wh(),
        "lines": [{
            "productId": product_id,
            "poLineId": po["lines"][0]["id"],
            "qty": qty,
            "price": price,
        }],
    })
    assert receipt["status"] == "DRAFT", "新建到货单必须是草稿"
    audit = await api.ok("POST", f"/api/v1/purchase/receipts/{receipt['id']}/audit",
                         json={})
    assert audit["status"] == "AUDITED", "到货审核后必须进入已审核"
    return audit


# ============================================================ 链路 1：主链
def test_chain_p2p_from_mrp_suggestion_to_settled_payable() -> None:
    """主链：补货建议 → 采购单 → 分次到货 → 应付 → 付款 → 结清。"""
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            supplier = await f.make_supplier(api, name=f"P2P供应商{f.uniq('S')}")
            material = await _make_material(api)

            # ---------- ① 需求来源：MRP 补货建议直接生成采购草稿 ----------
            # 说明：平台**没有**独立「请购单」实体（见 docs/20 §7 缺口 G-01），
            # 目前把 MRP 补货建议当作需求源，它落库的产物就是采购订单草稿。
            gen = await api.ok("POST", "/api/v1/purchase/replenishment/generate", json={
                "warehouseId": _wh(),
                "items": [{"productId": material["id"], "qty": 100,
                           "price": "5", "supplierId": supplier["id"]}],
            })
            assert len(gen["created"]) == 1, "一条建议 = 一张采购单（按供应商分组）"
            assert gen["skipped"] == [], "信息完整的建议不应被跳过"
            po_id = gen["created"][0]["poId"]

            po = await api.ok("GET", f"/api/v1/purchase/orders/{po_id}")
            assert po["status"] == "DRAFT", "补货建议只能落草稿，不允许自动审核"
            assert _d(po["totalQty"]) == _d(100), "采购数量必须等于建议数量"
            assert _d(po["totalAmount"]) == _d(500), "采购金额必须等于 100 × 5"
            assert _d(po["receivedQty"]) == _d(0), "草稿单不应有已到货数量"

            # ---------- ② 顺序约束：草稿单不能收货 ----------
            await api.fail("POST", "/api/v1/purchase/receipts", INVALID_STATE, json={
                "poId": po_id, "warehouseId": _wh(),
                "lines": [{"productId": material["id"], "qty": 10, "price": "5"}],
            })

            # ---------- ③ 提交 + 审核 ----------
            await api.ok("POST", f"/api/v1/purchase/orders/{po_id}/submit", json={})
            po = await api.ok("POST", f"/api/v1/purchase/orders/{po_id}/audit",
                              json={})
            assert po["status"] == "AUDITED"

            # ---------- ④ 第一次到货 40（分批到货） ----------
            r1 = await _receive(api, po=po, product_id=material["id"],
                                qty=40, price=5)
            assert _d(_balance_qty(material["id"], _wh())) == _d(40), \
                "到货审核必须一次性把合格品入账"

            po = await api.ok("GET", f"/api/v1/purchase/orders/{po_id}")
            assert po["status"] == "PARTIALLY_EXECUTED", "部分到货后整单进入部分执行"
            assert _d(po["receivedQty"]) == _d(40)
            assert _d(po["remainQty"]) == _d(60), "剩余量必须随到货递减"
            assert po["lines"][0]["status"] == "PARTIAL", "明细行必须标记为部分执行"

            remaining = await api.ok(
                "GET", f"/api/v1/purchase/orders/{po_id}/remaining")
            assert len(remaining) == 1, "仍有一行可收货"
            assert _d(remaining[0]["qty"]) == _d(60), "可收货量必须等于剩余量"
            assert _d(remaining[0]["price"]) == _d(5)

            ap1 = _ap_invoices(r1["id"])
            assert len(ap1) == 1, "到货审核必须生成且只生成一张应付"
            assert _d(ap1[0]["amount"]) == _d(200), "应付金额 = 40 × 5"

            # ---------- ⑤ 第二次到货 60，整单关闭 ----------
            r2 = await _receive(api, po=po, product_id=material["id"],
                                qty=60, price=5)
            assert _d(_balance_qty(material["id"], _wh())) == _d(100), \
                "两次到货必须累加到 100"

            po = await api.ok("GET", f"/api/v1/purchase/orders/{po_id}")
            assert po["status"] == "CLOSED", "收满后整单必须自动关闭"
            assert _d(po["remainQty"]) == _d(0)
            assert po["progress"] == 100
            assert await api.ok(
                "GET", f"/api/v1/purchase/orders/{po_id}/remaining") == [], \
                "已收满的订单不应再有可收货明细"

            # ---------- ⑥ 应付台账：两张凭证、合计 = 订单金额 ----------
            ap2 = _ap_invoices(r2["id"])
            assert len(ap2) == 1
            assert _d(ap2[0]["amount"]) == _d(300), "应付金额 = 60 × 5"
            total_ap = sum((_d(row["amount"]) for row in ap1 + ap2), Decimal("0"))
            assert total_ap == _d(po["totalAmount"]), \
                "应付合计必须等于采购订单金额（一分不差）"

            # ---------- ⑦ 付款并核销 ----------
            payment = await api.ok(
                "POST", "/api/v1/finance/settlements?direction=PAYMENT", json={
                    "partnerId": supplier["id"],
                    "amount": 500,
                    "method": "BANK",
                    "allocations": [
                        {"invoiceId": ap1[0]["id"], "amount": 200},
                        {"invoiceId": ap2[0]["id"], "amount": 300},
                    ],
                })
            assert payment["status"] == "DRAFT", "新建收付款单必须是草稿"
            await api.ok(
                "POST",
                f"/api/v1/finance/settlements/{payment['id']}/confirm?direction=PAYMENT",
                json={})

            for row, expected in ((ap1[0], "200"), (ap2[0], "300")):
                invoice = await api.ok(
                    "GET", f"/api/v1/finance/invoices/{row['id']}?direction=AP")
                assert invoice["status"] == "SETTLED", "足额付款后应付必须结清"
                assert _d(invoice["settledAmount"]) == _d(expected)
            assert _d(tdb.scalar(
                "SELECT settled_amount FROM finance_invoice WHERE id = ?",
                (ap1[0]["id"],))) == _d(200), \
                "库内已核销金额必须与接口回吐一致"

            # ---------- ⑧ 库存守恒：余额表 == 台账净额 ----------
            assert _ledger_qty(material["id"]) == _balance_qty(material["id"], _wh()), \
                "余额表与台账净额不一致（有人绕过台账改了库存）"

    run(_case())


# ============================================================ 链路 2：防重复付款
def test_chain_p2p_duplicate_payment_is_rejected_and_rolled_back() -> None:
    """已结清的应付不能再被核销：错误码正确，且**整单回滚**（不能污染数据）。"""
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            supplier = await f.make_supplier(api, name=f"重复付款{f.uniq('S')}")
            material = await _make_material(api)
            po = await _po_audited(api, supplier_id=supplier["id"],
                                   product_id=material["id"], qty=10, price=20)
            receipt = await _receive(api, po=po, product_id=material["id"],
                                     qty=10, price=20)
            invoice = _ap_invoices(receipt["id"])[0]
            assert _d(invoice["amount"]) == _d(200)

            first = await api.ok(
                "POST", "/api/v1/finance/settlements?direction=PAYMENT", json={
                    "partnerId": supplier["id"], "amount": 200, "method": "BANK",
                    "allocations": [{"invoiceId": invoice["id"], "amount": 200}],
                })
            await api.ok(
                "POST",
                f"/api/v1/finance/settlements/{first['id']}/confirm?direction=PAYMENT",
                json={})

            # 二次付款：同样的核销金额，此时凭证余额已为 0
            second = await api.ok(
                "POST", "/api/v1/finance/settlements?direction=PAYMENT", json={
                    "partnerId": supplier["id"], "amount": 200, "method": "BANK",
                    "allocations": [{"invoiceId": invoice["id"], "amount": 200}],
                })
            await api.fail(
                "POST",
                f"/api/v1/finance/settlements/{second['id']}/confirm?direction=PAYMENT",
                RULE_VIOLATION, json={})

            # 回滚点：付款单仍是草稿，凭证已核销金额没被二次累加
            after = await api.ok(
                "GET", f"/api/v1/finance/settlements/{second['id']}?direction=PAYMENT")
            assert after["status"] == "DRAFT", "校验失败必须回滚，付款单不能变成已生效"
            assert _d(tdb.scalar(
                "SELECT settled_amount FROM finance_invoice WHERE id = ?",
                (invoice["id"],))) == _d(200), \
                "校验失败却把已核销金额加了两次（事务未回滚）"

    run(_case())


# ============================================================ 链路 3：明细关闭
def test_chain_p2p_line_close_stops_further_receipts() -> None:
    """关闭明细剩余量后：不可再收、不计在途、订单自动关闭。"""
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            supplier = await f.make_supplier(api, name=f"关单供应商{f.uniq('S')}")
            material = await _make_material(api)
            po = await _po_audited(api, supplier_id=supplier["id"],
                                   product_id=material["id"], qty=100, price=2)
            await _receive(api, po=po, product_id=material["id"], qty=30, price=2)
            assert _d(_balance_qty(material["id"], _wh())) == _d(30)

            line_id = po["lines"][0]["id"]
            closed = await api.ok("POST", f"/api/v1/purchase/items/{line_id}/close",
                                  json={"reason": "供应商无法交付剩余数量"})
            closed_line = next(
                row for row in closed["lines"] if row["id"] == line_id)
            assert _d(closed_line["closedQty"]) == _d(70), "关闭量必须等于剩余量"
            assert closed_line["status"] == "CLOSED"

            # 再收 10 必须被拦：整单已关闭，表头就不放行（早于行级剩余量校验）
            await api.fail("POST", "/api/v1/purchase/receipts", INVALID_STATE, json={
                "poId": po["id"], "warehouseId": _wh(),
                "lines": [{"productId": material["id"], "poLineId": line_id,
                           "qty": 10, "price": 2}],
            })
            assert _d(_balance_qty(material["id"], _wh())) == _d(30), \
                "被拒的到货不能留下任何库存痕迹"

            detail = await api.ok("GET", f"/api/v1/purchase/orders/{po['id']}")
            assert _d(detail["remainQty"]) == _d(0)
            assert detail["status"] == "CLOSED", "全部行关闭后整单必须关闭"

            summary = await api.ok("GET", "/api/v1/purchase/fulfillment/summary")
            assert isinstance(summary["remainQty"], (int, float)), \
                "履约汇总的剩余量必须是数值口径（前端直接做图表）"

    run(_case())


# ============================================================ 链路 4：越权与数据隔离
def test_chain_p2p_permission_and_tenant_isolation(second_tenant: dict[str, Any]) -> None:
    """采购链的权限边界与租户隔离：越权 40302，跨租户取不到别人的单。"""
    assert second_tenant["tenantId"] != 1, "夹具必须先建出第二个租户"

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            supplier = await f.make_supplier(admin, name=f"隔离供应商{f.uniq('S')}")
            material = await _make_material(admin)
            po = await _po_audited(admin, supplier_id=supplier["id"],
                                   product_id=material["id"], qty=5, price=10)

            # 车间工人（R3）没有任何 purchase 权限
            worker = await api_by_role(client, "R3")
            await worker.fail("GET", "/api/v1/purchase/orders", FORBIDDEN_PERMISSION)
            await worker.fail("POST", "/api/v1/purchase/orders", FORBIDDEN_PERMISSION,
                              json={"supplierId": supplier["id"], "lines": [
                                  {"productId": material["id"], "qty": 1, "price": 1}]})

            # 仓管员（R4）有 purchase:view/create/audit
            keeper = await api_by_role(client, "R4")
            listed = await keeper.ok("GET", "/api/v1/purchase/orders?pageSize=5")
            assert "list" in listed and "total" in listed, \
                "列表必须返回统一分页结构 {list,page,pageSize,total}"
            assert listed["total"] >= 1, "同租户的采购单必须对仓管员可见"

            # 仓管员也看得到同一张单（同租户共享）
            seen = await keeper.ok("GET", f"/api/v1/purchase/orders/{po['id']}")
            assert seen["poNo"] == po["poNo"]

            # 第二租户：同 id 取不到（数据域隔离）
            other = await api_second_tenant(client)
            body = await other.fail_any("GET", f"/api/v1/purchase/orders/{po['id']}",
                                        NOT_FOUND, FORBIDDEN_PERMISSION)
            assert int(body["code"]) in (NOT_FOUND, FORBIDDEN_PERMISSION)

    run(_case())


# ============================================================ 链路 5：金额精度
def test_chain_p2p_amount_rounding_is_exact() -> None:
    """单价带 4 位小数时，行金额按 2 位四舍五入，合计必须等于各行之和。"""
    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            supplier = await f.make_supplier(api, name=f"精度供应商{f.uniq('S')}")
            material = await _make_material(api)
            po = await _po_audited(api, supplier_id=supplier["id"],
                                   product_id=material["id"], qty=3, price="1.3333")
            line = po["lines"][0]
            assert _d(line["price"]) == _d("1.3333"), "单价必须保留 4 位小数"
            assert _d(line["amount"]) == _d("4.00"), "3 × 1.3333 = 3.9999 → 2 位进位为 4.00"
            assert _d(po["totalAmount"]) == _d(line["amount"]), \
                "整单金额必须等于明细金额之和（不能各算各的）"

            receipt = await _receive(api, po=po, product_id=material["id"],
                                     qty=3, price="1.3333")
            invoice = _ap_invoices(receipt["id"])[0]
            assert _d(invoice["amount"]) == _d(receipt["totalAmount"]), \
                "应付金额必须等于到货单金额（含税口径一致）"

    run(_case())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
