"""质量类报表：不良品项分析、质量成本。

数据源优先使用报工明细的 :class:`ReportDefect`（逐不良项拆分），
当明细缺失时退化为按工序汇总的 ``WorkReport.defect_qty``，保证页面不空。
质量成本另取 :class:`ScrapOrder`（报废损失）与 :class:`ReworkOrder`（返工成本）。
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select

from app.models.quality import ReworkOrder, ScrapOrder
from app.models.work_report import ReportDefect, WorkReport
from app.services.base import dec
from app.services.reports.common import (
    Column,
    ReportContext,
    ReportResult,
    as_list,
    pct,
)

DIM_LABELS = {"defectItem": "不良项", "product": "产品", "process": "工序", "time": "时间"}


class DefectAnalysisReport:
    code = "DEFECT_ANALYSIS"
    name = "不良品项分析"
    group = "质量"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        lookups = await ctx.lookups()
        dim = (as_list(req.get("dimensions")) or [str(req.get("dim") or "defectItem")])[0]
        if dim not in DIM_LABELS:
            dim = "defectItem"

        clause = ctx.report_clause()
        stmt = (
            select(
                ReportDefect.defect_item_id,
                ReportDefect.defect_item_name,
                ReportDefect.responsibility,
                ReportDefect.qty,
                WorkReport.product_id,
                WorkReport.process_id,
                WorkReport.end_at,
                WorkReport.good_qty,
                WorkReport.defect_qty,
                WorkReport.reporter_id,
            )
            .join(WorkReport, WorkReport.id == ReportDefect.report_id)
            .where(ReportDefect.is_deleted == 0, ReportDefect.tenant_id == ctx.tenant_id, *clause)
        )
        rows_raw = (await ctx.session.execute(stmt)).all()

        # 报工总量（分母：良品 + 不良）
        totals = (
            await ctx.session.execute(
                select(
                    func.coalesce(func.sum(WorkReport.good_qty), 0),
                    func.coalesce(func.sum(WorkReport.defect_qty), 0),
                ).where(*clause)
            )
        ).one()
        total_good = float(dec(totals[0]))
        total_defect = float(dec(totals[1]))

        # ---- 近两周对比（本周 / 上周）
        today = dt.date.today()
        week_start = dt.datetime.combine(today - dt.timedelta(days=6), dt.time.min)
        prev_start = week_start - dt.timedelta(days=7)
        current_qty: dict[str, float] = {}
        previous_qty: dict[str, float] = {}
        for item in rows_raw:
            name = item.defect_item_name or "未分类"
            if item.end_at >= week_start:
                current_qty[name] = current_qty.get(name, 0.0) + float(dec(item.qty))
            elif prev_start <= item.end_at < week_start:
                previous_qty[name] = previous_qty.get(name, 0.0) + float(dec(item.qty))

        groups: dict[str, dict] = {}
        if rows_raw:
            for item in rows_raw:
                if dim == "defectItem":
                    key = item.defect_item_name or "未分类"
                elif dim == "product":
                    key = lookups.product_label(item.product_id)
                elif dim == "process":
                    key = lookups.processes.get(item.process_id or 0, "-")
                else:
                    key = item.end_at.date().isoformat()
                slot = groups.setdefault(key, {"defect": 0.0, "responsibility": {}, "products": {}, "processes": {}})
                qty = float(dec(item.qty))
                slot["defect"] += qty
                if item.responsibility:
                    slot["responsibility"][item.responsibility] = slot["responsibility"].get(item.responsibility, 0.0) + qty
                pname = lookups.product_label(item.product_id)
                slot["products"][pname] = slot["products"].get(pname, 0.0) + qty
                proc = lookups.processes.get(item.process_id or 0, "-")
                slot["processes"][proc] = slot["processes"].get(proc, 0.0) + qty
            source = "REPORT_DEFECT"
        else:
            # 退化：按工序汇总 WorkReport.defect_qty
            fallback = (
                await ctx.session.execute(
                    select(WorkReport.process_id, WorkReport.product_id,
                           func.coalesce(func.sum(WorkReport.defect_qty), 0))
                    .where(*clause)
                    .group_by(WorkReport.process_id, WorkReport.product_id)
                )
            ).all()
            for process_id, product_id, qty in fallback:
                key = lookups.processes.get(process_id or 0, "-") if dim == "process" else (
                    lookups.product_label(product_id) if dim == "product" else "未分类")
                slot = groups.setdefault(key, {"defect": 0.0, "responsibility": {}, "products": {}, "processes": {}})
                slot["defect"] += float(dec(qty))
                pname = lookups.product_label(product_id)
                slot["products"][pname] = slot["products"].get(pname, 0.0) + float(dec(qty))
            source = "WORK_REPORT"

        total_group_defect = sum(slot["defect"] for slot in groups.values()) or 1.0
        ranked = sorted(groups.items(), key=lambda kv: kv[1]["defect"], reverse=True)
        rows: list[dict] = []
        cumulative = 0.0
        for name, slot in ranked:
            cumulative += slot["defect"]
            cur = current_qty.get(name, 0.0)
            prev = previous_qty.get(name, 0.0)
            if prev > 0:
                wow = round((cur - prev) / prev * 100, 1)
            elif cur > 0:
                wow = 100.0
            else:
                wow = 0.0
            sign = "+" if wow > 0 else ""
            top_product = max(slot["products"].items(), key=lambda kv: kv[1])[0] if slot["products"] else "-"
            top_process = max(slot["processes"].items(), key=lambda kv: kv[1])[0] if slot["processes"] else "-"
            top_resp = max(slot["responsibility"].items(), key=lambda kv: kv[1])[0] if slot["responsibility"] else "-"
            rows.append({
                "name": name,
                "defectQty": round(slot["defect"], 4),
                "share": pct(slot["defect"], total_group_defect, 2),
                "cumulativeShare": pct(cumulative, total_group_defect, 2),
                "defectRate": pct(slot["defect"], total_good + total_defect, 2),
                "wow": wow,
                "wowLabel": f"{sign}{wow}%",
                "responsibility": top_resp,
                "topProduct": top_product,
                "topProcess": top_process,
            })

        top8 = rows[:8]
        rising = sorted([r for r in rows if r["wow"] > 0], key=lambda r: r["wow"], reverse=True)[:3]

        # ---- 热力矩阵：产品 × TOP8 不良项
        matrix_items = [r["name"] for r in top8]
        products = sorted({lookups.product_label(item.product_id) for item in rows_raw}) if rows_raw else []
        matrix = {
            "xAxis": matrix_items,
            "yAxis": products,
            "data": [],
            "max": 0.0,
        }
        if rows_raw and matrix_items:
            cells: dict[tuple[str, str], float] = {}
            for item in rows_raw:
                name = item.defect_item_name or "未分类"
                if name not in matrix_items:
                    continue
                pname = lookups.product_label(item.product_id)
                cell_key = (pname, name)
                cells[cell_key] = cells.get(cell_key, 0.0) + float(dec(item.qty))
            for y in products:
                for x in matrix_items:
                    value = round(cells.get((y, x), 0.0), 4)
                    matrix["data"].append([matrix_items.index(x), products.index(y), value])
                    matrix["max"] = max(matrix["max"], value)

        kpis = [
            {"key": "defectQty", "label": "不良总数", "value": round(total_defect, 2), "unit": "件",
             "tone": "danger"},
            {"key": "defectRate", "label": "不良率", "value": pct(total_defect, total_good + total_defect, 2),
             "unit": "%", "tone": "warn"},
            {"key": "itemCount", "label": "不良项数", "value": len(rows), "unit": "项"},
            {"key": "topShare", "label": "TOP1 占比", "value": rows[0]["share"] if rows else 0.0, "unit": "%"},
        ]
        chart = {
            "type": "donut",
            "categories": [r["name"] for r in top8],
            "series": [{"name": "不良数", "type": "pie",
                        "data": [{"name": r["name"], "value": r["defectQty"]} for r in top8],
                        "unit": "件", "axis": 0}],
            "total": round(sum(r["defectQty"] for r in top8), 4),
        }
        columns = [
            Column("name", DIM_LABELS.get(dim, "不良项"), width=180, fixed=True),
            Column("defectQty", "不良数", "number", width=100, align="right", summable=True),
            Column("share", "占比", "percent", width=90, align="right"),
            Column("cumulativeShare", "累计占比", "percent", width=100, align="right"),
            Column("wow", "周环比", "percent", width=100, align="right"),
            Column("defectRate", "不良率", "percent", width=90, align="right"),
            Column("responsibility", "主要责任方", width=110),
            Column("topProduct", "主要产品", width=150),
            Column("topProcess", "主要工序", "tag", width=120),
        ]
        return ReportResult(
            columns=columns,
            rows=rows,
            kpis=kpis,
            chart=chart,
            summary={
                "defectQty": round(total_defect, 4),
                "defectRate": pct(total_defect, total_good + total_defect, 2),
                "source": source,
            },
            meta={"matrix": matrix, "rising": rising, "top": top8, "dimension": dim},
        )


# --------------------------------------------------------------------------- 质量成本
class QualityCostReport:
    """QM-020 / RS-09 质量成本：报废损失 + 返工成本 计入质量成本基数。"""

    code = "QUALITY_COST"
    name = "质量成本分析"
    group = "质量"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        lookups = await ctx.lookups()
        dim = (as_list(req.get("dimensions")) or [str(req.get("dim") or "defectItem")])[0]
        if dim not in COST_DIM_LABELS:
            dim = "defectItem"

        start, end = req.start, req.end

        # ---- 报废单：已批准 / 已出库才计入成本
        scrap_clause = [
            ScrapOrder.tenant_id == ctx.tenant_id,
            ScrapOrder.is_deleted == 0,
            ScrapOrder.status.in_(SCRAP_COST_STATUSES),
            ScrapOrder.created_at >= start,
            ScrapOrder.created_at < end,
        ]
        if ids := req.ids("productId"):
            scrap_clause.append(ScrapOrder.product_id.in_(ids))
        if ids := req.ids("processId"):
            scrap_clause.append(ScrapOrder.process_id.in_(ids))
        if ids := req.ids("defectItemId"):
            scrap_clause.append(ScrapOrder.defect_item_id.in_(ids))
        scraps = list(
            (await ctx.session.execute(select(ScrapOrder).where(*scrap_clause))).scalars().all()
        )

        # ---- 返工单：全部非作废状态都消耗工时
        rework_clause = [
            ReworkOrder.tenant_id == ctx.tenant_id,
            ReworkOrder.is_deleted == 0,
            ReworkOrder.created_at >= start,
            ReworkOrder.created_at < end,
        ]
        if ids := req.ids("productId"):
            rework_clause.append(ReworkOrder.product_id.in_(ids))
        if ids := req.ids("processId"):
            rework_clause.append(ReworkOrder.process_id.in_(ids))
        reworks = list(
            (await ctx.session.execute(select(ReworkOrder).where(*rework_clause))).scalars().all()
        )

        # ---- 产量（分母）与不良数
        def wo_key(product_id: int | None, process_id: int | None,
                   stamp: dt.datetime | None) -> str | None:
            if dim == "product":
                return lookups.product_label(product_id)
            if dim == "process":
                return lookups.processes.get(int(process_id or 0), "-")
            if dim == "month":
                return stamp.strftime("%Y-%m") if stamp else "-"
            return None

        def scrap_key(row: ScrapOrder) -> str | None:
            if dim == "defectItem":
                return row.defect_item_name or row.reason or "未分类"
            if dim == "responsibility":
                return RESPONSIBILITY_LABELS.get(str(row.responsibility or ""), "未指定")
            return wo_key(row.product_id, row.process_id, row.created_at)

        def rework_key(row: ReworkOrder) -> str | None:
            if dim == "defectItem":
                return row.defect_item_name or "未分类"
            return wo_key(row.product_id, row.process_id, row.created_at)

        output_rows = (
            await ctx.session.execute(
                select(
                    WorkReport.product_id,
                    WorkReport.process_id,
                    WorkReport.end_at,
                    func.coalesce(func.sum(WorkReport.good_qty), 0),
                    func.coalesce(func.sum(WorkReport.defect_qty), 0),
                )
                .where(*ctx.report_clause())
                .group_by(WorkReport.product_id, WorkReport.process_id, WorkReport.end_at)
            )
        ).all()
        good_by_key: dict[str, float] = {}
        defect_by_key: dict[str, float] = {}
        total_good = 0.0
        total_defect = 0.0
        for product_id, process_id, end_at, good_qty, defect_qty in output_rows:
            good = float(dec(good_qty))
            defect = float(dec(defect_qty))
            total_good += good
            total_defect += defect
            key = wo_key(product_id, process_id, end_at)
            if key is not None:
                good_by_key[key] = good_by_key.get(key, 0.0) + good
                defect_by_key[key] = defect_by_key.get(key, 0.0) + defect

        # ---- 分组汇总
        groups: dict[str, dict] = {}

        def slot_of(key: str) -> dict:
            return groups.setdefault(
                key,
                {"scrapQty": 0.0, "scrapAmount": 0.0, "scrapCount": 0,
                 "reworkQty": 0.0, "reworkHours": 0.0, "reworkCost": 0.0, "reworkCount": 0},
            )

        total_scrap_qty = total_scrap_amount = 0.0
        for row in scraps:
            qty = float(dec(row.qty))
            amount = float(dec(row.amount))
            total_scrap_qty += qty
            total_scrap_amount += amount
            key = scrap_key(row)
            if key is None:
                continue
            slot = slot_of(key)
            slot["scrapQty"] += qty
            slot["scrapAmount"] += amount
            slot["scrapCount"] += 1

        total_rework_qty = total_rework_hours = total_rework_cost = 0.0
        for row in reworks:
            qty = float(dec(row.qty))
            hours = float(dec(row.hours))
            cost = float(dec(row.cost))
            total_rework_qty += qty
            total_rework_hours += hours
            total_rework_cost += cost
            key = rework_key(row)
            if key is None:
                continue
            slot = slot_of(key)
            slot["reworkQty"] += qty
            slot["reworkHours"] += hours
            slot["reworkCost"] += cost
            slot["reworkCount"] += 1

        total_cost = total_scrap_amount + total_rework_cost
        rows: list[dict] = []
        for key, slot in groups.items():
            cost = slot["scrapAmount"] + slot["reworkCost"]
            good = good_by_key.get(key, 0.0)
            rows.append({
                "name": key,
                "defectQty": round(defect_by_key.get(key, 0.0), 4),
                "scrapQty": round(slot["scrapQty"], 4),
                "scrapAmount": round(slot["scrapAmount"], 2),
                "reworkQty": round(slot["reworkQty"], 4),
                "reworkHours": round(slot["reworkHours"], 2),
                "reworkCost": round(slot["reworkCost"], 2),
                "totalCost": round(cost, 2),
                "share": pct(slot["scrapAmount"] + slot["reworkCost"], total_cost or 1.0, 2),
                "unitCost": round(cost / good, 2) if good > 0 else None,
                "responsibility": RESPONSIBILITY_LABELS.get(
                    str(next((r.responsibility for r in scraps
                              if scrap_key(r) == key and r.responsibility), "") or ""), "-"),
            })
        rows.sort(key=lambda item: item["totalCost"], reverse=True)

        top8 = rows[:8]
        kpis = [
            {"key": "totalCost", "label": "质量成本合计", "value": round(total_cost, 2),
             "unit": "元", "tone": "danger"},
            {"key": "scrapAmount", "label": "报废损失", "value": round(total_scrap_amount, 2),
             "unit": "元", "tone": "warn"},
            {"key": "reworkCost", "label": "返工成本", "value": round(total_rework_cost, 2),
             "unit": "元", "tone": "warn"},
            {"key": "scrapQty", "label": "报废数量", "value": round(total_scrap_qty, 2),
             "unit": "件"},
            {"key": "unitCost", "label": "单位质量成本",
             "value": round(total_cost / total_good, 2) if total_good > 0 else 0.0,
             "unit": "元/件"},
        ]
        chart = {
            "type": "pie",
            "categories": [r["name"] for r in top8],
            "series": [{"name": "质量成本", "type": "pie",
                        "data": [{"name": r["name"], "value": r["totalCost"]} for r in top8],
                        "unit": "元", "axis": 0}],
            "total": round(sum(r["totalCost"] for r in top8), 2),
        }
        columns = [
            Column("name", COST_DIM_LABELS.get(dim, "项目"), width=180, fixed=True),
            Column("defectQty", "不良数", "number", width=90, align="right", summable=True),
            Column("scrapQty", "报废数", "number", width=90, align="right", summable=True),
            Column("scrapAmount", "报废损失", "money", width=110, align="right", summable=True),
            Column("reworkQty", "返工数", "number", width=90, align="right", summable=True),
            Column("reworkHours", "返工工时", "number", unit="h", width=100, align="right",
                   summable=True),
            Column("reworkCost", "返工成本", "money", width=110, align="right", summable=True),
            Column("totalCost", "质量成本", "money", width=120, align="right", summable=True),
            Column("share", "占比", "percent", width=90, align="right"),
            Column("unitCost", "单位质量成本", "money", width=120, align="right"),
            Column("responsibility", "责任方", "tag", width=110),
        ]
        responsibility: dict[str, float] = {}
        for row in scraps:
            label = RESPONSIBILITY_LABELS.get(str(row.responsibility or ""), "未指定")
            responsibility[label] = responsibility.get(label, 0.0) + float(dec(row.amount))
        return ReportResult(
            columns=columns,
            rows=rows,
            kpis=kpis,
            chart=chart,
            summary={
                "totalCost": round(total_cost, 2),
                "scrapAmount": round(total_scrap_amount, 2),
                "reworkCost": round(total_rework_cost, 2),
                "scrapQty": round(total_scrap_qty, 4),
                "reworkQty": round(total_rework_qty, 4),
                "reworkHours": round(total_rework_hours, 2),
                "defectQty": round(total_defect, 4),
                "goodQty": round(total_good, 4),
                "unitCost": round(total_cost / total_good, 2) if total_good > 0 else 0.0,
                "scrapCount": len(scraps),
                "reworkCount": len(reworks),
            },
            meta={
                "top": top8,
                "responsibility": [
                    {"name": name, "amount": round(amount, 2)}
                    for name, amount in sorted(
                        responsibility.items(), key=lambda kv: kv[1], reverse=True
                    )
                ],
                "dimension": dim,
            },
        )


COST_DIM_LABELS = {
    "defectItem": "报废原因 / 不良项",
    "product": "产品",
    "process": "责任工序",
    "warehouse": "仓库",
    "responsibility": "责任方",
    "month": "月份",
}

#: 只有已批准 / 已出库的报废单才计入质量成本（与 ``ScrapService.COST_STATUSES`` 一致）
SCRAP_COST_STATUSES = ("APPROVED", "EXECUTED")

RESPONSIBILITY_LABELS = {
    "SELF": "本厂责任",
    "SUPPLIER": "供应商责任",
    "CUSTOMER": "客户责任",
    "OTHER": "其他",
}


__all__ = ["DefectAnalysisReport", "QualityCostReport"]
