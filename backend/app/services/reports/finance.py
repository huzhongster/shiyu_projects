"""财务类报表：RPT-15 订单毛利 / RPT-16 应收账龄 / RPT-17 应付账龄 / RPT-18 客户对账单。

口径（PRD-09 / PRD-05）
----------------------
* **账龄**（RPT-16/17）：余额 = ``amount − settled_amount``，只统计
  ``OPEN`` / ``PARTIAL`` 且单据日期不晚于「数据截止日」；分档按
  「到期日（缺失退化为单据日期）→ 截止日」的天数落入 0-30 / 31-60 / 61-90 / 90+，
  天数 ≤ 0 视为**未到期**，只进 0-30 档、不计入超期金额。
* **对账单**（RPT-18）：与 :class:`StatementService` 完全同口径 ——
  ``期末 = 期初 + 本期新增 − 本期核销``；本期新增取期间内凭证 ``amount``
  （退货是负数凭证，天然冲减），核销取 ``settled_amount``；收款额取期间内
  已生效收款单，仅作辅助列，不参与期末余额计算。
* **订单毛利**（RPT-15）：直接复用 :class:`CostService` 的五类成本归集，
  收入取销售订单金额 ``total_amount``，``毛利率 = 毛利 ÷ 收入``。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import and_, func, or_, select

from app.models.finance import FinanceDoc, FinanceInvoice, StatementDoc
from app.models.master import Customer, Supplier
from app.models.sales import SalesOrder
from app.services.base import ZERO, dec
from app.services.cost_service import DEFAULT_MARGIN_THRESHOLD, CostService
from app.services.finance_service import (
    AGING_BUCKETS,
    DOC_STATUS_LABELS,
    STATEMENT_STATUS_LABELS,
)
from app.services.reports.common import (
    Column,
    ReportContext,
    ReportResult,
    as_bool,
    pct,
    safe_div,
)

#: 参与账龄的凭证状态（已结清/已作废/坏账都不再占用账期）
AGING_STATUSES = ("OPEN", "PARTIAL")

#: 销售订单状态（PRD-07 SM-001 状态机）
SO_STATUS_LABELS = {
    "DRAFT": "草稿",
    "PENDING_AUDIT": "待审核",
    "AUDITED": "已审核",
    "PARTIALLY_EXECUTED": "部分执行",
    "CLOSED": "已关闭",
    "REJECTED": "已驳回",
    "CANCELLED": "已取消",
    "DELETED": "已删除",
}

#: 凭证来源分类（RPT-18 的「发货 / 退货 / 其他」三列）
SOURCE_GROUPS = {
    "SHIPMENT": "shipment",
    "SALES_RETURN": "return",
    "PURCHASE_RECEIPT": "other",
    "PURCHASE_RETURN": "other",
    "MANUAL": "other",
}

DIRECTION_LABELS = {"AR": "应收", "AP": "应付"}


# --------------------------------------------------------------------------- 工具
def _as_date(value: Any, default: dt.date) -> dt.date:
    if value in (None, ""):
        return default
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return default


def _as_of(ctx: ReportContext) -> dt.date:
    """数据截止日：优先 ``asOf`` 筛选，默认取报表区间右端。"""
    return _as_date(ctx.request.get("asOf"), ctx.request.date_to)


def _bucket_of(days: int) -> str:
    for key, _label, _low, high in AGING_BUCKETS:
        if high is None or days <= high:
            return key
    return AGING_BUCKETS[-1][0]


def _partner_filter(ctx: ReportContext, *, key: str) -> list[int]:
    ids = ctx.request.ids(key)
    if not ids and key != "partnerId":
        ids = ctx.request.ids("partnerId")
    return ids


async def _customer_meta(ctx: ReportContext) -> dict[int, dict]:
    rows = (
        await ctx.session.execute(
            select(Customer.id, Customer.code, Customer.name, Customer.credit_limit).where(
                Customer.tenant_id == ctx.tenant_id,
                Customer.is_deleted == 0,
            )
        )
    ).all()
    return {
        int(cid): {"code": code, "name": name, "creditLimit": dec(limit)}
        for cid, code, name, limit in rows
    }


async def _supplier_meta(ctx: ReportContext) -> dict[int, dict]:
    rows = (
        await ctx.session.execute(
            select(Supplier.id, Supplier.code, Supplier.name).where(
                Supplier.tenant_id == ctx.tenant_id,
                Supplier.is_deleted == 0,
            )
        )
    ).all()
    return {int(sid): {"code": code, "name": name} for sid, code, name in rows}


# --------------------------------------------------------------------------- 账龄
class _AgingReport:
    """应收/应付账龄（RPT-16 / RPT-17）共用实现，差异只在方向与额度列。"""

    code = ""
    name = ""
    group = "财务"
    direction = "AR"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        as_of = _as_of(ctx)
        is_ar = self.direction == "AR"

        stmt = select(FinanceInvoice).where(
            FinanceInvoice.tenant_id == ctx.tenant_id,
            FinanceInvoice.is_deleted == 0,
            FinanceInvoice.direction == self.direction,
            FinanceInvoice.status.in_(AGING_STATUSES),
            or_(FinanceInvoice.doc_date.is_(None), FinanceInvoice.doc_date <= as_of),
        )
        partner_ids = _partner_filter(ctx, key="customerId" if is_ar else "supplierId")
        if partner_ids:
            stmt = stmt.where(FinanceInvoice.partner_id.in_(partner_ids))
        invoices = list((await ctx.session.execute(stmt)).scalars().all())

        customers = await _customer_meta(ctx) if is_ar else {}
        suppliers = {} if is_ar else await _supplier_meta(ctx)

        slots: dict[int, dict] = {}
        bucket_totals = {key: ZERO for key, _, _, _ in AGING_BUCKETS}
        for row in invoices:
            balance = dec(row.amount) - dec(row.settled_amount)
            if balance == ZERO:
                continue
            partner_id = int(row.partner_id or 0)
            base = row.due_date or row.doc_date or as_of
            days = (as_of - base).days
            key = _bucket_of(days)
            slot = slots.setdefault(
                partner_id,
                {
                    "partnerId": row.partner_id,
                    "partnerName": row.partner_name,
                    "invoiceCount": 0,
                    **{bucket: ZERO for bucket, _, _, _ in AGING_BUCKETS},
                    "total": ZERO,
                    "overdueAmount": ZERO,
                    "notDueAmount": ZERO,
                    "maxOverdueDays": 0,
                    "oldestInvoiceNo": None,
                },
            )
            slot[key] += balance
            slot["total"] += balance
            slot["invoiceCount"] += 1
            bucket_totals[key] += balance
            if days > 0:
                slot["overdueAmount"] += balance
                if days > slot["maxOverdueDays"]:
                    slot["maxOverdueDays"] = days
                    slot["oldestInvoiceNo"] = row.doc_no
            else:
                slot["notDueAmount"] += balance

        rows: list[dict] = []
        for partner_id, slot in slots.items():
            meta = customers.get(partner_id) if is_ar else suppliers.get(partner_id)
            data = {
                "partnerCode": (meta or {}).get("code") or "-",
                "partnerName": slot["partnerName"] or (meta or {}).get("name") or "-",
                "invoiceCount": slot["invoiceCount"],
                **{
                    bucket: round(float(slot[bucket]), 2)
                    for bucket, _, _, _ in AGING_BUCKETS
                },
                "total": round(float(slot["total"]), 2),
                "overdueAmount": round(float(slot["overdueAmount"]), 2),
                "notDueAmount": round(float(slot["notDueAmount"]), 2),
                "maxOverdueDays": slot["maxOverdueDays"],
                "oldestInvoiceNo": slot["oldestInvoiceNo"] or "-",
                "overdueRate": pct(slot["overdueAmount"], slot["total"], 2),
            }
            if is_ar:
                limit = dec((meta or {}).get("creditLimit") or 0)
                used = dec(slot["total"])
                over = limit > ZERO and used > limit
                data.update(
                    {
                        "creditLimit": round(float(limit), 2),
                        "creditUsed": round(float(used), 2),
                        "creditUsage": pct(used, limit, 2) if limit > ZERO else 0.0,
                        "creditStatus": "超限" if over else ("未设额度" if limit <= ZERO else "正常"),
                    }
                )
            rows.append(data)
        rows.sort(key=lambda item: item["total"], reverse=True)

        total = sum((dec(row["total"]) for row in rows), ZERO)
        overdue = sum((dec(row["overdueAmount"]) for row in rows), ZERO)
        not_due = sum((dec(row["notDueAmount"]) for row in rows), ZERO)
        max_days = max((int(row["maxOverdueDays"]) for row in rows), default=0)
        label = DIRECTION_LABELS[self.direction]

        columns = [
            Column("partnerCode", f"{'客户' if is_ar else '供应商'}编号", width=110, fixed=True),
            Column("partnerName", f"{'客户' if is_ar else '供应商'}名称", width=180),
            Column("invoiceCount", "未清单据", "number", width=90, align="right", summable=True),
        ]
        for key, bucket_label, _low, _high in AGING_BUCKETS:
            columns.append(
                Column(key, bucket_label, "money", width=110, align="right", summable=True)
            )
        columns.extend(
            [
                Column("total", f"{label}余额", "money", width=120, align="right", summable=True),
                Column("overdueAmount", "超期金额", "money", width=120, align="right",
                       summable=True),
                Column("notDueAmount", "未到期金额", "money", width=120, align="right",
                       summable=True),
                Column("overdueRate", "超期占比", "percent", width=100, align="right"),
                Column("maxOverdueDays", "最长超期", "number", unit="天", width=100, align="right"),
                Column("oldestInvoiceNo", "最久未清单据", width=150),
            ]
        )
        if is_ar:
            columns.extend(
                [
                    Column("creditLimit", "信用额度", "money", width=120, align="right"),
                    Column("creditUsed", "已用额度", "money", width=120, align="right"),
                    Column("creditUsage", "额度占用", "percent", width=100, align="right"),
                    Column("creditStatus", "额度状态", "tag", width=100),
                ]
            )

        kpis = [
            {"key": "total", "label": f"{label}余额", "value": round(float(total), 2),
             "unit": "元", "tone": "brand"},
            {"key": "overdueAmount", "label": "超期金额", "value": round(float(overdue), 2),
             "unit": "元", "tone": "warning"},
            {"key": "notDueAmount", "label": "未到期金额", "value": round(float(not_due), 2),
             "unit": "元"},
            {"key": "partnerCount", "label": f"{'客户' if is_ar else '供应商'}数",
             "value": len(rows), "unit": "家"},
            {"key": "maxOverdueDays", "label": "最长超期", "value": max_days, "unit": "天"},
        ]
        categories = [bucket_label for _, bucket_label, _, _ in AGING_BUCKETS]
        chart = {
            "type": "bar",
            "categories": categories,
            "series": [
                {
                    "name": f"{label}余额",
                    "type": "bar",
                    "data": [round(float(bucket_totals[key]), 2) for key, _, _, _ in AGING_BUCKETS],
                    "unit": "元",
                    "axis": 0,
                }
            ],
        }
        return ReportResult(
            columns=columns,
            rows=rows,
            kpis=kpis,
            chart=chart,
            summary={
                "direction": self.direction,
                "asOf": as_of.isoformat(),
                "partnerCount": len(rows),
                "invoiceCount": sum(int(row["invoiceCount"]) for row in rows),
                "total": round(float(total), 2),
                "overdueAmount": round(float(overdue), 2),
                "notDueAmount": round(float(not_due), 2),
                "overdueRate": pct(overdue, total, 2),
                **{
                    key: round(float(bucket_totals[key]), 2)
                    for key, _, _, _ in AGING_BUCKETS
                },
                "maxOverdueDays": max_days,
            },
            meta={
                "asOf": as_of.isoformat(),
                "caliber": "余额 = 凭证金额 − 已核销；截止日之后开出的凭证不计入",
                "buckets": [
                    {"key": key, "label": bucket_label}
                    for key, bucket_label, _, _ in AGING_BUCKETS
                ],
            },
        )


class ArAgingReport(_AgingReport):
    code = "AR_AGING"
    name = "应收账龄"
    group = "财务"
    direction = "AR"


class ApAgingReport(_AgingReport):
    code = "AP_AGING"
    name = "应付账龄"
    group = "财务"
    direction = "AP"


# --------------------------------------------------------------------------- 对账单
class CustomerStatementReport:
    """客户对账单汇总（RPT-18）：客户 × 期间的发货 / 退货 / 核销 / 余额。"""

    code = "CUSTOMER_STATEMENT"
    name = "客户对账单"
    group = "财务"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        start, end = req.date_from, req.date_to

        stmt = select(FinanceInvoice).where(
            FinanceInvoice.tenant_id == ctx.tenant_id,
            FinanceInvoice.is_deleted == 0,
            FinanceInvoice.direction == "AR",
            FinanceInvoice.status != "CANCELLED",
            or_(FinanceInvoice.doc_date.is_(None), FinanceInvoice.doc_date <= end),
        )
        customer_ids = _partner_filter(ctx, key="customerId")
        if customer_ids:
            stmt = stmt.where(FinanceInvoice.partner_id.in_(customer_ids))
        invoices = list((await ctx.session.execute(stmt)).scalars().all())

        receipt_rows = (
            await ctx.session.execute(
                select(FinanceDoc.partner_id, func.coalesce(func.sum(FinanceDoc.amount), 0))
                .where(
                    FinanceDoc.tenant_id == ctx.tenant_id,
                    FinanceDoc.is_deleted == 0,
                    FinanceDoc.direction == "RECEIPT",
                    FinanceDoc.status == "CONFIRMED",
                    FinanceDoc.doc_date >= start,
                    FinanceDoc.doc_date <= end,
                )
                .group_by(FinanceDoc.partner_id)
            )
        ).all()
        receipts = {int(pid or 0): dec(amount) for pid, amount in receipt_rows}

        statements = {
            int(row.partner_id or 0): row
            for row in (
                await ctx.session.execute(
                    select(StatementDoc).where(
                        StatementDoc.tenant_id == ctx.tenant_id,
                        StatementDoc.is_deleted == 0,
                        StatementDoc.direction == "AR",
                        StatementDoc.period_start == start,
                        StatementDoc.period_end == end,
                    )
                )
            )
            .scalars()
            .all()
        }

        customers = await _customer_meta(ctx)
        slots: dict[int, dict] = {}
        for row in invoices:
            partner_id = int(row.partner_id or 0)
            doc_date = row.doc_date or end
            slot = slots.setdefault(
                partner_id,
                {
                    "partnerId": row.partner_id,
                    "partnerName": row.partner_name,
                    "openingBalance": ZERO,
                    "shipmentAmount": ZERO,
                    "returnAmount": ZERO,
                    "otherAmount": ZERO,
                    "periodAmount": ZERO,
                    "settledAmount": ZERO,
                    "invoiceCount": 0,
                },
            )
            if doc_date < start:
                slot["openingBalance"] += dec(row.amount) - dec(row.settled_amount)
                continue
            group = SOURCE_GROUPS.get(str(row.source_type or "").upper(), "other")
            amount = dec(row.amount)
            slot["periodAmount"] += amount
            slot["settledAmount"] += dec(row.settled_amount)
            slot["invoiceCount"] += 1
            if group == "shipment":
                slot["shipmentAmount"] += amount
            elif group == "return":
                slot["returnAmount"] += amount
            else:
                slot["otherAmount"] += amount
        for partner_id, amount in receipts.items():
            slot = slots.setdefault(
                partner_id,
                {
                    "partnerId": partner_id,
                    "partnerName": (customers.get(partner_id) or {}).get("name"),
                    "openingBalance": ZERO,
                    "shipmentAmount": ZERO,
                    "returnAmount": ZERO,
                    "otherAmount": ZERO,
                    "periodAmount": ZERO,
                    "settledAmount": ZERO,
                    "invoiceCount": 0,
                },
            )
            slot["receiptAmount"] = amount

        rows: list[dict] = []
        for partner_id, slot in slots.items():
            meta = customers.get(partner_id) or {}
            statement = statements.get(partner_id)
            closing = slot["openingBalance"] + slot["periodAmount"] - slot["settledAmount"]
            rows.append(
                {
                    "customerCode": meta.get("code") or "-",
                    "customerName": slot["partnerName"] or meta.get("name") or "-",
                    "openingBalance": round(float(slot["openingBalance"]), 2),
                    "shipmentAmount": round(float(slot["shipmentAmount"]), 2),
                    "returnAmount": round(float(slot["returnAmount"]), 2),
                    "otherAmount": round(float(slot["otherAmount"]), 2),
                    "periodAmount": round(float(slot["periodAmount"]), 2),
                    "settledAmount": round(float(slot["settledAmount"]), 2),
                    "receiptAmount": round(float(slot.get("receiptAmount") or ZERO), 2),
                    "closingBalance": round(float(closing), 2),
                    "invoiceCount": slot["invoiceCount"],
                    "statementNo": statement.statement_no if statement else "-",
                    "statementStatusLabel": (
                        STATEMENT_STATUS_LABELS.get(statement.status, statement.status)
                        if statement
                        else "未生成"
                    ),
                    "reconciled": abs(
                        float(closing)
                        - float(slot["openingBalance"])
                        - float(slot["periodAmount"])
                        + float(slot["settledAmount"])
                    ) <= 0.01,
                }
            )
        rows.sort(key=lambda item: item["closingBalance"], reverse=True)

        def _sum(key: str) -> float:
            return round(sum(float(row[key]) for row in rows), 2)

        totals = {
            key: _sum(key)
            for key in (
                "openingBalance", "shipmentAmount", "returnAmount", "otherAmount",
                "periodAmount", "settledAmount", "receiptAmount", "closingBalance",
            )
        }
        columns = [
            Column("customerCode", "客户编号", width=110, fixed=True),
            Column("customerName", "客户名称", width=180),
            Column("openingBalance", "期初余额", "money", width=115, align="right",
                   summable=True),
            Column("shipmentAmount", "本期发货", "money", width=115, align="right",
                   summable=True),
            Column("returnAmount", "本期退货", "money", width=115, align="right",
                   summable=True),
            Column("otherAmount", "其他调整", "money", width=115, align="right",
                   summable=True),
            Column("periodAmount", "本期新增", "money", width=115, align="right",
                   summable=True),
            Column("settledAmount", "本期核销", "money", width=115, align="right",
                   summable=True),
            Column("receiptAmount", "本期收款", "money", width=115, align="right",
                   summable=True),
            Column("closingBalance", "期末余额", "money", width=120, align="right",
                   summable=True),
            Column("invoiceCount", "单据笔数", "number", width=90, align="right",
                   summable=True),
            Column("statementNo", "对账单号", width=140),
            Column("statementStatusLabel", "对账状态", "tag", width=100),
        ]
        kpis = [
            {"key": "shipmentAmount", "label": "本期发货", "value": totals["shipmentAmount"],
             "unit": "元", "tone": "brand"},
            {"key": "returnAmount", "label": "本期退货", "value": totals["returnAmount"],
             "unit": "元"},
            {"key": "settledAmount", "label": "本期核销", "value": totals["settledAmount"],
             "unit": "元"},
            {"key": "closingBalance", "label": "期末应收", "value": totals["closingBalance"],
             "unit": "元", "tone": "warning"},
            {"key": "customerCount", "label": "客户数", "value": len(rows), "unit": "家"},
        ]
        chart = {
            "type": "bar",
            "categories": [row["customerName"] for row in rows[:10]],
            "series": [
                {"name": "本期发货", "type": "bar", "axis": 0, "unit": "元",
                 "data": [row["shipmentAmount"] for row in rows[:10]]},
                {"name": "期末余额", "type": "bar", "axis": 0, "unit": "元",
                 "data": [row["closingBalance"] for row in rows[:10]]},
            ],
        }
        return ReportResult(
            columns=columns,
            rows=rows,
            kpis=kpis,
            chart=chart,
            summary={
                "periodStart": start.isoformat(),
                "periodEnd": end.isoformat(),
                "customerCount": len(rows),
                **totals,
                "reconciled": all(row["reconciled"] for row in rows),
                "statementCount": sum(1 for row in rows if row["statementNo"] != "-"),
            },
            meta={
                "caliber": "期末 = 期初 + 本期新增 − 本期核销；退货为负数凭证",
                "sourceGroups": {"shipment": "销售出库", "return": "销售退货",
                                 "other": "其他来源"},
                "docStatusLabels": DOC_STATUS_LABELS,
            },
        )


# --------------------------------------------------------------------------- 订单毛利
class OrderMarginReport:
    """订单毛利表（RPT-15）：收入、五类成本、毛利与毛利率。"""

    code = "ORDER_MARGIN"
    name = "订单毛利表"
    group = "成本"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        cost = CostService(ctx.session)
        threshold = dec(req.get("marginThreshold") or DEFAULT_MARGIN_THRESHOLD)
        only_loss = as_bool(req.get("onlyLoss"))
        include_draft = as_bool(req.get("includeDraft"))

        stmt = select(SalesOrder.id).where(
            SalesOrder.tenant_id == ctx.tenant_id,
            SalesOrder.is_deleted == 0,
            SalesOrder.status.notin_(("CANCELLED", "DELETED", "REJECTED")),
            # 下单日期缺失的历史单据退化为「创建时间」参与区间筛选
            or_(
                and_(
                    SalesOrder.order_date.isnot(None),
                    SalesOrder.order_date >= req.date_from,
                    SalesOrder.order_date <= req.date_to,
                ),
                and_(
                    SalesOrder.order_date.is_(None),
                    SalesOrder.created_at >= req.start,
                    SalesOrder.created_at < req.end,
                ),
            ),
        )
        if not include_draft:
            stmt = stmt.where(SalesOrder.status != "DRAFT")
        customer_ids = _partner_filter(ctx, key="customerId")
        if customer_ids:
            stmt = stmt.where(SalesOrder.customer_id.in_(customer_ids))
        keyword = req.text("keyword")
        if keyword:
            stmt = stmt.where(SalesOrder.so_no.like(f"%{keyword}%"))
        order_ids = list((await ctx.session.execute(stmt.order_by(SalesOrder.id))).scalars().all())

        rows: list[dict] = []
        for order_id in order_ids:
            computed = await cost.order_cost(int(order_id))
            is_loss = dec(computed["grossMargin"]) < threshold
            if only_loss and not is_loss:
                continue
            rows.append(
                {
                    "soId": computed["soId"],
                    "soNo": computed["soNo"],
                    "customerName": computed["customerName"] or "-",
                    "orderDate": computed["orderDate"] or "-",
                    "statusLabel": SO_STATUS_LABELS.get(
                        str(computed["status"] or ""), str(computed["status"] or "")
                    ),
                    "revenue": round(float(dec(computed["revenue"])), 2),
                    "materialCost": round(float(dec(computed["materialCost"])), 2),
                    "laborCost": round(float(dec(computed["laborCost"])), 2),
                    "outsourceCost": round(float(dec(computed["outsourceCost"])), 2),
                    "overheadCost": round(float(dec(computed["overheadCost"])), 2),
                    "scrapCost": round(float(dec(computed["scrapCost"])), 2),
                    "totalCost": round(float(dec(computed["totalCost"])), 2),
                    "grossProfit": round(float(dec(computed["grossProfit"])), 2),
                    "grossMargin": round(float(dec(computed["grossMargin"])), 2),
                    "costRate": pct(computed["totalCost"], computed["revenue"], 2),
                    "isLoss": is_loss,
                    "lossLabel": "亏损" if is_loss else "正常",
                    "stageLabel": computed["stageLabel"],
                }
            )
        sortable = {
            "revenue", "materialCost", "laborCost", "outsourceCost", "overheadCost",
            "scrapCost", "totalCost", "grossProfit", "grossMargin", "costRate",
        }
        sort_field = req.sort_field if req.sort_field in sortable else "grossProfit"
        reverse = req.sort_dir != "asc" if req.sort_field else True
        rows.sort(key=lambda item: item.get(sort_field) or 0, reverse=reverse)

        totals = {
            key: round(sum(float(row[key]) for row in rows), 2)
            for key in (
                "revenue", "materialCost", "laborCost", "outsourceCost",
                "overheadCost", "scrapCost", "totalCost", "grossProfit",
            )
        }
        loss_count = sum(1 for row in rows if row["isLoss"])
        gross_margin = pct(totals["grossProfit"], totals["revenue"], 2)

        columns = [
            Column("soNo", "订单号", width=150, fixed=True),
            Column("customerName", "客户", width=170),
            Column("orderDate", "下单日期", "date", width=110),
            Column("statusLabel", "订单状态", "tag", width=100),
            Column("revenue", "收入", "money", width=120, align="right", summable=True),
            Column("materialCost", "材料成本", "money", width=120, align="right", summable=True),
            Column("laborCost", "加工成本", "money", width=120, align="right", summable=True),
            Column("outsourceCost", "外协成本", "money", width=120, align="right", summable=True),
            Column("overheadCost", "制造费用", "money", width=120, align="right", summable=True),
            Column("scrapCost", "报废损失", "money", width=120, align="right", summable=True),
            Column("totalCost", "成本合计", "money", width=120, align="right", summable=True),
            Column("grossProfit", "毛利", "money", width=120, align="right", summable=True),
            Column("grossMargin", "毛利率", "percent", width=100, align="right"),
            Column("costRate", "成本率", "percent", width=100, align="right"),
            Column("lossLabel", "盈亏", "tag", width=90),
            Column("stageLabel", "成本状态", "tag", width=110),
        ]
        kpis = [
            {"key": "revenue", "label": "订单收入", "value": totals["revenue"], "unit": "元",
             "tone": "brand"},
            {"key": "totalCost", "label": "成本合计", "value": totals["totalCost"], "unit": "元"},
            {"key": "grossProfit", "label": "毛利", "value": totals["grossProfit"], "unit": "元",
             "tone": "brand"},
            {"key": "grossMargin", "label": "毛利率", "value": gross_margin, "unit": "%",
             "tone": "warning" if gross_margin < 0 else "brand"},
            {"key": "lossCount", "label": "亏损订单", "value": loss_count, "unit": "单"},
        ]
        top = sorted(rows, key=lambda item: item["grossProfit"], reverse=True)[:10]
        chart = {
            "type": "bar",
            "categories": [row["soNo"] for row in top],
            "series": [
                {"name": "收入", "type": "bar", "axis": 0, "unit": "元",
                 "data": [row["revenue"] for row in top]},
                {"name": "成本", "type": "bar", "axis": 0, "unit": "元",
                 "data": [row["totalCost"] for row in top]},
                {"name": "毛利", "type": "line", "axis": 0, "unit": "元",
                 "data": [row["grossProfit"] for row in top]},
            ],
        }
        return ReportResult(
            columns=columns,
            rows=rows,
            kpis=kpis,
            chart=chart,
            summary={
                "orderCount": len(rows),
                **totals,
                "grossMargin": gross_margin,
                "lossCount": loss_count,
                "lossRate": pct(loss_count, len(rows), 2),
                "marginThreshold": float(threshold),
                "avgCost": round(safe_div(totals["totalCost"], len(rows), 2), 2),
            },
            meta={
                "caliber": "收入取订单金额；材料=领料−退料，加工=报工工资，"
                           "外协=已回货金额，制造费用=规则分摊，报废=已批准损失",
                "costTypes": ["MATERIAL", "LABOR", "OUTSOURCE", "OVERHEAD", "SCRAP"],
                "marginThreshold": float(threshold),
            },
        )


__all__ = ["ApAgingReport", "ArAgingReport", "CustomerStatementReport", "OrderMarginReport"]
