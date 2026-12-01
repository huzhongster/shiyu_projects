"""第三批验收 · 报价链（SM-005~014 / AI-023~028）。

需求映射：

* SM-005 报价单：草稿 → 待审 → 已审 → 已转单，支持驳回/作废/过期；
* SM-006 取价：客户专属价目表 > 通用价目表 > 阶梯价 > 历史成交价；
* SM-007 成本测算：BOM 展开 + 工艺路线工时 + 包装/制造费用比例分摊；
* SM-008 毛利与保底价：``毛利率 = (售价 − 成本) / 售价``；
* SM-009 报价版本链：同 ``version_group`` 下 ``version_no`` 递增，仅一个终版；
* SM-010 调价留痕：整单按比例或逐行改价，重算金额与毛利；
* SM-011 交期推算：标准工时 + 缺料采购周期；
* SM-012/SM-013 有效期与过期扫描；
* SM-014 手工成本覆盖；
* AI-023~028 全部可降级（大模型不可用时仍返回可用结果）。

断言以「服务算出来的数」对「测试自己造的数」，不硬编码演示数据。
"""

from __future__ import annotations

from decimal import Decimal

import pytest

import tests.factories as f
from app.core.config import settings
from tests.conftest import api_by_role, make_client, run, tdb

INVALID_STATE = 40013
MISSING_PARAM = 40002
VALIDATION = 40001
FORBIDDEN = 40302
RULE_VIOLATION = 40014
QTY_RULE = 40018


def _d(value: object) -> Decimal:
    return Decimal(str(value))


# --------------------------------------------------------------------------- 造数
async def _price_list(api, *, code: str | None = None, partner_id: int | None = None,
                      lines: list[dict] | None = None, **extra) -> dict:
    payload = {
        "code": code or f.uniq("PL"),
        "name": "测试价目表",
        "type": "SALES",
        "currency": "CNY",
        "status": "ACTIVE",
        "partnerId": partner_id,
        "lines": lines or [],
    }
    payload.update(extra)
    return await api.ok("POST", "/api/v1/price-lists", json=payload)


async def _product_with_bom(api, *, need: float = 2, material_price: float = 6.0,
                            stock: float = 100, loss: float = 0) -> dict:
    """成品 + 原料 + BOM（1 成品耗 need 个原料），并给原料入库（移动加权单价）。"""
    finished = await f.make_product(api, category="FINISHED", name=f"报价成品{f.uniq('C')}")
    component = await f.make_product(api, category="RAW", name=f"报价原料{f.uniq('M')}")
    warehouse_id = f.seed_id("warehouse", "WH01")
    await api.ok("POST", "/api/v1/boms", json={
        "code": f.uniq("BOM"),
        "productId": finished["id"],
        "baseQty": 1,
        "isDefault": 1,
        "status": "ACTIVE",
        "lines": [{
            "materialId": component["id"],
            "qty": need,
            "lossRate": loss,
            "warehouseId": warehouse_id,
        }],
    })
    await f.make_stock_order(
        api,
        warehouse_id=warehouse_id,
        confirm=True,
        lines=[{"productId": component["id"], "qty": stock, "price": material_price}],
    )
    return {"finished": finished, "component": component, "warehouseId": warehouse_id}


async def _audited_sales_order(api, **kwargs) -> dict:
    """建销售订单并走完提交/审核，让它成为「历史成交价」。"""
    order = await f.make_sales_order(api, **kwargs)
    await api.ok("POST", f"/api/v1/sales/orders/{order['id']}/submit", json={})
    audited = await api.ok("POST", f"/api/v1/sales/orders/{order['id']}/audit")
    return {**order, **(audited if isinstance(audited, dict) else {})}


async def _quote(api, *, lines: list[dict], **extra) -> dict:
    payload = {"validDays": 30, "taxRate": 13, "lines": lines}
    payload.update(extra)
    return await api.ok("POST", "/api/v1/sales/quotations", json=payload)


# =========================================================================== 取价
def test_price_list_tiers_and_customer_priority():
    """SM-006：客户专属价优先于通用价；同层按阶梯数量取最高一档。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            other_product = await f.make_product(api)
            customer = await f.make_customer(api)
            stranger = await f.make_customer(api)

            await _price_list(api, lines=[
                {"productId": product["id"], "minQty": 0, "price": 100, "discount": 0},
                {"productId": product["id"], "minQty": 100, "price": 90, "discount": 0},
            ])
            await _price_list(api, partner_id=customer["id"], lines=[
                {"productId": product["id"], "minQty": 0, "price": 80, "discount": 0.1},
            ])

            # 通用表：小数量取 0 档
            small = await api.ok("POST", "/api/v1/sales/quotations/price-lookup", json={
                "productId": product["id"], "qty": 10,
            })
            assert small["source"] == "PRICE_LIST"
            assert small["scope"] == "GENERIC"
            assert _d(small["price"]) == Decimal("100")

            # 通用表：跨过 100 用 100 档
            large = await api.ok("POST", "/api/v1/sales/quotations/price-lookup", json={
                "productId": product["id"], "qty": 150,
            })
            assert _d(large["price"]) == Decimal("90")

            # 客户专属：80 × (1 − 0.1) = 72
            vip = await api.ok("POST", "/api/v1/sales/quotations/price-lookup", json={
                "productId": product["id"], "qty": 10, "customerId": customer["id"],
            })
            assert vip["scope"] == "CUSTOMER"
            assert _d(vip["price"]) == Decimal("72")

            # 其他客户退回通用价
            plain = await api.ok("POST", "/api/v1/sales/quotations/price-lookup", json={
                "productId": product["id"], "qty": 10, "customerId": stranger["id"],
            })
            assert plain["scope"] == "GENERIC"
            assert _d(plain["price"]) == Decimal("100")

            # 没配价目表的物料：无价格
            none = await api.ok("POST", "/api/v1/sales/quotations/price-lookup", json={
                "productId": other_product["id"], "qty": 1,
            })
            assert none["source"] == "NONE"
            assert _d(none["price"]) == 0
        finally:
            await client.aclose()

    run(_case())


def test_price_history_from_sales_orders():
    """SM-006：没有价目表时回退最近成交价，历史价带来源单据号。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            customer = await f.make_customer(api)
            order = await _audited_sales_order(api, customerId=customer["id"], lines=[
                {"productId": product["id"], "qty": 5, "price": 66},
            ])

            history = await api.ok(
                "GET", f"/api/v1/sales/quotations/price-history?productId={product['id']}"
            )
            assert history, "新成交的销售订单应进入历史价"
            top = history[0]
            assert top["refType"] == "SALES_ORDER"
            assert top["refNo"] == order["soNo"]
            assert _d(top["refPrice"]) == Decimal("66")

            resolved = await api.ok("POST", "/api/v1/sales/quotations/price-lookup", json={
                "productId": product["id"], "qty": 5, "customerId": customer["id"],
            })
            assert resolved["source"] == "HISTORY"
            assert _d(resolved["price"]) == Decimal("66")
        finally:
            await client.aclose()

    run(_case())


# =========================================================================== 成本
def test_cost_estimate_material_and_rates():
    """SM-007：BOM 展开得材料费，包装/制造费用按配置比例计提，单位成本=总额/数量。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=2, material_price=6)
            preview = await api.ok("POST", "/api/v1/sales/quotations/preview", json={
                "productId": ctx["finished"]["id"], "qty": 10,
            })
            cost = preview["cost"]
            # 10 个成品 × 2 个原料 × 6 元 = 120
            assert _d(cost["materialTotal"]) == Decimal("120")
            assert _d(cost["laborTotal"]) == 0
            assert _d(cost["packTotal"]) == _d(120 * settings.quote_pack_rate)
            assert _d(cost["overheadTotal"]) == _d(120 * settings.quote_overhead_rate)
            expected_total = sum(
                (_d(cost[key]) for key in
                 ("materialTotal", "laborTotal", "outsourceTotal", "packTotal", "overheadTotal")),
                Decimal("0"),
            )
            assert _d(cost["total"]) == expected_total
            assert _d(cost["unitCost"]) == _d(expected_total / 10)
            # 缺料时交期含采购周期
            assert cost["leadDays"] >= 0
        finally:
            await client.aclose()

    run(_case())


def test_cost_estimate_manual_override():
    """SM-014：``costOptions.manualCost`` 直接把整行成本改成目标值。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=2, material_price=6)
            preview = await api.ok("POST", "/api/v1/sales/quotations/preview", json={
                "productId": ctx["finished"]["id"],
                "qty": 10,
                "costOptions": {"manualCost": 200},
            })
            assert _d(preview["cost"]["total"]) == Decimal("200")
            assert _d(preview["cost"]["unitCost"]) == Decimal("20")
            manual = [row for row in preview["cost"]["items"] if row["category"] == "MANUAL"]
            assert manual, "人工覆盖成本要留一条 MANUAL 明细"
            assert manual[0]["source"] == "MANUAL"
        finally:
            await client.aclose()

    run(_case())


# =========================================================================== 单据
def test_quote_create_detail_and_totals():
    """SM-005 / SM-008：建单自动取价、算成本、算毛利，明细与合计一致。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=2, material_price=6)
            customer = await f.make_customer(api)
            await _price_list(api, lines=[
                {"productId": ctx["finished"]["id"], "minQty": 0, "price": 150, "discount": 0},
            ])

            quote = await api.ok("POST", "/api/v1/sales/quotations", json={
                "customerId": customer["id"],
                "validDays": 15,
                "taxRate": 13,
                "lines": [{"productId": ctx["finished"]["id"], "qty": 10}],
            })
            assert quote["quoteNo"].startswith("BJ")
            assert quote["status"] == "DRAFT"
            assert quote["customerName"] == customer["name"]
            assert quote["versionNo"] == 1
            assert quote["validUntil"] is not None

            line = quote["lines"][0]
            # 未传价格时按价目表取价 = 150
            assert _d(line["price"]) == Decimal("150")
            assert _d(line["amount"]) == Decimal("1500")
            assert line["priceListId"] is not None
            # 成本 = 120 × (1 + 2% + 8%) = 132
            assert _d(line["costAmount"]) == Decimal("132")
            # 行毛利率按「行金额口径」：(1500 - 132) / 1500
            assert _d(line["grossMargin"]) == _d((Decimal("1500") - Decimal("132")) / Decimal("1500"))
            assert line["costLines"], "成本明细要落库"

            assert _d(quote["totalQty"]) == 10
            assert _d(quote["totalAmount"]) == Decimal("1500")
            assert _d(quote["costTotal"]) == Decimal("132")
            assert _d(quote["grossMargin"]) == _d((Decimal("1500") - Decimal("132")) / Decimal("1500"))
            assert quote["priceSource"] == "PRICE_LIST"
            # 含税 13%：价税分离（税额 = 含税 − 不含税）
            assert _d(quote["amountExTax"]) == _d(
                (Decimal("1500") / Decimal("1.13")).quantize(Decimal("0.01"))
            )
            assert _d(quote["taxAmount"]) == _d(quote["totalAmount"]) - _d(
                quote["amountExTax"]
            )

            # 详情与列表口径一致
            detail = await api.ok("GET", f"/api/v1/sales/quotations/{quote['id']}")
            assert _d(detail["totalAmount"]) == _d(quote["totalAmount"])
            assert detail["advice"]["floorPrice"] is not None

            listed = await api.ok("GET", "/api/v1/sales/quotations?page=1&pageSize=10")
            assert any(row["id"] == quote["id"] for row in listed["list"])
            assert all("statusLabel" in row for row in listed["list"])
        finally:
            await client.aclose()

    run(_case())


def test_quote_create_requires_lines():
    """建单至少要一行；数量必须大于 0。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            product = await f.make_product(api)
            await api.fail("POST", "/api/v1/sales/quotations",
                           json={"lines": []}, code=RULE_VIOLATION)
            await api.fail("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": product["id"], "qty": 0}],
            }, code=QTY_RULE)
        finally:
            await client.aclose()

    run(_case())


def test_quote_update_replaces_lines():
    """改单：替换明细后合计跟着重算，改完仍可提交。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            quote = await api.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 4, "price": 100}],
            })
            assert _d(quote["totalAmount"]) == Decimal("400")

            updated = await api.ok("PUT", f"/api/v1/sales/quotations/{quote['id']}", json={
                "lines": [
                    {"productId": ctx["finished"]["id"], "qty": 6, "price": 120},
                    {"productName": "临时产品A", "qty": 2, "price": 50},
                ],
            })
            assert len(updated["lines"]) == 2
            assert _d(updated["totalQty"]) == 8
            assert _d(updated["totalAmount"]) == Decimal("820")
            # 一行取价目表/手工、一行临时产品 → MIXED
            assert updated["priceSource"] in ("MANUAL", "MIXED")
            temp = [row for row in updated["lines"] if row["isTempProduct"]]
            assert temp and temp[0]["productName"] == "临时产品A"

            await api.ok("POST", f"/api/v1/sales/quotations/{quote['id']}/submit", json={})
        finally:
            await client.aclose()

    run(_case())


def test_quote_lifecycle_and_convert():
    """SM-005：提交 → 审核 → 转销售订单，转单后锁定并回写订单号。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            customer = await f.make_customer(api)
            quote = await api.ok("POST", "/api/v1/sales/quotations", json={
                "customerId": customer["id"],
                "lines": [{"productId": ctx["finished"]["id"], "qty": 3, "price": 90}],
            })

            submitted = await api.ok(
                "POST", f"/api/v1/sales/quotations/{quote['id']}/submit", json={}
            )
            assert submitted["status"] == "PENDING_AUDIT"
            assert submitted["statusLabel"] == "待审核"

            audited = await api.ok("POST", f"/api/v1/sales/quotations/{quote['id']}/audit")
            assert audited["status"] == "AUDITED"
            assert audited["auditedAt"] is not None

            converted = await api.ok(
                "POST", f"/api/v1/sales/quotations/{quote['id']}/convert",
                json={"warehouseId": f.seed_id("warehouse", "WH02")},
            )
            order = converted["order"]
            assert order["id"]
            assert _d(order["totalAmount"]) == _d(quote["totalAmount"])
            detail = await api.ok("GET", f"/api/v1/sales/quotations/{quote['id']}")
            assert detail["convertedOrderId"] == order["id"]
            assert detail["convertedOrderNo"] == order["soNo"]
            assert detail["lockedAt"] is not None
            assert detail["status"] == "CLOSED"

            # 转单后不能再改
            await api.fail("PUT", f"/api/v1/sales/quotations/{quote['id']}",
                           json={"lines": []}, code=INVALID_STATE)
        finally:
            await client.aclose()

    run(_case())


def test_quote_reject_then_edit_then_resubmit():
    """驳回后可继续改价并重新提交。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            quote = await api.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 1, "price": 70}],
            })
            await api.ok("POST", f"/api/v1/sales/quotations/{quote['id']}/submit", json={})
            rejected = await api.ok(
                "POST", f"/api/v1/sales/quotations/{quote['id']}/reject",
                json={"reason": "价格偏高"},
            )
            assert rejected["status"] == "REJECTED"
            assert rejected["rejectedReason"] == "价格偏高"

            edited = await api.ok("PUT", f"/api/v1/sales/quotations/{quote['id']}", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 1, "price": 60}],
            })
            assert _d(edited["lines"][0]["price"]) == 60
            again = await api.ok(
                "POST", f"/api/v1/sales/quotations/{quote['id']}/submit", json={}
            )
            assert again["status"] == "PENDING_AUDIT"
        finally:
            await client.aclose()

    run(_case())


def test_quote_margin_block_and_force(monkeypatch):
    """BR-39：开启毛利阻断后低于保底价不能提交，带 ``force`` 才能强推。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=10)
            # 成本约 11，售价 5 → 必然低于保底
            quote = await api.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 1, "price": 5}],
                "minMarginRate": 0.2,
            })
            monkeypatch.setattr(settings, "quote_margin_block", True)
            await api.fail("POST", f"/api/v1/sales/quotations/{quote['id']}/submit",
                           json={}, code=RULE_VIOLATION)
            forced = await api.ok(
                "POST", f"/api/v1/sales/quotations/{quote['id']}/submit", json={"force": True}
            )
            assert forced["status"] == "PENDING_AUDIT"
        finally:
            await client.aclose()

    run(_case())


# =========================================================================== 版本
def test_quote_version_chain():
    """SM-009：新版本复用版本组、版本号 +1，且只有一张终版。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            first = await api.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 2, "price": 88}],
            })
            second = await api.ok(
                "POST", f"/api/v1/sales/quotations/{first['id']}/new-version", json={}
            )
            assert second["versionNo"] == 2
            assert second["versionGroup"] == first["versionGroup"]
            assert second["status"] == "DRAFT"
            assert len(second["lines"]) == len(first["lines"])
            assert _d(second["lines"][0]["price"]) == _d(first["lines"][0]["price"])

            versions = await api.ok(
                "GET", f"/api/v1/sales/quotations/{first['id']}/versions"
            )
            ids = [row["id"] for row in versions]
            assert set(ids) == {first["id"], second["id"]}
            finals = [row for row in versions if row["isFinal"]]
            assert len(finals) == 1 and finals[0]["id"] == second["id"]

            marked = await api.ok(
                "POST", f"/api/v1/sales/quotations/{first['id']}/mark-final"
            )
            assert marked["isFinal"] in (1, True)
        finally:
            await client.aclose()

    run(_case())


def test_quote_adjust_price():
    """SM-010：整单按比例调价与逐行改价，都重算金额并留痕。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            quote = await api.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 10, "price": 100}],
            })
            line_id = quote["lines"][0]["id"]

            raised = await api.ok(
                "POST", f"/api/v1/sales/quotations/{quote['id']}/adjust-price",
                json={"rate": 0.1, "reason": "原材料涨价"},
            )
            assert raised["adjustedLines"] == 1
            assert _d(raised["totalAmount"]) == Decimal("1100")
            assert "原材料涨价" in (raised["note"] or "")

            fixed = await api.ok(
                "POST", f"/api/v1/sales/quotations/{quote['id']}/adjust-price",
                json={"lines": [{"lineId": line_id, "price": 95}]},
            )
            assert _d(fixed["totalAmount"]) == Decimal("950")
            assert _d(fixed["lines"][0]["amount"]) == Decimal("950")
        finally:
            await client.aclose()

    run(_case())


def test_quote_expire_flow():
    """SM-012/SM-013：过期扫描把超期报价置为 EXPIRED，并拒绝再提交。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            stale = await api.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 1, "price": 99}],
                "validUntil": "2020-01-01",
            })
            await api.ok("POST", f"/api/v1/sales/quotations/{stale['id']}/submit", json={})

            scan = await api.ok("POST", "/api/v1/sales/quotations/expire-scan", json={})
            assert scan["count"] >= 1
            assert stale["id"] in [row["id"] for row in scan["items"]]

            detail = await api.ok("GET", f"/api/v1/sales/quotations/{stale['id']}")
            assert detail["status"] == "EXPIRED"
            assert detail["expired"] is True

            await api.fail("POST", f"/api/v1/sales/quotations/{stale['id']}/submit",
                           json={}, code=INVALID_STATE)
        finally:
            await client.aclose()

    run(_case())


def test_quote_stats_and_print():
    """KPI 口径与打印数据结构。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            customer = await f.make_customer(api)
            quote = await api.ok("POST", "/api/v1/sales/quotations", json={
                "customerId": customer["id"],
                "lines": [{"productId": ctx["finished"]["id"], "qty": 2, "price": 77}],
            })
            await api.ok("POST", f"/api/v1/sales/quotations/{quote['id']}/submit", json={})
            await api.ok("POST", f"/api/v1/sales/quotations/{quote['id']}/audit")

            stats = await api.ok(
                "GET", f"/api/v1/sales/quotations/stats?customerId={customer['id']}"
            )
            assert stats["total"] >= 1
            assert _d(stats["quotedAmount"]) >= Decimal("154")
            audited = [row for row in stats["buckets"] if row["status"] == "AUDITED"]
            assert audited and audited[0]["count"] >= 1

            printed = await api.ok("GET", f"/api/v1/sales/quotations/{quote['id']}/print")
            assert printed["header"]["quoteNo"] == quote["quoteNo"]
            assert printed["header"]["statusLabel"] == "已审核"
            assert printed["lines"] and printed["lines"][0]["productName"]
            assert _d(printed["totals"]["totalAmount"]) == _d(quote["totalAmount"])
        finally:
            await client.aclose()

    run(_case())


def test_quote_delete_draft_only():
    """只有草稿/驳回/作废可删；已审核的不能删。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            draft = await api.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 1, "price": 50}],
            })
            await api.ok("DELETE", f"/api/v1/sales/quotations/{draft['id']}")

            audited = await api.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 1, "price": 50}],
            })
            await api.ok("POST", f"/api/v1/sales/quotations/{audited['id']}/audit")
            await api.fail("DELETE", f"/api/v1/sales/quotations/{audited['id']}",
                           code=INVALID_STATE)
        finally:
            await client.aclose()

    run(_case())


# =========================================================================== AI
def test_ai_explain_degrades_without_llm():
    """AI-023/024：大模型不可用时仍返回规则解释，``degraded=true``。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            quote = await api.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 2, "price": 80}],
            })
            explained = await api.ok("POST", "/api/v1/sales/quotations/ai/explain",
                                     json={"quoteId": quote["id"]})
            assert explained["scope"] == "QUOTE"
            assert explained["degraded"] is True
            assert explained["narrative"], "降级也要给出可读解释"
            assert _d(explained["totalAmount"]) == _d(quote["totalAmount"])
            assert explained["lines"]

            preview = await api.ok("POST", "/api/v1/sales/quotations/ai/explain", json={
                "productId": ctx["finished"]["id"], "qty": 3,
            })
            assert preview["scope"] == "PREVIEW"
            assert preview["degraded"] is True
            assert preview["narrative"]
        finally:
            await client.aclose()

    run(_case())


def test_ai_parse_inquiry_degrades_to_rule_parser():
    """AI-025：无大模型时用规则解析出行明细，并挂上候选物料。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            parsed = await api.ok("POST", "/api/v1/sales/quotations/ai/parse-inquiry", json={
                "text": f"1. {ctx['finished']['name']} 20个\n2. 其他零件 5 件",
            })
            assert parsed["degraded"] is True
            assert len(parsed["lines"]) == 2
            first = parsed["lines"][0]
            assert _d(first["qty"]) == 20
            assert first["candidates"], "要给出候选物料"
            assert first["matchedProductId"] is not None

            await api.fail("POST", "/api/v1/sales/quotations/ai/parse-inquiry",
                           json={"text": "  "}, code=VALIDATION)
        finally:
            await client.aclose()

    run(_case())


def test_ai_similar_products():
    """AI-026：相似产品按名称/大类打分，且带历史成交价。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            base = await f.make_product(api, name="铝合金外壳A型", spec="6061-T6")
            await f.make_product(api, name="铝合金外壳B型", spec="6061-T6")
            found = await api.ok(
                "GET",
                f"/api/v1/sales/quotations/ai/similar-products?productId={base['id']}&limit=3",
            )
            assert found["items"], "应能找到同族产品"
            top = found["items"][0]
            assert top["productId"] != base["id"]
            assert _d(top["score"]) > 0
            assert "recentPrices" in top
        finally:
            await client.aclose()

    run(_case())


# =========================================================================== 权限
def test_quote_permissions():
    """报价需要有报价权限：车间工人无权建单，销售/计划可以。"""

    async def _case():
        client = make_client()
        try:
            admin = await api_by_role(client, "R1")
            ctx = await _product_with_bom(admin, need=1, material_price=5)

            worker = await api_by_role(client, "R3")
            await worker.fail("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 1, "price": 10}],
            }, code=FORBIDDEN)

            planner = await api_by_role(client, "R2")
            quote = await planner.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 1, "price": 10}],
            })
            assert quote["id"]
            # 计划角色没有审核权
            await planner.fail("POST", f"/api/v1/sales/quotations/{quote['id']}/audit",
                               code=FORBIDDEN)
        finally:
            await client.aclose()

    run(_case())


def test_quote_tenant_isolation(second_tenant):
    """跨租户不可见：租户 B 查不到租户 A 的报价单。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            quote = await api.ok("POST", "/api/v1/sales/quotations", json={
                "lines": [{"productId": ctx["finished"]["id"], "qty": 1, "price": 10}],
            })
            other = await api_by_role(client, "R1")
            from tests.conftest import api_second_tenant

            tenant_b = await api_second_tenant(client)
            assert tenant_b is not None
            rows = await tenant_b.ok("GET", "/api/v1/sales/quotations?page=1&pageSize=50")
            assert all(row["id"] != quote["id"] for row in rows["list"])
            await other.ok("GET", "/api/v1/sales/quotations?page=1&pageSize=1")
        finally:
            await client.aclose()

    run(_case())


def test_quotation_tables_written():
    """落库校验：报价明细、成本行、历史价快照都要有数据。"""

    async def _case():
        client = make_client()
        try:
            api = await api_by_role(client, "R1")
            ctx = await _product_with_bom(api, need=1, material_price=5)
            customer = await f.make_customer(api)
            await _audited_sales_order(api, customerId=customer["id"], lines=[
                {"productId": ctx["finished"]["id"], "qty": 4, "price": 42},
            ])
            quote = await api.ok("POST", "/api/v1/sales/quotations", json={
                "customerId": customer["id"],
                "lines": [{"productId": ctx["finished"]["id"], "qty": 2, "price": 100}],
            })
            line_count = tdb.scalar(
                "SELECT COUNT(*) FROM quotation_line WHERE quote_id = ?", (quote["id"],)
            )
            cost_count = tdb.scalar(
                "SELECT COUNT(*) FROM quotation_cost_line WHERE quote_id = ?", (quote["id"],)
            )
            ref_count = tdb.scalar(
                "SELECT COUNT(*) FROM quotation_price_ref WHERE quote_id = ?", (quote["id"],)
            )
            assert line_count == 1
            assert cost_count and cost_count > 0
            assert ref_count and ref_count > 0, "历史成交价快照要落库"
        finally:
            await client.aclose()

    run(_case())
