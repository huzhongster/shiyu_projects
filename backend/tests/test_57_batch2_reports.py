"""第二批验收 · 财务报表（RPT-15 订单毛利 / RPT-16 应收账龄 / RPT-17 应付账龄 / RPT-18 客户对账单）。

需求映射（PRD-09 §报表清单）：

* RPT-15：订单维度收入、五类成本、毛利、毛利率，亏损订单可筛选；
* RPT-16：客户应收按到期日分档（0-30/31-60/61-90/90+），输出超期金额与信用额度占用；
* RPT-17：供应商应付同口径分档，与应收互不串档；
* RPT-18：客户 × 期间的期初、发货、退货、核销、收款、期末余额，且与
  :class:`StatementService` 口径一致（``期末 = 期初 + 本期新增 − 本期核销``）。

断言一律「测试自己造的数」对「报表算出的数」，不依赖演示数据。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import tests.factories as f
from tests.conftest import api_by_role, make_client, run

FINANCE_CODES = ("ORDER_MARGIN", "AR_AGING", "AP_AGING", "CUSTOMER_STATEMENT")


def _d(value: object) -> Decimal:
    return Decimal(str(value))


def _iso(days: int) -> str:
    return (dt.date.today() + dt.timedelta(days=days)).isoformat()


async def _report(api, code: str, **payload) -> dict:
    body = {"pageSize": 50, "refresh": 1}
    body.update(payload)
    return await api.ok("POST", f"/api/v1/reports/{code}/query", json=body)


async def _invoice(api, *, partner_id: int, amount: float, due: str | None = None,
                   doc: str | None = None, source: str = "MANUAL",
                   direction: str = "AR") -> dict:
    payload = {
        "partnerId": partner_id,
        "amount": amount,
        "sourceType": source,
        "docDate": doc or _iso(0),
    }
    if due:
        payload["dueDate"] = due
    return await api.ok(
        "POST", "/api/v1/finance/invoices", params={"direction": direction},
        json=payload,
    )


# --------------------------------------------------------------------------- 目录
def test_catalog_lists_finance_reports(seeded) -> None:
    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            data = await api.ok("GET", "/api/v1/reports/engine/catalog")
            by_code = {item["code"]: item for item in data["list"]}
            missing = set(FINANCE_CODES) - set(by_code)
            assert not missing, f"报表目录缺少 {missing}"
            assert by_code["AR_AGING"]["group"] == "财务"
            assert by_code["ORDER_MARGIN"]["group"] == "成本"
            assert "财务" in data["groups"] and "成本" in data["groups"]

    run(scenario())


# --------------------------------------------------------------------------- RPT-16
def test_ar_aging_buckets_overdue_and_credit(seeded) -> None:
    """应收账龄：四档分档、超期金额、未到期金额与信用额度占用。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await f.make_customer(
                api, name=f"账龄客户{f.uniq('N')}", creditLimit=200
            )
            cid = customer["id"]
            await _invoice(api, partner_id=cid, amount=100, due=_iso(-10))
            await _invoice(api, partner_id=cid, amount=150, due=_iso(-45))
            await _invoice(api, partner_id=cid, amount=50, due=_iso(-100))
            await _invoice(api, partner_id=cid, amount=30, due=_iso(5))

            data = await _report(
                api, "AR_AGING",
                dateFrom=_iso(-365), dateTo=_iso(0),
                filters={"customerId": cid, "asOf": _iso(0)},
            )
            rows = [row for row in data["rows"] if row["partnerCode"] == customer["code"]]
            assert len(rows) == 1, rows
            row = rows[0]
            # 0-30 档含「未到期（天数 ≤ 0）」：100（超期 10 天）+ 30（还有 5 天到期）
            assert _d(row["b0_30"]) == Decimal("130.00")
            assert _d(row["b31_60"]) == Decimal("150.00")
            assert _d(row["b61_90"]) == Decimal("0.00")
            assert _d(row["b90p"]) == Decimal("50.00")
            assert _d(row["total"]) == Decimal("330.00")
            assert _d(row["overdueAmount"]) == Decimal("300.00"), "未到期 30 不算超期"
            assert _d(row["notDueAmount"]) == Decimal("30.00")
            assert row["maxOverdueDays"] == 100
            assert row["invoiceCount"] == 4
            # MD-029 已用额度（= 未结应收）与信用额度占用
            assert _d(row["creditLimit"]) == Decimal("200.00")
            assert _d(row["creditUsed"]) == Decimal("330.00")
            assert _d(row["creditUsage"]) == Decimal("165.00")
            assert row["creditStatus"] == "超限"

            summary = data["summary"]
            assert summary["direction"] == "AR"
            assert summary["asOf"] == _iso(0)
            assert _d(summary["total"]) == Decimal("330.00")
            assert _d(summary["overdueAmount"]) == Decimal("300.00")
            assert summary["partnerCount"] >= 1
            # KPI + 图：四档分档
            assert [kpi["key"] for kpi in data["kpis"]][:2] == ["total", "overdueAmount"]
            assert data["chart"]["categories"] == ["0-30 天", "31-60 天", "61-90 天", "90 天以上"]

    run(scenario())


# --------------------------------------------------------------------------- RPT-17
def test_ap_aging_isolated_from_ar(seeded) -> None:
    """应付账龄：供应商维度分档，且不会混入应收方向。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            supplier = await f.make_supplier(api, name=f"账龄供应商{f.uniq('S')}")
            sid = supplier["id"]
            await _invoice(api, partner_id=sid, amount=200, due=_iso(-40), direction="AP")

            ap = await _report(
                api, "AP_AGING",
                dateFrom=_iso(-365), dateTo=_iso(0),
                filters={"supplierId": sid, "asOf": _iso(0)},
            )
            rows = [row for row in ap["rows"] if row["partnerCode"] == supplier["code"]]
            assert len(rows) == 1, rows
            row = rows[0]
            assert _d(row["b31_60"]) == Decimal("200.00")
            assert _d(row["total"]) == Decimal("200.00")
            assert _d(row["overdueAmount"]) == Decimal("200.00")
            assert row["maxOverdueDays"] == 40
            assert "creditLimit" not in row, "应付没有信用额度列"
            assert ap["summary"]["direction"] == "AP"

            ar = await _report(
                api, "AR_AGING",
                dateFrom=_iso(-365), dateTo=_iso(0),
                filters={"partnerId": sid, "asOf": _iso(0)},
            )
            assert all(
                row["partnerCode"] != supplier["code"] for row in ar["rows"]
            ), "应付凭证不应出现在应收账龄"

    run(scenario())


# --------------------------------------------------------------------------- RPT-18
def test_customer_statement_reconciles_with_service(seeded) -> None:
    """客户对账单：期初 + 本期新增 − 本期核销 = 期末，并可回填已生成的对账单号。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await f.make_customer(api, name=f"对账客户{f.uniq('N')}")
            cid = customer["id"]
            start, end = _iso(-30), _iso(0)
            await _invoice(api, partner_id=cid, amount=40, doc=_iso(-60))
            first = await _invoice(
                api, partner_id=cid, amount=100, doc=_iso(-20), source="SHIPMENT"
            )
            await _invoice(api, partner_id=cid, amount=50, doc=_iso(-5), source="SHIPMENT")

            receipt = await api.ok("POST", "/api/v1/finance/settlements", params={
                "direction": "AR",
            }, json={
                "partnerId": cid,
                "amount": 60,
                "docDate": _iso(-1),
                "method": "BANK",
                "allocations": [{"invoiceId": first["id"], "amount": 60}],
            })
            await api.ok(
                "POST", f"/api/v1/finance/settlements/{receipt['id']}/confirm",
                params={"direction": "AR"},
            )

            data = await _report(
                api, "CUSTOMER_STATEMENT",
                dateFrom=start, dateTo=end,
                filters={"customerId": cid},
            )
            rows = [row for row in data["rows"] if row["customerCode"] == customer["code"]]
            assert len(rows) == 1, rows
            row = rows[0]
            assert _d(row["openingBalance"]) == Decimal("40.00"), "期初 40（期间前开票）"
            assert _d(row["shipmentAmount"]) == Decimal("150.00")
            assert _d(row["returnAmount"]) == Decimal("0.00")
            assert _d(row["periodAmount"]) == Decimal("150.00")
            assert _d(row["settledAmount"]) == Decimal("60.00")
            assert _d(row["receiptAmount"]) == Decimal("60.00")
            assert _d(row["closingBalance"]) == Decimal("130.00"), "40 + 150 − 60"
            assert row["reconciled"] is True
            assert row["statementNo"] == "-"
            assert row["statementStatusLabel"] == "未生成"

            statement = await api.ok("POST", "/api/v1/finance/statements", json={
                "partnerId": cid,
                "periodStart": start,
                "periodEnd": end,
            })
            assert _d(statement["openingBalance"]) == Decimal("40.00")
            assert _d(statement["closingBalance"]) == Decimal("130.00")

            again = await _report(
                api, "CUSTOMER_STATEMENT",
                dateFrom=start, dateTo=end,
                filters={"customerId": cid},
            )
            row = [r for r in again["rows"] if r["customerCode"] == customer["code"]][0]
            assert row["statementNo"] == statement["statementNo"]
            assert row["statementStatusLabel"] == "草稿"
            assert row["reconciled"] is True
            assert _d(row["closingBalance"]) == Decimal("130.00")
            assert _d(row["receiptAmount"]) == Decimal("60.00")
            # 汇总口径是全量客户（演示数据同样入账），只校验结构存在
            assert isinstance(again["summary"]["reconciled"], bool)
            assert again["summary"]["customerCount"] >= 1

    run(scenario())


# --------------------------------------------------------------------------- RPT-15
def test_order_margin_report_and_loss_filter(seeded) -> None:
    """订单毛利：收入/材料成本/毛利/毛利率取归集结果，且支持只看亏损单。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            customer = await f.make_customer(api, name=f"毛利客户{f.uniq('N')}")
            cid = customer["id"]
            finished = await f.make_product(
                api, category="FINISHED", name=f"毛利成品{f.uniq('C')}"
            )
            component = await f.make_product(
                api, category="RAW", name=f"毛利原料{f.uniq('M')}"
            )
            warehouse_id = f.seed_id("warehouse", "WH01")
            await api.ok("POST", "/api/v1/boms", json={
                "code": f.uniq("BOM"),
                "productId": finished["id"],
                "baseQty": 1,
                "isDefault": 1,
                "status": "ACTIVE",
                "lines": [{
                    "materialId": component["id"],
                    "qty": 2,
                    "lossRate": 0,
                    "warehouseId": warehouse_id,
                }],
            })
            await f.make_stock_order(
                api, warehouse_id=warehouse_id, confirm=True,
                lines=[{"productId": component["id"], "qty": 100, "price": 6}],
            )

            def _order(price: float, qty: int, issue: int) -> dict:
                return {
                    "price": price,
                    "qty": qty,
                    "issue": issue,
                }

            plans = [_order(100, 10, 20), _order(10, 10, 20)]
            created = []
            for plan in plans:
                so = await f.make_sales_order(api, customerId=cid, orderDate=_iso(0), lines=[{
                    "productId": finished["id"],
                    "qty": plan["qty"],
                    "price": plan["price"],
                }])
                wo = await f.make_work_order(
                    api, productId=finished["id"], planQty=plan["qty"],
                    salesOrderId=so["id"],
                )
                await api.ok(
                    "POST", f"/api/v1/work-orders/{wo['id']}/issue-material",
                    json={
                        "warehouseId": warehouse_id,
                        "lines": [{"productId": component["id"], "qty": plan["issue"]}],
                    },
                )
                created.append({"so": so, "wo": wo, "plan": plan})

            draft = await _report(
                api, "ORDER_MARGIN",
                dateFrom=_iso(0), dateTo=_iso(0),
                filters={"customerId": cid},
            )
            assert draft["rows"] == [], "草稿单默认不计入毛利"

            data = await _report(
                api, "ORDER_MARGIN",
                dateFrom=_iso(0), dateTo=_iso(0),
                filters={"customerId": cid, "includeDraft": 1},
            )
            rows = {row["soNo"]: row for row in data["rows"]}
            assert len(rows) == 2, rows

            good = rows[created[0]["so"]["soNo"]]
            assert _d(good["revenue"]) == Decimal("1000.00")
            assert _d(good["materialCost"]) == Decimal("120.00"), "20 × 6"
            assert _d(good["totalCost"]) == Decimal("120.00")
            assert _d(good["grossProfit"]) == Decimal("880.00")
            assert _d(good["grossMargin"]) == Decimal("88.00")
            assert _d(good["costRate"]) == Decimal("12.00")
            assert good["isLoss"] is False and good["lossLabel"] == "正常"

            bad = rows[created[1]["so"]["soNo"]]
            assert _d(bad["revenue"]) == Decimal("100.00")
            assert _d(bad["totalCost"]) == Decimal("120.00"), "20 × 6"
            assert _d(bad["grossProfit"]) == Decimal("-20.00")
            assert bad["isLoss"] is True and bad["lossLabel"] == "亏损"

            summary = data["summary"]
            assert summary["orderCount"] == 2
            assert _d(summary["revenue"]) == Decimal("1100.00")
            assert _d(summary["totalCost"]) == Decimal("240.00")
            assert _d(summary["grossProfit"]) == Decimal("860.00")
            assert summary["lossCount"] == 1
            assert _d(summary["grossMargin"]) == Decimal("78.18"), "860 ÷ 1100"

            loss_only = await _report(
                api, "ORDER_MARGIN",
                dateFrom=_iso(0), dateTo=_iso(0),
                filters={"customerId": cid, "onlyLoss": 1, "includeDraft": 1},
            )
            assert [row["soNo"] for row in loss_only["rows"]] == [bad["soNo"]]
            assert loss_only["summary"]["lossCount"] == 1
            assert loss_only["summary"]["orderCount"] == 1

            # 阈值：毛利率 < 90 才判亏损 → 两单都算亏损
            strict = await _report(
                api, "ORDER_MARGIN",
                dateFrom=_iso(0), dateTo=_iso(0),
                filters={"customerId": cid, "marginThreshold": 90, "includeDraft": 1},
            )
            assert strict["summary"]["lossCount"] == 2
            assert _d(strict["summary"]["marginThreshold"]) == Decimal("90")

    run(scenario())
