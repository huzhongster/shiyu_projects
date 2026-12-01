"""库存类报表：进销存报表、库存账龄分析。

口径（PRD-06 §5.3）：``期末 = 期初 + 入库 − 出库``，容差 0.01；
``周转率 = 出库数量 ÷ ((期初 + 期末) / 2)``。
入库/出库以库存流水 :class:`StockTxn.direction` 符号为准，``biz_type`` 仅用于分类展示。

账龄报表（WM-034）复用 :mod:`app.services.inventory_analysis_service` 的
FIFO 队列分解，保证页面与报表口径完全一致。
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import case, func, select

from app.models.master import Product
from app.models.stock import StockBalance, StockTxn
from app.services.base import dec
from app.services.inventory_analysis_service import aging_rows, parse_aging_buckets
from app.services.reports.common import (
    Column,
    ReportContext,
    ReportResult,
    bucket_label,
    pct,
    safe_div,
)

IN_BIZ_LABELS = {
    "PUR_IN": "采购入库",
    "PROD_IN": "生产入库",
    "FINISHED_IN": "生产入库",
    "SALES_RETURN": "销售退货",
    "IN_MANUAL": "手工入库",
    "STOCKTAKE": "盘点调整",
}
OUT_BIZ_LABELS = {
    "SALES_OUT": "销售出库",
    "PUR_RETURN": "采购退货",
    "OUT_MANUAL": "手工出库",
    "PROD_OUT": "生产领料",
    "STOCKTAKE": "盘点调整",
}

TOLERANCE = 0.01


class InvStockReport:
    code = "INV_STOCK"
    name = "进销存报表"
    group = "库存"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        lookups = await ctx.lookups()
        start, end = req.start, req.end

        base = [StockTxn.tenant_id == ctx.tenant_id]
        warehouse_ids = req.ids("warehouseIds") or req.ids("warehouseId")
        if warehouse_ids:
            base.append(StockTxn.warehouse_id.in_(warehouse_ids))
        product_ids = req.ids("productId")
        if product_ids:
            base.append(StockTxn.product_id.in_(product_ids))

        incoming = case((StockTxn.direction > 0, StockTxn.qty), else_=0)
        outgoing = case((StockTxn.direction < 0, func.abs(StockTxn.qty)), else_=0)
        in_amount = case((StockTxn.direction > 0, func.abs(StockTxn.amount)), else_=0)
        out_amount = case((StockTxn.direction < 0, func.abs(StockTxn.amount)), else_=0)

        period_rows = (
            await ctx.session.execute(
                select(
                    StockTxn.product_id,
                    func.coalesce(func.sum(incoming), 0),
                    func.coalesce(func.sum(outgoing), 0),
                    func.coalesce(func.sum(in_amount), 0),
                    func.coalesce(func.sum(out_amount), 0),
                )
                .where(*base, StockTxn.occurred_at >= start, StockTxn.occurred_at < end)
                .group_by(StockTxn.product_id)
            )
        ).all()

        opening_rows = (
            await ctx.session.execute(
                select(
                    StockTxn.product_id,
                    func.coalesce(func.sum(StockTxn.direction * StockTxn.qty), 0),
                )
                .where(*base, StockTxn.occurred_at < start)
                .group_by(StockTxn.product_id)
            )
        ).all()

        balance_rows = (
            await ctx.session.execute(
                select(StockBalance.product_id, func.coalesce(func.sum(StockBalance.qty), 0),
                       func.coalesce(func.sum(StockBalance.qty * StockBalance.avg_cost), 0))
                .where(StockBalance.tenant_id == ctx.tenant_id)
                .group_by(StockBalance.product_id)
            )
        ).all()

        opening = {row[0]: float(dec(row[1])) for row in opening_rows}
        balances = {row[0]: (float(dec(row[1])), float(dec(row[2]))) for row in balance_rows}
        standard_cost = {
            pid: float(dec(cost))
            for pid, cost in (
                await ctx.session.execute(
                    select(Product.id, Product.standard_cost).where(Product.tenant_id == ctx.tenant_id)
                )
            ).all()
        }

        rows: list[dict] = []
        product_ids_all = set(opening) | {row[0] for row in period_rows} | set(balances)
        for product_id in sorted(product_ids_all):
            period = next((row for row in period_rows if row[0] == product_id), None)
            in_qty = float(dec(period[1])) if period else 0.0
            out_qty = float(dec(period[2])) if period else 0.0
            in_amt = float(dec(period[3])) if period else 0.0
            out_amt = float(dec(period[4])) if period else 0.0
            open_qty = opening.get(product_id, 0.0)
            close_qty = open_qty + in_qty - out_qty

            unit_cost = (in_amt / in_qty) if in_qty else standard_cost.get(product_id, 0.0)
            if not unit_cost and balances.get(product_id):
                bal_qty = balances[product_id][0]
                unit_cost = (balances[product_id][1] / bal_qty) if bal_qty else 0.0
            open_amt = open_qty * unit_cost
            close_amt = open_amt + in_amt - out_amt
            turnover = safe_div(out_qty, (open_qty + close_qty) / 2, 2) if (open_qty + close_qty) else 0.0

            # 与实时库存余额核对（恒等式校验）
            bal_qty = balances.get(product_id, (0.0, 0.0))[0]
            diff = round(close_qty - bal_qty, 4) if bal_qty or close_qty else 0.0
            trial_ok = abs(diff) <= TOLERANCE

            meta = lookups.products.get(product_id, {})
            rows.append({
                "productId": product_id,
                "productCode": meta.get("code") or "-",
                "productName": meta.get("name") or "-",
                "productSpec": meta.get("spec") or "-",
                "unitName": meta.get("unit") or "",
                "openingQty": round(open_qty, 4),
                "inQty": round(in_qty, 4),
                "outQty": round(out_qty, 4),
                "closingQty": round(close_qty, 4),
                "openingAmount": round(open_amt, 2),
                "inAmount": round(in_amt, 2),
                "outAmount": round(out_amt, 2),
                "closingAmount": round(close_amt, 2),
                "turnoverRate": round(turnover, 2),
                "balanceQty": round(bal_qty, 4),
                "checkDiff": diff,
                "trialBalanceOk": trial_ok,
                "checkLabel": "一致" if trial_ok else f"差异 {diff}",
            })
        rows.sort(key=lambda r: r["closingAmount"], reverse=True)

        # ---- 按月趋势（入库/出库数量）
        trend_rows = (
            await ctx.session.execute(
                select(StockTxn.occurred_at, incoming, outgoing)
                .where(*base, StockTxn.occurred_at >= start, StockTxn.occurred_at < end)
            )
        ).all()
        trend: dict[str, dict] = {}
        for occurred_at, in_qty, out_qty in trend_rows:
            if occurred_at is None:
                continue
            key = bucket_label(occurred_at, req.granularity)
            slot = trend.setdefault(key, {"in": 0.0, "out": 0.0})
            slot["in"] += float(dec(in_qty))
            slot["out"] += float(dec(out_qty))
        categories = sorted(trend)

        total_opening_amount = sum(r["openingAmount"] for r in rows)
        total_in_amount = sum(r["inAmount"] for r in rows)
        total_out_amount = sum(r["outAmount"] for r in rows)
        total_closing_amount = sum(r["closingAmount"] for r in rows)
        avg_turnover = round(sum(r["turnoverRate"] for r in rows) / len(rows), 2) if rows else 0.0
        mismatched = sum(1 for r in rows if not r["trialBalanceOk"])

        kpis = [
            {"key": "openingAmount", "label": "期初金额", "value": round(total_opening_amount, 2),
             "unit": "元"},
            {"key": "inAmount", "label": "入库金额", "value": round(total_in_amount, 2), "unit": "元",
             "tone": "brand"},
            {"key": "outAmount", "label": "出库金额", "value": round(total_out_amount, 2), "unit": "元"},
            {"key": "closingAmount", "label": "期末金额", "value": round(total_closing_amount, 2),
             "unit": "元", "tone": "brand"},
            {"key": "turnoverRate", "label": "平均周转率", "value": avg_turnover, "unit": "次"},
        ]
        chart = {
            "type": "line",
            "categories": categories,
            "series": [
                {"name": "入库", "type": "bar", "data": [round(trend[c]["in"], 2) for c in categories],
                 "unit": "件", "axis": 0, "stack": "flow"},
                {"name": "出库", "type": "bar", "data": [round(trend[c]["out"], 2) for c in categories],
                 "unit": "件", "axis": 0, "stack": "flow",
                 "dataNegative": True},
            ],
        }
        columns = [
            Column("productCode", "产品编号", width=110, fixed=True),
            Column("productName", "产品名称", width=180),
            Column("productSpec", "规格", width=120),
            Column("unitName", "单位", width=70),
            Column("openingQty", "期初数量", "number", width=100, align="right", summable=True),
            Column("inQty", "入库数量", "number", width=100, align="right", summable=True),
            Column("outQty", "出库数量", "number", width=100, align="right", summable=True),
            Column("closingQty", "期末数量", "number", width=100, align="right", summable=True),
            Column("openingAmount", "期初金额", "money", width=110, align="right", summable=True),
            Column("inAmount", "入库金额", "money", width=110, align="right", summable=True),
            Column("outAmount", "出库金额", "money", width=110, align="right", summable=True),
            Column("closingAmount", "期末金额", "money", width=110, align="right", summable=True),
            Column("turnoverRate", "周转率", "number", width=90, align="right"),
            Column("checkLabel", "恒等校验", "tag", width=110),
        ]
        return ReportResult(
            columns=columns,
            rows=rows,
            kpis=kpis,
            chart=chart,
            summary={
                "openingAmount": round(total_opening_amount, 2),
                "inAmount": round(total_in_amount, 2),
                "outAmount": round(total_out_amount, 2),
                "closingAmount": round(total_closing_amount, 2),
                "turnoverRate": avg_turnover,
                "trialBalanceOk": mismatched == 0,
                "mismatchedCount": mismatched,
            },
            meta={"tolerance": TOLERANCE, "mismatchedCount": mismatched,
                  "inBizLabels": IN_BIZ_LABELS, "outBizLabels": OUT_BIZ_LABELS,
                  "checkRate": pct(len(rows) - mismatched, len(rows), 2) if rows else 100.0},
        )


class InvAgingReport:
    """库存账龄分析（WM-034）：FIFO 队列分解 + 分桶账龄。"""

    code = "INV_AGING"
    name = "库存账龄分析"
    group = "库存"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        buckets = parse_aging_buckets(req.get("buckets") or req.get("bucket"))
        as_of = dt.datetime.combine(req.date_to, dt.time(23, 59, 59))
        product_ids = req.ids("productId") or req.ids("productIds")
        warehouse_ids = req.ids("warehouseIds") or req.ids("warehouseId")

        raw = await aging_rows(
            ctx.session,
            ctx.tenant_id,
            as_of=as_of,
            buckets=buckets,
            product_ids=product_ids,
            warehouse_ids=warehouse_ids,
        )
        keyword = (req.text("keyword") or "").lower()
        if keyword:
            raw = [
                row for row in raw
                if keyword in str(row.get("productCode") or "").lower()
                or keyword in str(row.get("productName") or "").lower()
                or keyword in str(row.get("productSpec") or "").lower()
            ]

        rows: list[dict] = []
        totals = {bucket["key"]: 0.0 for bucket in buckets}
        total_amount_by_bucket = {bucket["key"]: 0.0 for bucket in buckets}
        total_qty = 0.0
        total_amount = 0.0
        weighted_age = 0.0
        for item in raw:
            bucket_qty = {key: float(value) for key, value in item["bucketQty"].items()}
            bucket_amount = {key: float(value) for key, value in item["bucketAmount"].items()}
            qty = float(item["qty"])
            amount = float(item["amount"])
            total_qty += qty
            total_amount += amount
            weighted_age += qty * float(item["avgAgeDays"])
            for key in totals:
                totals[key] += bucket_qty.get(key, 0.0)
                total_amount_by_bucket[key] += bucket_amount.get(key, 0.0)
            rows.append({
                "productId": item["productId"],
                "productCode": item["productCode"] or "-",
                "productName": item["productName"] or "-",
                "productSpec": item["productSpec"] or "-",
                "unitName": item["unitName"] or "",
                "qty": round(qty, 4),
                "amount": round(amount, 2),
                "avgCost": float(item["avgCost"]),
                "oldestDays": int(item["oldestDays"]),
                "avgAgeDays": float(item["avgAgeDays"]),
                "slowLabel": "呆滞" if item["slowFlag"] else "正常",
                **{key: round(value, 4) for key, value in bucket_qty.items()},
                **{f"amt_{key}": round(value, 2) for key, value in bucket_amount.items()},
            })

        bucket_summary = []
        for bucket in buckets:
            qty = round(totals[bucket["key"]], 4)
            amount = round(total_amount_by_bucket[bucket["key"]], 2)
            bucket_summary.append({
                **bucket,
                "qty": qty,
                "amount": amount,
                "percent": pct(qty, total_qty, 2) if total_qty else 0.0,
            })

        columns = [
            Column("productCode", "产品编号", width=110, fixed=True),
            Column("productName", "产品名称", width=180),
            Column("productSpec", "规格", width=120),
            Column("unitName", "单位", width=70),
            Column("qty", "结存数量", "number", width=110, align="right", summable=True),
            Column("amount", "结存金额", "money", width=120, align="right", summable=True),
            *[
                Column(bucket["key"], bucket["label"], "number", width=110,
                       align="right", summable=True)
                for bucket in buckets
            ],
            Column("oldestDays", "最长库龄(天)", "number", width=110, align="right"),
            Column("avgAgeDays", "平均库龄(天)", "number", width=110, align="right"),
            Column("slowLabel", "呆滞标记", "tag", width=90),
        ]
        kpis = [
            {"key": "totalQty", "label": "结存数量", "value": round(total_qty, 4), "unit": "件"},
            {"key": "totalAmount", "label": "结存金额", "value": round(total_amount, 2),
             "unit": "元", "tone": "brand"},
            {"key": "avgAgeDays", "label": "平均库龄",
             "value": round(weighted_age / total_qty, 1) if total_qty else 0.0, "unit": "天"},
            {"key": "maxAgeDays", "label": "最长库龄",
             "value": max((row["oldestDays"] for row in rows), default=0), "unit": "天"},
            {"key": "slowCount", "label": "呆滞物料",
             "value": sum(1 for row in rows if row["slowLabel"] == "呆滞"), "unit": "个"},
        ]
        chart = {
            "type": "bar",
            "categories": [bucket["label"] for bucket in bucket_summary],
            "series": [
                {"name": "库龄数量", "type": "bar",
                 "data": [bucket["qty"] for bucket in bucket_summary], "unit": "件", "axis": 0},
                {"name": "库龄金额", "type": "line",
                 "data": [bucket["amount"] for bucket in bucket_summary], "unit": "元", "axis": 1},
            ],
            "yAxis": [{"unit": "件"}, {"unit": "元"}],
        }
        return ReportResult(
            columns=columns,
            rows=rows,
            kpis=kpis,
            chart=chart,
            summary={
                "asOf": as_of.strftime("%Y-%m-%d"),
                "totalQty": round(total_qty, 4),
                "totalAmount": round(total_amount, 2),
                "avgAgeDays": round(weighted_age / total_qty, 1) if total_qty else 0.0,
                "slowCount": sum(1 for row in rows if row["slowLabel"] == "呆滞"),
                "buckets": bucket_summary,
            },
            meta={"buckets": buckets, "asOf": as_of.strftime("%Y-%m-%d"),
                  "agingMethod": "FIFO"},
        )


__all__ = ["InvStockReport", "InvAgingReport"]
