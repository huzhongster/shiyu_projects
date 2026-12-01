"""生产类报表：生产进度表 / 产量统计 / 生产报表 / 在制品报表。

口径（与 PRD-04 / PRD-09 对齐）：

- 一律只统计「有效报工」—— 非冲销、未删除且 ``approve_status ∈ ('NONE','APPROVED')``；
- 生产进度 = min(100, 已完成良品 / 计划数 × 100)；
- 预计完工 = 按近 3 日良品产能外推，样本不足 1 天返回 ``数据不足``；
- 延误天数 = today − 计划完工（正数为延期，0 为「今天到期」）。
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

from sqlalchemy import func, or_, select

from app.core.constants import label
from app.models.stock import StockTxn
from app.models.work_order import WorkOrder, WorkOrderTask
from app.models.work_report import WorkReport
from app.services.base import dec
from app.services.reports.common import (
    CLOSED_STATUSES,
    OPEN_STATUSES,
    Column,
    ReportContext,
    ReportResult,
    as_list,
    bucket_label,
    fnum,
    iter_buckets,
    order_progress_pct,
    pct,
    safe_div,
    task_progress_pct,
)

#: 视为「已入库成品」的库存业务类型
PROD_IN_BIZ = ("PROD_IN", "FINISHED_IN", "PROD_MANUAL", "FINISHED_MANUAL")

TASK_DONE = ("DONE", "SKIPPED")


def _delay(order: WorkOrder, today: dt.date) -> tuple[int | None, str]:
    """返回 (延误天数, 展示文案)。"""
    if not order.plan_end_at:
        return None, "-"
    days = (today - order.plan_end_at.date()).days
    if days > 0:
        return days, f"{days} 天"
    if days == 0:
        return 0, "今天到期"
    return days, "-"


def _today() -> dt.date:
    return dt.date.today()


def _delay_finished(order: WorkOrder) -> tuple[int | None, str]:
    """已完工工单：按实际完工时间与计划完工时间比较。"""
    if not order.plan_end_at or not order.actual_end_at:
        return None, "-"
    days = (order.actual_end_at.date() - order.plan_end_at.date()).days
    if days > 0:
        return days, f"{days} 天"
    return days, "-"


# --------------------------------------------------------------------------- RS-01
class ProdProgressReport:
    code = "PROD_PROGRESS"
    name = "生产进度表"
    group = "生产"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        today = _today()
        start, end = req.start, req.end
        clause = [
            WorkOrder.tenant_id == ctx.tenant_id,
            WorkOrder.is_deleted == 0,
            or_(
                (WorkOrder.plan_end_at >= start) & (WorkOrder.plan_end_at < end),
                WorkOrder.status.in_(OPEN_STATUSES),
                WorkOrder.plan_end_at.is_(None),
            ),
        ]
        orders = await ctx.load_orders(clause)
        wanted = req.get("statuses") or req.get("status")
        wanted_list = [s.strip() for s in (wanted if isinstance(wanted, list) else str(wanted or "").split(",")) if s and s.strip()]
        tasks = await ctx.load_tasks([o.id for o in orders])

        # 当前工序 / 当前责任人
        current: dict[int, WorkOrderTask] = {}
        task_by_wo: dict[int, list[WorkOrderTask]] = {}
        for task in tasks:
            task_by_wo.setdefault(task.wo_id, []).append(task)
        for wo_id, items in task_by_wo.items():
            pending = [t for t in items if t.status not in TASK_DONE]
            current[wo_id] = (pending or items or [None])[0]  # type: ignore[assignment]

        # 近 3 日产能（用于预计完工外推）
        recent_start = dt.datetime.combine(today - dt.timedelta(days=2), dt.time.min)
        recent_end = dt.datetime.combine(today + dt.timedelta(days=1), dt.time.min)
        recent: dict[int, tuple[float, int]] = {}
        if orders:
            rows = (
                await ctx.session.execute(
                    select(
                        WorkReport.wo_id,
                        func.coalesce(func.sum(WorkReport.good_qty), 0),
                        func.count(func.distinct(func.date(WorkReport.end_at))),
                    )
                    .where(
                        WorkReport.tenant_id == ctx.tenant_id,
                        WorkReport.is_deleted == 0,
                        WorkReport.is_reverse == 0,
                        WorkReport.wo_id.in_([o.id for o in orders]),
                        WorkReport.end_at >= recent_start,
                        WorkReport.end_at < recent_end,
                    )
                    .group_by(WorkReport.wo_id)
                )
            ).all()
            recent = {row[0]: (float(dec(row[1])), int(row[2] or 0)) for row in rows}

        out: list[dict] = []
        for order in orders:
            if order.status in CLOSED_STATUSES and order.actual_end_at:
                # 已完工用实际完工时间判断是否延期，避免「完工但计划期已过」被误判
                delay_days, delay_label = _delay_finished(order)
            else:
                delay_days, delay_label = _delay(order, today)
            task = current.get(order.id)
            progress = order_progress_pct(order)
            good = fnum(order.good_qty_total, 4)
            plan_qty = fnum(order.plan_qty, 4)
            recent_good, recent_days = recent.get(order.id, (0.0, 0))
            expected: str | None = None
            insufficient = False
            if recent_days < 1 or recent_good <= 0:
                insufficient = True
            else:
                daily = recent_good / recent_days
                if good >= plan_qty:
                    expected = (order.actual_end_at or dt.datetime.now()).date().isoformat()
                else:
                    days_needed = max(1, math.ceil((plan_qty - good) / daily))
                    expected = (today + dt.timedelta(days=days_needed)).isoformat()

            row = {
                "woId": order.id,
                "woNo": order.wo_no,
                "productId": order.product_id,
                "productCode": order.product_code,
                "productName": order.product_name,
                "productSpec": order.product_spec or "-",
                "unitName": order.unit_name or "",
                "planQty": plan_qty,
                "goodQty": good,
                "defectQty": fnum(order.defect_qty_total, 4),
                "progress": progress,
                "currentProcess": (task.process_name_snapshot or "") if task else "-",
                "currentProcessId": task.process_id if task else None,
                "currentTaskId": task.id if task else None,
                "currentOwner": (task.assignee_name or "-") if task else "-",
                "planStartAt": order.plan_start_at.isoformat(sep=" ") if order.plan_start_at else None,
                "planEndAt": order.plan_end_at.date().isoformat() if order.plan_end_at else None,
                "expectedEndAt": expected,
                "expectedInsufficient": insufficient,
                "delayDays": delay_days,
                "delayLabel": delay_label,
                "isDelayed": bool(delay_days and delay_days > 0),
                "status": order.status,
                "statusLabel": label("work_order", order.status) or order.status,
                "customerName": order.customer_name or "-",
                "priority": order.priority,
            }
            out.append(row)

        # ---- 筛选：状态（含虚拟状态 DELAYED）
        if wanted_list:
            real = [s for s in wanted_list if s != "DELAYED"]
            filtered = []
            for row in out:
                if "DELAYED" in wanted_list and row["isDelayed"]:
                    filtered.append(row)
                elif real and row["status"] in real:
                    filtered.append(row)
            out = filtered

        out = self._sort(out, req.sort_field, req.sort_dir)

        open_rows = [r for r in out if r["status"] in OPEN_STATUSES]
        delayed = [r for r in open_rows if r["isDelayed"]]
        due_soon = [
            r for r in open_rows
            if r["delayDays"] is not None and 0 >= int(r["delayDays"]) >= -3
        ]
        avg_progress = round(sum(r["progress"] for r in out) / len(out), 1) if out else 0.0

        columns = [
            Column("woNo", "工单编号", width=150, fixed=True),
            Column("productCode", "产品编号", width=110),
            Column("productName", "产品名称", width=180),
            Column("productSpec", "产品规格", width=120),
            Column("planQty", "计划数", "number", unit="", width=90, align="right", summable=True),
            Column("goodQty", "已完成良品", "number", width=100, align="right", summable=True),
            Column("progress", "生产进度", "progress", width=200),
            Column("currentProcess", "当前工序", "tag", width=120),
            Column("currentOwner", "当前责任人", width=100),
            Column("planEndAt", "计划完工", "date", width=110),
            Column("expectedEndAt", "预计完工", "date", width=110),
            Column("delayDays", "延误天数", "number", width=90, align="right"),
            Column("status", "状态", "tag", width=90),
        ]

        summary = {
            "planQty": round(sum(r["planQty"] for r in out), 4),
            "goodQty": round(sum(r["goodQty"] for r in out), 4),
            "progressAvg": avg_progress,
        }
        kpis = [
            {"key": "wipOrders", "label": "在制工单", "value": len(open_rows), "unit": "单", "tone": "default"},
            {"key": "delayed", "label": "已延期", "value": len(delayed), "unit": "单", "tone": "danger",
             "clickable": True, "action": "filter:DELAYED"},
            {"key": "dueSoon", "label": "3 天内到期", "value": len(due_soon), "unit": "单", "tone": "warn",
             "clickable": True, "action": "sort:urgency"},
            {"key": "avgProgress", "label": "平均进度", "value": avg_progress, "unit": "%", "tone": "brand"},
        ]
        return ReportResult(columns=columns, rows=out, kpis=kpis, summary=summary,
                            meta={"sortDefault": "urgency"})

    @staticmethod
    def _sort(rows: list[dict], field: str | None, direction: str) -> list[dict]:
        def urgency(row: dict) -> tuple:
            delay = row["delayDays"]
            return (
                0 if row["isDelayed"] else 1,
                -(delay or 0) if row["isDelayed"] else 0,
                row["planEndAt"] or "9999-12-31",
                row["woNo"],
            )

        if not field or field == "urgency":
            return sorted(rows, key=urgency)
        key_map = {
            "planEnd": lambda r: r["planEndAt"] or "9999-12-31",
            "delayDays": lambda r: r["delayDays"] if r["delayDays"] is not None else -99999,
            "progress": lambda r: r["progress"],
            "woNo": lambda r: r["woNo"],
            "planQty": lambda r: r["planQty"],
            "goodQty": lambda r: r["goodQty"],
        }
        getter = key_map.get(field)
        if getter is None:
            return sorted(rows, key=urgency)
        return sorted(rows, key=getter, reverse=direction == "desc")


# --------------------------------------------------------------------------- RS-02
DIMENSION_FIELDS = ("time", "product", "process", "employee", "team", "dept", "wo", "defectItem")


class OutputStatsReport:
    code = "OUTPUT_STATS"
    name = "产量统计"
    group = "生产"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        lookups = await ctx.lookups()
        reports = await ctx.load_reports()
        dims = [d for d in req.dimensions if d in DIMENSION_FIELDS] or ["time"]
        granularity = req.granularity

        groups: dict[tuple, dict] = {}
        for item in reports:
            key_parts = []
            for dim in dims:
                if dim == "time":
                    key_parts.append(bucket_label(item.end_at, granularity))
                elif dim == "product":
                    key_parts.append(str(item.product_id))
                elif dim == "process":
                    key_parts.append(str(item.process_id))
                elif dim == "employee":
                    key_parts.append(str(item.reporter_id))
                elif dim == "team":
                    emp = lookups.employees.get(int(item.reporter_id or 0)) or {}
                    key_parts.append(str(emp.get("teamId") or ""))
                elif dim == "dept":
                    emp = lookups.employees.get(int(item.reporter_id or 0)) or {}
                    key_parts.append(str(emp.get("deptId") or ""))
                elif dim == "wo":
                    key_parts.append(str(item.wo_id))
                else:
                    key_parts.append("")
            key = tuple(key_parts)
            slot = groups.setdefault(
                key,
                {"good": 0.0, "defect": 0.0, "reports": 0, "employees": set(), "minutes": 0.0},
            )
            slot["good"] += float(dec(item.good_qty))
            slot["defect"] += float(dec(item.defect_qty))
            slot["reports"] += 1
            slot["minutes"] += float(dec(item.duration_min))
            if item.reporter_id:
                slot["employees"].add(item.reporter_id)

        def dim_label(dim: str, raw: str) -> str:
            if dim == "time":
                return raw
            if dim == "product":
                return lookups.product_label(int(raw or 0))
            if dim == "process":
                return lookups.processes.get(int(raw or 0), "-")
            if dim == "employee":
                return lookups.employee_name(int(raw or 0))
            if dim == "team":
                return lookups.teams.get(int(raw or 0), "-")
            if dim == "dept":
                return lookups.depts.get(int(raw or 0), "-")
            if dim == "wo":
                return raw
            return raw

        rows: list[dict] = []
        for key, slot in groups.items():
            row: dict[str, Any] = {}
            for idx, dim in enumerate(dims):
                row[dim] = dim_label(dim, key[idx])
            row.update({
                "goodQty": round(slot["good"], 4),
                "defectQty": round(slot["defect"], 4),
                "totalQty": round(slot["good"] + slot["defect"], 4),
                "reportCount": slot["reports"],
                "employeeCount": len(slot["employees"]),
                "defectRate": pct(slot["defect"], slot["good"] + slot["defect"], 2),
                "qtyPerEmployee": round(safe_div(slot["good"], len(slot["employees"]), 2), 2),
                "durationMinutes": round(slot["minutes"], 2),
            })
            rows.append(row)

        if dims and dims[0] == "time":
            days = len({r["time"] for r in rows}) or 1
        else:
            days = max(1, (req.date_to - req.date_from).days + 1)
        for row in rows:
            row["qtyPerDay"] = round(safe_div(row["goodQty"], days, 2), 2)

        # 时间维度补零
        if dims and dims[0] == "time":
            existing = {r["time"] for r in rows}
            for bucket in iter_buckets(req.date_from, req.date_to, granularity):
                name = bucket_label(bucket, granularity)
                if name not in existing:
                    rows.append({dims[0]: name, "goodQty": 0.0, "defectQty": 0.0, "totalQty": 0.0,
                                 "reportCount": 0, "employeeCount": 0, "defectRate": 0.0,
                                 "qtyPerEmployee": 0.0, "durationMinutes": 0.0, "qtyPerDay": 0.0})

        rows.sort(key=lambda r: tuple(str(r[d]) for d in dims))

        total_good = sum(r["goodQty"] for r in rows)
        total_defect = sum(r["defectQty"] for r in rows)
        total_reports = sum(r["reportCount"] for r in rows)
        employees = {item.reporter_id for item in reports if item.reporter_id}
        kpis = [
            {"key": "totalQty", "label": "总产量", "value": round(total_good + total_defect, 2),
             "unit": "件", "tone": "brand"},
            {"key": "goodQty", "label": "良品数", "value": round(total_good, 2), "unit": "件"},
            {"key": "defectQty", "label": "不良数", "value": round(total_defect, 2), "unit": "件",
             "tone": "danger"},
            {"key": "defectRate", "label": "不良率", "value": pct(total_defect, total_good + total_defect, 2),
             "unit": "%", "tone": "warn"},
            {"key": "qtyPerEmployee", "label": "人均产量", "value": round(safe_div(total_good, len(employees), 2), 2),
             "unit": "件"},
            {"key": "reportCount", "label": "报工单数", "value": total_reports, "unit": "单"},
        ]

        base_dims = [d for d in dims if d != "time"]
        chart_key = "time" if "time" in dims else (dims[0] if dims else "time")
        categories = [str(r[chart_key]) for r in rows]
        chart = {
            "type": "line",
            "categories": categories,
            "granularity": granularity,
            "series": [
                {"name": "良品数", "type": "bar", "data": [r["goodQty"] for r in rows], "unit": "件", "axis": 0},
                {"name": "不良数", "type": "bar", "data": [r["defectQty"] for r in rows], "unit": "件", "axis": 0},
                {"name": "不良率", "type": "line", "data": [r["defectRate"] for r in rows], "unit": "%", "axis": 1},
            ],
        }

        columns = [Column(d, self._dim_label(d), width=140) for d in dims]
        columns += [
            Column("goodQty", "良品数", "number", width=110, align="right", summable=True),
            Column("defectQty", "不良数", "number", width=100, align="right", summable=True),
            Column("totalQty", "总产量", "number", width=110, align="right", summable=True),
            Column("defectRate", "不良率", "percent", width=100, align="right"),
            Column("reportCount", "报工单数", "number", width=100, align="right", summable=True),
            Column("employeeCount", "参与人数", "number", width=100, align="right"),
            Column("qtyPerEmployee", "人均产量", "number", width=110, align="right"),
            Column("qtyPerDay", "日均产量", "number", width=110, align="right"),
            Column("durationMinutes", "实际工时(分)", "number", width=120, align="right", summable=True),
        ]
        return ReportResult(
            columns=columns,
            rows=rows,
            kpis=kpis,
            chart=chart,
            summary={
                "goodQty": round(total_good, 4),
                "defectQty": round(total_defect, 4),
                "defectRate": pct(total_defect, total_good + total_defect, 2),
                "dimensions": dims,
            },
            meta={"granularity": granularity, "baseDims": base_dims},
        )

    @staticmethod
    def _dim_label(dim: str) -> str:
        return {
            "time": "时间",
            "product": "产品",
            "process": "工序",
            "employee": "员工",
            "team": "班组",
            "dept": "部门",
            "wo": "工单",
            "defectItem": "不良项",
        }.get(dim, dim)


# --------------------------------------------------------------------------- RS-03
class WoSummaryReport:
    code = "WO_SUMMARY"
    name = "生产报表"
    group = "生产"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        view = str(req.get("view") or "order")
        orders = await ctx.load_orders()
        wo_ids = [o.id for o in orders]
        tasks = await ctx.load_tasks(wo_ids)
        by_wo: dict[int, list[WorkOrderTask]] = {}
        for task in tasks:
            by_wo.setdefault(task.wo_id, []).append(task)

        # 报工汇总（按工单，不受日期筛选影响，保证与工单卡片一致）
        report_agg: dict[int, dict] = {}
        task_agg: dict[int, dict] = {}
        if wo_ids:
            for wo_id, good, defect, cnt, minutes in (
                await ctx.session.execute(
                    select(
                        WorkReport.wo_id,
                        func.coalesce(func.sum(WorkReport.good_qty), 0),
                        func.coalesce(func.sum(WorkReport.defect_qty), 0),
                        func.count(WorkReport.id),
                        func.coalesce(func.sum(WorkReport.duration_min), 0),
                    )
                    .where(
                        WorkReport.tenant_id == ctx.tenant_id,
                        WorkReport.is_deleted == 0,
                        WorkReport.is_reverse == 0,
                        WorkReport.approve_status.in_(("NONE", "APPROVED")),
                        WorkReport.wo_id.in_(wo_ids),
                    )
                    .group_by(WorkReport.wo_id)
                )
            ).all():
                report_agg[wo_id] = {
                    "good": float(dec(good)), "defect": float(dec(defect)),
                    "count": int(cnt), "minutes": float(dec(minutes)),
                }
            for wo_id, task_id, good, defect, cnt in (
                await ctx.session.execute(
                    select(
                        WorkReport.wo_id,
                        WorkReport.task_id,
                        func.coalesce(func.sum(WorkReport.good_qty), 0),
                        func.coalesce(func.sum(WorkReport.defect_qty), 0),
                        func.count(WorkReport.id),
                    )
                    .where(
                        WorkReport.tenant_id == ctx.tenant_id,
                        WorkReport.is_deleted == 0,
                        WorkReport.is_reverse == 0,
                        WorkReport.approve_status.in_(("NONE", "APPROVED")),
                        WorkReport.wo_id.in_(wo_ids),
                    )
                    .group_by(WorkReport.wo_id, WorkReport.task_id)
                )
            ).all():
                task_agg[(wo_id, task_id)] = {
                    "good": float(dec(good)), "defect": float(dec(defect)), "count": int(cnt),
                }

        if view == "process":
            rows: list[dict] = []
            order_map = {o.id: o for o in orders}
            for task in tasks:
                order = order_map.get(task.wo_id)
                if order is None:
                    continue
                agg = task_agg.get((task.wo_id, task.id), {})
                good = agg.get("good", float(dec(task.good_qty)))
                defect = agg.get("defect", float(dec(task.defect_qty)))
                plan = float(dec(task.plan_qty))
                rows.append({
                    "woId": order.id,
                    "woNo": order.wo_no,
                    "productCode": order.product_code,
                    "productName": order.product_name,
                    "seq": task.seq,
                    "processName": task.process_name_snapshot or "-",
                    "assigneeName": task.assignee_name or "-",
                    "planQty": round(plan, 4),
                    "goodQty": round(good, 4),
                    "defectQty": round(defect, 4),
                    "defectRate": pct(defect, good + defect, 2),
                    "progress": task_progress_pct(task),
                    "reportCount": agg.get("count", 0),
                    "status": task.status,
                    "statusLabel": label("task", task.status) or task.status,
                })
            rows.sort(key=lambda r: (r["woNo"], r["seq"]))
            columns = [
                Column("woNo", "工单编号", width=150, fixed=True),
                Column("productName", "产品名称", width=160),
                Column("seq", "工序序号", "number", width=90, align="right"),
                Column("processName", "工序", "tag", width=130),
                Column("assigneeName", "责任人", width=100),
                Column("planQty", "计划数", "number", width=90, align="right", summable=True),
                Column("goodQty", "良品数", "number", width=100, align="right", summable=True),
                Column("defectQty", "不良数", "number", width=100, align="right", summable=True),
                Column("defectRate", "不良率", "percent", width=90, align="right"),
                Column("progress", "进度", "progress", width=160),
                Column("reportCount", "报工次数", "number", width=90, align="right", summable=True),
                Column("status", "状态", "tag", width=90),
                Column("statusLabel", "状态说明", width=100),
            ]
            return ReportResult(columns=columns, rows=rows, kpis=self._kpis(rows),
                                summary={"planQty": sum(r["planQty"] for r in rows),
                                         "goodQty": round(sum(r["goodQty"] for r in rows), 4)},
                                meta={"view": "process"})

        rows = []
        today = _today()
        for order in orders:
            agg = report_agg.get(order.id, {"good": 0.0, "defect": 0.0, "count": 0, "minutes": 0.0})
            delay_days, delay_label = _delay(order, today)
            cycle = None
            if order.actual_start_at and order.actual_end_at:
                cycle = round((order.actual_end_at - order.actual_start_at).total_seconds() / 86400, 2)
            rows.append({
                "woId": order.id,
                "woNo": order.wo_no,
                "productCode": order.product_code,
                "productName": order.product_name,
                "planQty": fnum(order.plan_qty, 4),
                "goodQty": round(agg["good"], 4),
                "defectQty": round(agg["defect"], 4),
                "defectRate": pct(agg["defect"], agg["good"] + agg["defect"], 2),
                "progress": order_progress_pct(order),
                "reportCount": agg["count"],
                "durationMinutes": round(agg["minutes"], 2),
                "planStartAt": order.plan_start_at.date().isoformat() if order.plan_start_at else None,
                "planEndAt": order.plan_end_at.date().isoformat() if order.plan_end_at else None,
                "actualStartAt": order.actual_start_at.isoformat(sep=" ") if order.actual_start_at else None,
                "actualEndAt": order.actual_end_at.isoformat(sep=" ") if order.actual_end_at else None,
                "cycleDays": cycle,
                "delayLabel": delay_label,
                "isDelayed": bool(delay_days and delay_days > 0),
                "onTime": (order.finished_at or order.updated_at).date() <= order.plan_end_at.date()
                if (order.plan_end_at and order.status in CLOSED_STATUSES) else None,
                "status": order.status,
                "statusLabel": label("work_order", order.status) or order.status,
                "customerName": order.customer_name or "-",
            })
        rows.sort(key=lambda r: r["woNo"])
        columns = [
            Column("woNo", "工单编号", width=150, fixed=True),
            Column("productCode", "产品编号", width=110),
            Column("productName", "产品名称", width=170),
            Column("planQty", "计划数", "number", width=90, align="right", summable=True),
            Column("goodQty", "良品数", "number", width=100, align="right", summable=True),
            Column("defectQty", "不良数", "number", width=100, align="right", summable=True),
            Column("defectRate", "不良率", "percent", width=90, align="right"),
            Column("progress", "完成率", "progress", width=160),
            Column("reportCount", "报工次数", "number", width=90, align="right", summable=True),
            Column("durationMinutes", "实际工时(分)", "number", width=120, align="right", summable=True),
            Column("planStartAt", "计划开工", "date", width=110),
            Column("planEndAt", "计划完工", "date", width=110),
            Column("actualStartAt", "实际开工", "datetime", width=150),
            Column("actualEndAt", "实际完工", "datetime", width=150),
            Column("cycleDays", "生产周期(天)", "number", width=110, align="right"),
            Column("status", "状态", "tag", width=90),
            Column("customerName", "客户", width=140),
        ]
        return ReportResult(columns=columns, rows=rows, kpis=self._kpis(rows),
                            summary={"planQty": round(sum(r["planQty"] for r in rows), 4),
                                     "goodQty": round(sum(r["goodQty"] for r in rows), 4),
                                     "defectQty": round(sum(r["defectQty"] for r in rows), 4)},
                            meta={"view": "order"})

    @staticmethod
    def _kpis(rows: list[dict]) -> list[dict]:
        total = len(rows)
        finished = sum(1 for r in rows if r.get("status") in CLOSED_STATUSES)
        plan = sum(r["planQty"] for r in rows)
        good = sum(r["goodQty"] for r in rows)
        defect = sum(r["defectQty"] for r in rows)
        return [
            {"key": "orderCount", "label": "工单总数", "value": total, "unit": "单", "tone": "brand"},
            {"key": "finishedCount", "label": "已完工", "value": finished, "unit": "单"},
            {"key": "planQty", "label": "计划总数", "value": round(plan, 2), "unit": "件"},
            {"key": "goodQty", "label": "良品总数", "value": round(good, 2), "unit": "件"},
            {"key": "defectRate", "label": "不良率", "value": pct(defect, good + defect, 2), "unit": "%",
             "tone": "warn"},
            {"key": "finishRate", "label": "完成率", "value": pct(good, plan, 1), "unit": "%"},
        ]


# --------------------------------------------------------------------------- RS-04
class WipReport:
    code = "WIP"
    name = "在制品报表"
    group = "生产"

    async def build(self, ctx: ReportContext) -> ReportResult:
        req = ctx.request
        lookups = await ctx.lookups()
        clause = [
            WorkOrder.tenant_id == ctx.tenant_id,
            WorkOrder.is_deleted == 0,
            WorkOrder.status.in_(OPEN_STATUSES),
        ]
        orders = await ctx.load_orders(clause)
        statuses = as_list(req.get("statuses") or req.get("status"))
        wo_ids = [o.id for o in orders]

        goods: dict[tuple[int, int], float] = {}
        last_report: dict[tuple[int, int], dt.datetime] = {}
        if wo_ids:
            for wo_id, process_id, good, last in (
                await ctx.session.execute(
                    select(
                        WorkReport.wo_id,
                        WorkReport.process_id,
                        func.coalesce(func.sum(WorkReport.good_qty), 0),
                        func.max(WorkReport.end_at),
                    )
                    .where(
                        WorkReport.tenant_id == ctx.tenant_id,
                        WorkReport.is_deleted == 0,
                        WorkReport.is_reverse == 0,
                        WorkReport.approve_status.in_(("NONE", "APPROVED")),
                        WorkReport.wo_id.in_(wo_ids),
                    )
                    .group_by(WorkReport.wo_id, WorkReport.process_id)
                )
            ).all():
                goods[(wo_id, process_id or 0)] = float(dec(good))
                last_report[(wo_id, process_id or 0)] = last

        # 在制 = 已报良品 − 该工单已生产入库数量（按 biz_id/biz_no 精确归集，
        # 不能按产品汇总，否则完工入库会「吃掉」其他在制工单的良品数）
        inbound: dict[int, float] = {}
        cost: dict[int, float] = {}
        if wo_ids:
            wo_no_map = {o.wo_no: o.id for o in orders}
            for biz_id, biz_no, qty in (
                await ctx.session.execute(
                    select(
                        StockTxn.biz_id,
                        StockTxn.biz_no,
                        func.coalesce(func.sum(StockTxn.qty), 0),
                    )
                    .where(
                        StockTxn.tenant_id == ctx.tenant_id,
                        StockTxn.direction > 0,
                        StockTxn.biz_type.in_(PROD_IN_BIZ),
                        (StockTxn.biz_id.in_(wo_ids)) | (StockTxn.biz_no.in_(list(wo_no_map))),
                    )
                    .group_by(StockTxn.biz_id, StockTxn.biz_no)
                )
            ).all():
                wo_id = biz_id if biz_id in wo_ids else wo_no_map.get(biz_no)
                if wo_id is None:
                    continue
                inbound[wo_id] = inbound.get(wo_id, 0.0) + float(dec(qty))
            for product_id, unit_cost in (
                await ctx.session.execute(
                    select(StockTxn.product_id, func.max(StockTxn.unit_cost))
                    .where(
                        StockTxn.tenant_id == ctx.tenant_id,
                        StockTxn.direction > 0,
                        StockTxn.biz_type.in_(PROD_IN_BIZ),
                    )
                    .group_by(StockTxn.product_id)
                )
            ).all():
                cost[product_id] = float(dec(unit_cost))

        rows: list[dict] = []
        today = _today()
        for order in orders:
            order_good = sum(v for (wo_id, _), v in goods.items() if wo_id == order.id)
            allocated_in = inbound.get(order.id, 0.0)
            wip_qty = max(0.0, order_good - allocated_in)
            unit_cost = cost.get(order.product_id, 0.0)
            # 工序维度拆分（按已报良品占比）
            task_rows = [(pid, qty) for (wo_id, pid), qty in goods.items() if wo_id == order.id]
            for process_id, qty in sorted(task_rows, key=lambda x: x[0]):
                stay_days = None
                moment = last_report.get((order.id, process_id))
                if moment:
                    stay_days = (today - moment.date()).days
                share = safe_div(qty, order_good, 4) if order_good else 0
                row_wip = round(wip_qty * share, 4) if order_good else 0.0
                abnormal = "呆滞" if (stay_days or 0) > 7 else ("负数" if row_wip < 0 else "")
                rows.append({
                    "woId": order.id,
                    "woNo": order.wo_no,
                    "productId": order.product_id,
                    "productCode": order.product_code,
                    "productName": order.product_name,
                    "processId": process_id,
                    "processName": lookups.processes.get(process_id, "-"),
                    "goodQty": round(qty, 4),
                    "wipQty": row_wip,
                    "wipAmount": round(row_wip * unit_cost, 2),
                    "lastReportAt": moment.isoformat(sep=" ") if moment else None,
                    "stayDays": stay_days,
                    "status": order.status,
                    "statusLabel": label("work_order", order.status) or order.status,
                    "abnormal": abnormal,
                    "planEndAt": order.plan_end_at.date().isoformat() if order.plan_end_at else None,
                })

        if statuses:
            rows = [r for r in rows if r["status"] in statuses]

        total_wip = sum(r["wipQty"] for r in rows)
        total_amount = sum(r["wipAmount"] for r in rows)
        stale = sum(1 for r in rows if r["abnormal"] == "呆滞")
        kpis = [
            {"key": "wipQty", "label": "在制数量", "value": round(total_wip, 2), "unit": "件", "tone": "brand"},
            {"key": "wipAmount", "label": "在制金额", "value": round(total_amount, 2), "unit": "元"},
            {"key": "wipOrders", "label": "在制工单", "value": len({r["woId"] for r in rows}), "unit": "单"},
            {"key": "staleCount", "label": "呆滞工序(>7天)", "value": stale, "unit": "项", "tone": "warn"},
        ]
        columns = [
            Column("woNo", "工单编号", width=150, fixed=True),
            Column("productCode", "产品编号", width=110),
            Column("productName", "产品名称", width=170),
            Column("processName", "工序", "tag", width=120),
            Column("goodQty", "已报良品", "number", width=100, align="right", summable=True),
            Column("wipQty", "在制数量", "number", width=100, align="right", summable=True),
            Column("wipAmount", "在制金额", "money", width=110, align="right", summable=True),
            Column("lastReportAt", "最近报工", "datetime", width=150),
            Column("stayDays", "停留天数", "number", width=90, align="right"),
            Column("status", "状态", "tag", width=90),
            Column("abnormal", "异常", "tag", width=90),
        ]
        return ReportResult(columns=columns, rows=rows, kpis=kpis,
                            summary={"wipQty": round(total_wip, 4), "wipAmount": round(total_amount, 2)},
                            meta={"expandable": True})


__all__ = ["OutputStatsReport", "ProdProgressReport", "WipReport", "WoSummaryReport"]
