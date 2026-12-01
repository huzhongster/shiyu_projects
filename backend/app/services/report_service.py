"""报表与看板服务：产量、效率、不良、工资、库存与交付分析。

报表统一基于“计有效报工”（``approve_status in ('NONE','APPROVED')`` 且非冲销）
的 :class:`WorkReport` 聚合，保证与车间现场数据一致。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Mapping

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.models.master import Employee, Process, Product
from app.models.stock import StockBalance, StockTxn
from app.models.wage import WageDetail
from app.models.work_order import WorkOrder, WorkOrderTask
from app.models.work_report import WorkReport
from app.repositories.production_repo import COUNTED_STATUSES
from app.services.base import BaseService, ZERO, dec, get, month_of, q2, q4

CATALOG: list[dict] = [
    {"code": "production_output", "name": "生产产量报表", "group": "生产", "dims": ["date", "product", "process", "employee"]},
    {"code": "employee_efficiency", "name": "员工效率报表", "group": "生产", "dims": ["date", "employee"]},
    {"code": "defect_rate", "name": "不良率分析", "group": "质量", "dims": ["date", "product", "process", "defectItem"]},
    {"code": "wage_stats", "name": "工资统计报表", "group": "人事", "dims": ["month", "employee"]},
    {"code": "stock_turnover", "name": "库存周转报表", "group": "库存", "dims": ["product", "warehouse"]},
    {"code": "delivery_rate", "name": "订单交付率", "group": "计划", "dims": ["date", "product"]},
    {"code": "task_progress", "name": "工序进度报表", "group": "生产", "dims": ["status", "process"]},
]

REPORT_CODES = {item["code"] for item in CATALOG}


class ReportService(BaseService):
    def catalog(self) -> list[dict]:
        return CATALOG

    def _range(self, params: Mapping[str, Any]) -> tuple[dt.datetime, dt.datetime]:
        today = dt.date.today()
        raw_from = get(params, "dateFrom") or get(params, "startDate")
        raw_to = get(params, "dateTo") or get(params, "endDate")
        start = dt.date.fromisoformat(str(raw_from)[:10]) if raw_from else today.replace(day=1)
        end = dt.date.fromisoformat(str(raw_to)[:10]) if raw_to else today
        return (
            dt.datetime.combine(start, dt.time.min),
            dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min),
        )

    def _report_filter(self, params: Mapping[str, Any]) -> tuple[Any, dt.datetime, dt.datetime]:
        start, end = self._range(params)
        clause = [
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.is_reverse == 0,
            WorkReport.approve_status.in_(COUNTED_STATUSES),
            WorkReport.end_at >= start,
            WorkReport.end_at < end,
        ]
        for key, column in (
            ("productId", WorkReport.product_id),
            ("processId", WorkReport.process_id),
            ("employeeId", WorkReport.reporter_id),
            ("woId", WorkReport.wo_id),
        ):
            if get(params, key):
                clause.append(column == int(get(params, key)))
        return clause, start, end

    async def query(self, code: str, params: Mapping[str, Any]) -> dict:
        handlers = {
            "production_output": self.production_output,
            "employee_efficiency": self.employee_efficiency,
            "defect_rate": self.defect_rate,
            "wage_stats": self.wage_stats,
            "stock_turnover": self.stock_turnover,
            "delivery_rate": self.delivery_rate,
            "task_progress": self.task_progress,
        }
        handler = handlers.get(code)
        if handler is None:
            raise AppError(ErrorCode.NOT_FOUND, "报表不存在", detail={"code": code})
        return await handler(params)

    # ------------------------------------------------------------ 生产
    async def production_output(self, params: Mapping[str, Any]) -> dict:
        clause, start, end = self._report_filter(params)
        dim = str(get(params, "dim", "date"))
        column = {
            "date": func.date(WorkReport.end_at),
            "product": WorkReport.product_id,
            "process": WorkReport.process_id,
            "employee": WorkReport.reporter_id,
        }.get(dim, func.date(WorkReport.end_at))
        stmt = (
            select(
                column.label("key"),
                func.sum(WorkReport.good_qty).label("good"),
                func.sum(WorkReport.defect_qty).label("defect"),
                func.count(WorkReport.id).label("reports"),
            )
            .where(*clause)
            .group_by(column)
            .order_by(column)
        )
        rows = (await self.session.execute(stmt)).all()
        items = await self._labels(dim, [(row.key, dec(row.good), dec(row.defect), int(row.reports)) for row in rows])
        total_good = sum((item["goodQty"] for item in items), 0.0)
        total_defect = sum((item["defectQty"] for item in items), 0.0)
        return {
            "dim": dim,
            "dateFrom": start.date().isoformat(),
            "dateTo": (end - dt.timedelta(days=1)).date().isoformat(),
            "totalGoodQty": round(total_good, 4),
            "totalDefectQty": round(total_defect, 4),
            "defectRate": round(total_defect / (total_good + total_defect), 4) if (total_good + total_defect) else 0,
            "list": items,
        }

    async def _labels(self, dim: str, rows: list[tuple[Any, Decimal, Decimal, int]]) -> list[dict]:
        keys = [row[0] for row in rows]
        names: dict[Any, str] = {}
        if dim == "product" and keys:
            for product_id, code, name in (
                await self.session.execute(
                    select(Product.id, Product.code, Product.name).where(Product.id.in_(keys))
                )
            ).all():
                names[product_id] = f"{code} {name}"
        elif dim == "process" and keys:
            for pid, name in (
                await self.session.execute(select(Process.id, Process.name).where(Process.id.in_(keys)))
            ).all():
                names[pid] = name
        elif dim == "employee" and keys:
            for eid, name in (
                await self.session.execute(select(Employee.id, Employee.name).where(Employee.id.in_(keys)))
            ).all():
                names[eid] = name
        items = []
        for key, good, defect, reports in rows:
            label = str(key) if dim == "date" else names.get(key, str(key))
            items.append({
                "key": str(key),
                "label": label,
                "goodQty": float(q4(good)),
                "defectQty": float(q4(defect)),
                "reportCount": reports,
                "defectRate": round(float(defect) / float(good + defect), 4) if (good + defect) else 0,
            })
        return items

    async def employee_efficiency(self, params: Mapping[str, Any]) -> dict:
        clause, start, end = self._report_filter(params)
        stmt = (
            select(
                WorkReport.reporter_id,
                func.sum(WorkReport.good_qty).label("good"),
                func.sum(WorkReport.defect_qty).label("defect"),
                func.sum(WorkReport.duration_min).label("minutes"),
                func.sum(WorkReport.wage_amount).label("wage"),
                func.count(WorkReport.id).label("reports"),
            )
            .where(*clause)
            .group_by(WorkReport.reporter_id)
            .order_by(func.sum(WorkReport.good_qty).desc())
        )
        rows = (await self.session.execute(stmt)).all()
        names = {
            eid: name
            for eid, name in (
                await self.session.execute(
                    select(Employee.id, Employee.name).where(
                        Employee.id.in_([row.reporter_id for row in rows] or [0])
                    )
                )
            ).all()
        }
        items = []
        for row in rows:
            good = dec(row.good)
            minutes = dec(row.minutes)
            items.append({
                "employeeId": row.reporter_id,
                "employeeName": names.get(row.reporter_id, str(row.reporter_id)),
                "goodQty": float(q4(good)),
                "defectQty": float(q4(dec(row.defect))),
                "durationMinutes": float(q4(minutes)),
                "wageAmount": float(q2(row.wage)),
                "reportCount": int(row.reports),
                "qtyPerHour": round(float(good) / (float(minutes) / 60), 4) if minutes else 0,
                "defectRate": round(float(dec(row.defect)) / float(good + dec(row.defect)), 4)
                if (good + dec(row.defect)) else 0,
            })
        return {
            "dateFrom": start.date().isoformat(),
            "dateTo": (end - dt.timedelta(days=1)).date().isoformat(),
            "list": items,
        }

    async def defect_rate(self, params: Mapping[str, Any]) -> dict:
        clause, start, end = self._report_filter(params)
        column = {
            "product": WorkReport.product_id,
            "process": WorkReport.process_id,
            "date": func.date(WorkReport.end_at),
        }.get(str(get(params, "dim", "process")), WorkReport.process_id)
        stmt = (
            select(
                column.label("key"),
                func.sum(WorkReport.defect_qty).label("defect"),
                func.sum(WorkReport.good_qty).label("good"),
            )
            .where(*clause)
            .group_by(column)
            .order_by(func.sum(WorkReport.defect_qty).desc())
        )
        rows = (await self.session.execute(stmt)).all()
        items = await self._labels(
            str(get(params, "dim", "process")),
            [(row.key, dec(row.good), dec(row.defect), 0) for row in rows],
        )
        return {
            "dateFrom": start.date().isoformat(),
            "dateTo": (end - dt.timedelta(days=1)).date().isoformat(),
            "list": items,
        }

    async def task_progress(self, params: Mapping[str, Any]) -> dict:
        stmt = select(
            WorkOrderTask.status, func.count(WorkOrderTask.id)
        ).where(WorkOrderTask.tenant_id == self.tenant_id, WorkOrderTask.is_deleted == 0)
        if get(params, "woId"):
            stmt = stmt.where(WorkOrderTask.wo_id == int(get(params, "woId")))
        rows = (await self.session.execute(stmt.group_by(WorkOrderTask.status))).all()
        return {"list": [{"status": status, "count": int(count)} for status, count in rows]}

    async def wage_stats(self, params: Mapping[str, Any]) -> dict:
        period_month = month_of(get(params, "month") or dt.date.today())
        stmt = (
            select(
                WageDetail.employee_id,
                func.sum(WageDetail.piece_amount).label("piece"),
                func.sum(WageDetail.time_amount).label("time"),
                func.sum(WageDetail.point_amount).label("point"),
                func.sum(WageDetail.adjust_amount).label("adjust"),
                func.sum(WageDetail.deduct_amount).label("deduct"),
                func.sum(WageDetail.total_amount).label("total"),
            )
            .where(WageDetail.tenant_id == self.tenant_id, WageDetail.period_month == period_month)
            .group_by(WageDetail.employee_id)
            .order_by(func.sum(WageDetail.total_amount).desc())
        )
        rows = (await self.session.execute(stmt)).all()
        items = [
            {
                "employeeId": row.employee_id,
                "pieceAmount": float(q2(row.piece)),
                "timeAmount": float(q2(row.time)),
                "pointAmount": float(q2(row.point)),
                "adjustAmount": float(q2(row.adjust)),
                "deductAmount": float(q2(row.deduct)),
                "totalAmount": float(q2(row.total)),
            }
            for row in rows
        ]
        return {
            "month": period_month,
            "list": items,
            "totalAmount": round(sum(item["totalAmount"] for item in items), 2),
        }

    # ------------------------------------------------------------ 库存
    async def stock_turnover(self, params: Mapping[str, Any]) -> dict:
        start, end = self._range(params)
        out_stmt = (
            select(StockTxn.product_id, func.sum(StockTxn.qty).label("out_qty"))
            .where(
                StockTxn.tenant_id == self.tenant_id,
                StockTxn.direction < 0,
                StockTxn.occurred_at >= start,
                StockTxn.occurred_at < end,
            )
            .group_by(StockTxn.product_id)
        )
        out_rows = {row.product_id: dec(row.out_qty) for row in (await self.session.execute(out_stmt)).all()}
        bal_stmt = (
            select(StockBalance.product_id, func.sum(StockBalance.qty).label("qty"),
                   func.sum(StockBalance.qty * StockBalance.avg_cost).label("amount"))
            .where(StockBalance.tenant_id == self.tenant_id)
            .group_by(StockBalance.product_id)
        )
        bal_rows = (await self.session.execute(bal_stmt)).all()
        products = {
            pid: (code, name)
            for pid, code, name in (
                await self.session.execute(
                    select(Product.id, Product.code, Product.name).where(
                        Product.id.in_([row.product_id for row in bal_rows] or [0])
                    )
                )
            ).all()
        }
        items = []
        for row in bal_rows:
            out_qty = out_rows.get(row.product_id, ZERO)
            stock_qty = dec(row.qty)
            avg = (dec(row.amount) / stock_qty) if stock_qty else ZERO
            code, name = products.get(row.product_id, ("", ""))
            items.append({
                "productId": row.product_id,
                "productCode": code,
                "productName": name,
                "stockQty": float(q4(stock_qty)),
                "avgCost": round(float(avg), 4),
                "outQty": float(q4(out_qty)),
                "turnoverRate": round(float(out_qty) / float(stock_qty), 4) if stock_qty else 0,
            })
        items.sort(key=lambda item: item["turnoverRate"], reverse=True)
        return {
            "dateFrom": start.date().isoformat(),
            "dateTo": (end - dt.timedelta(days=1)).date().isoformat(),
            "list": items,
        }

    # ------------------------------------------------------------ 交付
    async def delivery_rate(self, params: Mapping[str, Any]) -> dict:
        start, end = self._range(params)
        stmt = select(WorkOrder).where(
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.is_deleted == 0,
            WorkOrder.created_at >= start,
            WorkOrder.created_at < end,
        )
        orders = list((await self.session.execute(stmt)).scalars().all())
        total = len(orders)
        finished = [order for order in orders if order.status in ("FINISHED", "CLOSED")]
        on_time = [
            order for order in finished
            if order.plan_end_at is None or (order.finished_at or order.updated_at) <= order.plan_end_at
        ]
        return {
            "dateFrom": start.date().isoformat(),
            "dateTo": (end - dt.timedelta(days=1)).date().isoformat(),
            "totalOrders": total,
            "finishedOrders": len(finished),
            "onTimeOrders": len(on_time),
            "finishRate": round(len(finished) / total, 4) if total else 0,
            "onTimeRate": round(len(on_time) / len(finished), 4) if finished else 0,
        }

    # ------------------------------------------------------------ 看板
    async def dashboard(self, params: Mapping[str, Any] | None = None) -> dict:
        today = dt.date.today()
        start = dt.datetime.combine(today, dt.time.min)
        end = start + dt.timedelta(days=1)
        clause = [
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.is_reverse == 0,
            WorkReport.approve_status.in_(COUNTED_STATUSES),
            WorkReport.end_at >= start,
            WorkReport.end_at < end,
        ]
        today_row = (
            await self.session.execute(
                select(
                    func.coalesce(func.sum(WorkReport.good_qty), 0),
                    func.coalesce(func.sum(WorkReport.defect_qty), 0),
                    func.count(WorkReport.id),
                ).where(*clause)
            )
        ).one()
        running = (
            await self.session.execute(
                select(func.count(WorkOrder.id)).where(
                    WorkOrder.tenant_id == self.tenant_id,
                    WorkOrder.status == "RUNNING",
                    WorkOrder.is_deleted == 0,
                )
            )
        ).scalar()
        pending_reports = (
            await self.session.execute(
                select(func.count(WorkReport.id)).where(
                    WorkReport.tenant_id == self.tenant_id,
                    WorkReport.approve_status == "PENDING",
                    WorkReport.is_reverse == 0,
                )
            )
        ).scalar()
        output = await self.production_output({"dim": "date"})
        return {
            "date": today.isoformat(),
            "todayGoodQty": float(q4(today_row[0])),
            "todayDefectQty": float(q4(today_row[1])),
            "todayReportCount": int(today_row[2]),
            "runningWorkOrders": int(running or 0),
            "pendingApprovals": int(pending_reports or 0),
            "trend": output["list"],
        }

    async def screen(self, params: Mapping[str, Any] | None = None) -> dict:
        """车间大屏数据（产量趋势 + 工单进度 + 不良 TOP）。"""
        output = await self.production_output({"dim": "process"})
        progress = await self.task_progress({})
        defects = await self.defect_rate({"dim": "process"})
        wo_rows = await self.session.execute(
            select(WorkOrder.wo_no, WorkOrder.plan_qty, WorkOrder.good_qty_total,
                   WorkOrder.status)
            .where(WorkOrder.tenant_id == self.tenant_id, WorkOrder.is_deleted == 0)
            .order_by(WorkOrder.id.desc())
            .limit(10)
        )
        return {
            "generatedAt": dt.datetime.now().isoformat(timespec="seconds"),
            "output": output["list"],
            "tasks": progress["list"],
            "defects": defects["list"],
            "workOrders": [
                {
                    "woNo": wo_no,
                    "planQty": float(dec(plan)),
                    "finishQty": float(dec(finish)),
                    "status": status,
                }
                for wo_no, plan, finish, status in wo_rows.all()
            ],
        }

    async def export_rows(self, code: str, params: Mapping[str, Any]) -> dict:
        data = await self.query(code, params)
        rows = data.get("list") or []
        return {
            "code": code,
            "columns": list(rows[0].keys()) if rows else [],
            "rows": rows,
            "total": len(rows),
            "generatedAt": dt.datetime.now().isoformat(timespec="seconds"),
        }


__all__ = ["ReportService", "CATALOG", "REPORT_CODES"]
