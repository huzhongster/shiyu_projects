"""工资服务：日/月统计、明细重算、期间锁定、调整单审批。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Mapping, Sequence

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.wage import WageAdjustment, WageDetail, WagePeriod, WageRecalcLog
from app.models.work_report import WorkReport
from app.repositories.master_repo import EmployeeRepo
from app.repositories.production_repo import ReportRepo
from app.repositories.wage_repo import (
    WageAdjustmentRepo,
    WageDetailRepo,
    WagePeriodRepo,
    WageRecalcLogRepo,
)
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService, as_id_list, dec, get, month_of, q2, required
from app.services.numbering import NumberService
from app.services.pay_engine import money
from app.services.state_machines import transit


class WageService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.details = WageDetailRepo(session)
        self.period_repo = WagePeriodRepo(session)
        self.adjustments = WageAdjustmentRepo(session)
        self.logs = WageRecalcLogRepo(session)
        self.reports = ReportRepo(session)
        self.employees = EmployeeRepo(session)
        self.numbering = NumberService(session)

    # ------------------------------------------------------------------ 查询
    async def daily(self, params: Mapping[str, Any]) -> dict:
        period_month = month_of(get(params, "month") or dt.date.today())
        employee_id = get(params, "employeeId")
        if employee_id is None:
            employee_id = self.employee_id
        rows = await self.details.month_rows(period_month, int(employee_id) if employee_id else None)
        date_from = get(params, "dateFrom") or get(params, "startDate")
        date_to = get(params, "dateTo") or get(params, "endDate")
        if date_from:
            start = dt.date.fromisoformat(str(date_from)[:10])
            rows = [row for row in rows if row.work_date >= start]
        if date_to:
            end = dt.date.fromisoformat(str(date_to)[:10])
            rows = [row for row in rows if row.work_date <= end]
        total = money(sum((dec(row.total_amount) for row in rows), Decimal("0")))
        return {
            "list": serialize_list(rows),
            "total": float(total),
            "count": len(rows),
            "month": period_month,
        }

    async def mine(self, params: Mapping[str, Any]) -> dict:
        if not self.employee_id:
            raise AppError(ErrorCode.FORBIDDEN_DATA_SCOPE, "当前账号未绑定员工，无法查看个人工资")
        return await self.daily({**params, "employeeId": self.employee_id})

    async def summary(self, params: Mapping[str, Any]) -> dict:
        period_month = month_of(get(params, "month") or dt.date.today())
        employee_id = get(params, "employeeId")
        rows = await self.details.month_rows(period_month, int(employee_id) if employee_id else None)
        grouped: dict[int, dict] = {}
        for row in rows:
            item = grouped.setdefault(
                row.employee_id,
                {
                    "employeeId": row.employee_id,
                    "employeeNo": row.employee_no,
                    "employeeName": row.employee_name,
                    "pieceQty": Decimal("0"),
                    "pieceAmount": Decimal("0"),
                    "timeMinutes": Decimal("0"),
                    "timeAmount": Decimal("0"),
                    "pointQty": Decimal("0"),
                    "pointAmount": Decimal("0"),
                    "adjustAmount": Decimal("0"),
                    "deductAmount": Decimal("0"),
                    "totalAmount": Decimal("0"),
                    "days": 0,
                },
            )
            for key in (
                "piece_qty",
                "piece_amount",
                "time_minutes",
                "time_amount",
                "point_qty",
                "point_amount",
                "adjust_amount",
                "deduct_amount",
                "total_amount",
            ):
                camel = "".join(part.capitalize() if idx else part for idx, part in enumerate(key.split("_")))
                item[camel] = dec(item[camel]) + dec(getattr(row, key))
            item["days"] = int(item["days"]) + 1
        items = [
            {**group, **{key: float(value) for key, value in group.items() if isinstance(value, Decimal)}}
            for group in grouped.values()
        ]
        items.sort(key=lambda row: row["totalAmount"], reverse=True)
        return {
            "month": period_month,
            "list": items,
            "count": len(items),
            "totalAmount": round(sum(row["totalAmount"] for row in items), 2),
            "locked": await self.period_repo.is_locked(period_month),
        }

    # ------------------------------------------------------------------ 重算
    @transactional
    async def recalc(self, payload: Mapping[str, Any]) -> dict:
        period_month = month_of(get(payload, "month") or dt.date.today())
        if await self.period_repo.is_locked(period_month):
            raise AppError(ErrorCode.PERIOD_LOCKED, "工资期间已锁定，请先解锁")
        employee_id = get(payload, "employeeId")
        start = dt.date.fromisoformat(f"{period_month}-01")
        if start.month == 12:
            end = dt.date(start.year + 1, 1, 1)
        else:
            end = dt.date(start.year, start.month + 1, 1)

        stmt = self.reports.query().where(
            WorkReport.end_at >= dt.datetime.combine(start, dt.time.min),
            WorkReport.end_at < dt.datetime.combine(end, dt.time.min),
            WorkReport.is_reverse == 0,
        )
        if employee_id:
            stmt = stmt.where(WorkReport.reporter_id == int(employee_id))
        counted = [
            row
            for row in (await self.session.execute(stmt)).scalars().all()
            if row.approve_status in ("NONE", "APPROVED")
        ]
        touched = int(employee_id) if employee_id else 0
        synced = 0
        for report in counted:
            if not report.reporter_id:
                # 无报工人的报工（如导入口 / 历史脏数据）不参与计件，直接跳过，
                # 否则 wage_detail.employee_id 非空约束会让整月重算 500
                continue
            work_date = (report.end_at or report.created_at or dt.datetime.now()).date()
            detail = await self.details.by_key(report.reporter_id, work_date)
            if detail is None:
                detail = WageDetail(
                    tenant_id=self.tenant_id,
                    employee_id=report.reporter_id,
                    employee_name=report.reporter_name,
                    work_date=work_date,
                    period_month=period_month,
                    total_amount=Decimal("0"),
                    adjust_amount=Decimal("0"),
                    deduct_amount=Decimal("0"),
                    round_adjust=Decimal("0"),
                    report_count=0,
                )
                self.session.add(detail)
                await self.session.flush()
            synced += 1
            _ = detail
        await self._rebuild(period_month, int(employee_id) if employee_id else None)
        log = WageRecalcLog(
            tenant_id=self.tenant_id,
            period_month=period_month,
            employee_id=int(employee_id) if employee_id else None,
            operator_id=self.user_id,
            affected_rows=synced,
            scope="EMPLOYEE" if employee_id else "ALL",
            detail={"syncedReports": synced},
        )
        self.session.add(log)
        await self.session.flush()
        _ = touched
        return {
            "month": period_month,
            "syncedReports": synced,
            "logId": log.id,
            "employeeId": employee_id,
        }

    async def _rebuild(self, period_month: str, employee_id: int | None = None) -> int:
        start = dt.date.fromisoformat(f"{period_month}-01")
        end = dt.date(start.year + (1 if start.month == 12 else 0), 1 if start.month == 12 else start.month + 1, 1)
        stmt = self.reports.query().where(
            WorkReport.end_at >= dt.datetime.combine(start, dt.time.min),
            WorkReport.end_at < dt.datetime.combine(end, dt.time.min),
        )
        if employee_id:
            stmt = stmt.where(WorkReport.reporter_id == employee_id)
        rows = list((await self.session.execute(stmt)).scalars().all())
        buckets: dict[tuple[int, dt.date], dict[str, Any]] = {}
        for report in rows:
            counted = report.approve_status in ("NONE", "APPROVED") and not report.reversed_by
            if not counted:
                continue
            work_date = (report.end_at or report.created_at or dt.datetime.now()).date()
            bucket = buckets.setdefault((report.reporter_id or 0, work_date), {
                "employeeName": report.reporter_name,
                "piece_qty": Decimal("0"),
                "piece_amount": Decimal("0"),
                "time_minutes": Decimal("0"),
                "time_amount": Decimal("0"),
                "point_qty": Decimal("0"),
                "point_amount": Decimal("0"),
                "total": Decimal("0"),
                "count": 0,
            })
            amount = dec(report.wage_amount)
            if report.pricing_type == "TIME":
                bucket["time_minutes"] += dec(report.duration_min)
                bucket["time_amount"] += amount
            elif report.pricing_type == "POINT":
                bucket["point_qty"] += dec(report.point_qty)
                bucket["point_amount"] += amount
            else:
                bucket["piece_qty"] += dec(report.good_qty)
                bucket["piece_amount"] += amount
            bucket["total"] += amount
            bucket["count"] += 1

        adjustments = await self.adjustments.approved_sum(period_month)
        touched = 0
        for (emp_id, work_date), bucket in buckets.items():
            detail = await self.details.by_key(emp_id, work_date)
            if detail is None:
                detail = WageDetail(
                    tenant_id=self.tenant_id, employee_id=emp_id, work_date=work_date,
                    period_month=period_month,
                )
                self.session.add(detail)
            if detail.locked:
                continue
            detail.employee_name = detail.employee_name or bucket["employeeName"]
            detail.piece_qty = q2(bucket["piece_qty"])
            detail.piece_amount = money(bucket["piece_amount"])
            detail.time_minutes = q2(bucket["time_minutes"])
            detail.time_amount = money(bucket["time_amount"])
            detail.point_qty = q2(bucket["point_qty"])
            detail.point_amount = money(bucket["point_amount"])
            detail.report_count = int(bucket["count"])
            adjust_total, deduct_total = adjustments.get(emp_id, (0.0, 0.0))
            detail.adjust_amount = money(adjust_total)
            detail.deduct_amount = money(deduct_total)
            detail.total_amount = money(
                detail.piece_amount
                + detail.time_amount
                + detail.point_amount
                + detail.adjust_amount
                - detail.deduct_amount
                + dec(detail.round_adjust)
            )
            touched += 1
        await self.session.flush()
        return touched

    # ------------------------------------------------------------------ 期间
    async def periods(self) -> list[dict]:
        rows = await self.period_repo.find_all(order_by="-period_month")
        return serialize_list(rows)

    @transactional
    async def lock_period(self, payload: Mapping[str, Any]) -> dict:
        period_month = month_of(get(payload, "month") or dt.date.today())
        period = await self.period_repo.by_month(period_month)
        if period is None:
            period = WagePeriod(tenant_id=self.tenant_id, period_month=period_month, status="OPEN")
            self.session.add(period)
            await self.session.flush()
        if period.status == "LOCKED":
            raise AppError(ErrorCode.PERIOD_LOCKED, "工资期间已锁定")
        period.status = transit("wage_period", period.status, "LOCK")
        period.locked_by = self.user_id
        period.locked_at = dt.datetime.now()
        rows = await self.details.month_rows(period_month)
        for row in rows:
            row.locked = 1
        await self.session.flush()
        return {"month": period_month, "status": period.status, "lockedRows": len(rows)}

    @transactional
    async def unlock_period(self, payload: Mapping[str, Any]) -> dict:
        period_month = month_of(get(payload, "month") or dt.date.today())
        period = await self.period_repo.by_month(period_month)
        if period is None or period.status != "LOCKED":
            raise AppError(ErrorCode.INVALID_STATE, "工资期间未锁定")
        period.status = transit("wage_period", period.status, "UNLOCK")
        period.unlocked_by = self.user_id
        period.unlocked_at = dt.datetime.now()
        for row in await self.details.month_rows(period_month):
            row.locked = 0
        await self.session.flush()
        return {"month": period_month, "status": period.status}

    # ------------------------------------------------------------------ 调整单
    async def adjustments_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.adjustments.paginate(params, scope=self.data_scope())
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    @transactional
    async def create_adjustment(self, payload: Mapping[str, Any]) -> dict:
        employee_id = int(required(payload, "employeeId", "员工"))
        employee = await self.employees.require(employee_id, message="员工不存在")
        period_month = month_of(get(payload, "month") or dt.date.today())
        if await self.period_repo.is_locked(period_month):
            raise AppError(ErrorCode.PERIOD_LOCKED, "工资期间已锁定，不能新增调整")
        amount = money(get(payload, "amount", 0))
        if amount == 0:
            raise AppError(ErrorCode.QTY_RULE, "调整金额不能为 0")
        adjustment = WageAdjustment(
            tenant_id=self.tenant_id,
            adjust_no=await self.numbering.generate("wage_adjustment"),
            employee_id=employee.id,
            employee_name=employee.name,
            period_month=period_month,
            adjust_type=str(get(payload, "adjustType", "BONUS")),
            amount=amount,
            reason=get(payload, "reason"),
            approval_status="DRAFT",
            second_level=1 if get(payload, "secondLevel") else 0,
        )
        self.session.add(adjustment)
        await self.session.flush()
        return serialize_row(adjustment)

    @transactional
    async def submit_adjustment(self, adjustment_id: int) -> dict:
        adjustment = await self.adjustments.require(adjustment_id, message="调整单不存在")
        adjustment.approval_status = transit("adjustment", adjustment.approval_status, "SUBMIT")
        await self.session.flush()
        return serialize_row(adjustment)

    @transactional
    async def approve_adjustment(self, adjustment_id: int, payload: Mapping[str, Any]) -> dict:
        adjustment = await self.adjustments.require(adjustment_id, message="调整单不存在")
        if adjustment.approval_status == "DRAFT" and get(payload, "autoSubmit", True):
            adjustment.approval_status = transit("adjustment", adjustment.approval_status, "APPROVE")
        else:
            adjustment.approval_status = transit("adjustment", adjustment.approval_status, "APPROVE")
        adjustment.approver_id = self.user_id
        adjustment.approved_at = dt.datetime.now()
        await self.session.flush()
        await self._rebuild(adjustment.period_month, adjustment.employee_id)
        return serialize_row(adjustment)

    @transactional
    async def reject_adjustment(self, adjustment_id: int, payload: Mapping[str, Any]) -> dict:
        adjustment = await self.adjustments.require(adjustment_id, message="调整单不存在")
        reason = get(payload, "reason")
        if not reason:
            raise AppError(ErrorCode.MISSING_PARAM, "驳回原因必填", detail={"field": "reason"})
        adjustment.approval_status = transit("adjustment", adjustment.approval_status, "REJECT")
        adjustment.reject_reason = str(reason)[:255]
        await self.session.flush()
        return serialize_row(adjustment)

    @transactional
    async def delete_adjustment(self, adjustment_id: int) -> dict:
        adjustment = await self.adjustments.require(adjustment_id, message="调整单不存在")
        if adjustment.approval_status == "APPROVED":
            raise AppError(ErrorCode.RULE_VIOLATION, "已审批调整单不允许删除")
        await self.adjustments.soft_delete(adjustment)
        return {"success": True, "id": adjustment_id}

    async def employee_detail(self, employee_id: int, params: Mapping[str, Any]) -> dict:
        await self.employees.require(employee_id, message="员工不存在")
        return await self.daily({**params, "employeeId": employee_id})

    async def recalc_logs(self, params: Mapping[str, Any]) -> dict:
        result = await self.logs.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    async def batch_adjust_approve(self, payload: Mapping[str, Any]) -> dict:
        ids = as_id_list(get(payload, "ids"))
        success: list[int] = []
        failed: list[dict] = []
        for adjustment_id in ids:
            try:
                await self.approve_adjustment(adjustment_id, payload)
                success.append(adjustment_id)
            except AppError as exc:
                failed.append({"id": adjustment_id, "code": int(exc.code), "message": exc.message})
        return {"success": success, "failed": failed}


__all__ = ["WageService"]
