"""工资域仓储：工资明细、期间、调整单、重算日志。"""

from __future__ import annotations

from sqlalchemy import func, select

from app.models.wage import WageAdjustment, WageDetail, WagePeriod, WageRecalcLog
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class WageDetailRepo(BaseRepository):
    model = WageDetail
    entity = "工资明细"
    spec = SearchSpec(
        model=WageDetail,
        filters={
            "id": "id",
            "employeeId": "employee_id",
            "employeeNo": "employee_no",
            "periodMonth": "period_month",
            "workDate": "work_date",
            "locked": "locked",
        },
        sorts={"workDate": "work_date", "totalAmount": "total_amount", "employeeId": "employee_id"},
        keyword_columns=("employee_no", "employee_name"),
        default_sort=("-work_date",),
        date_columns=("work_date",),
    )

    async def by_key(self, employee_id: int, work_date) -> WageDetail | None:
        stmt = self.query().where(
            WageDetail.employee_id == employee_id, WageDetail.work_date == work_date
        )
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    async def month_rows(self, period_month: str, employee_id: int | None = None) -> list[WageDetail]:
        stmt = self.query().where(WageDetail.period_month == period_month)
        if employee_id:
            stmt = stmt.where(WageDetail.employee_id == employee_id)
        stmt = stmt.order_by(WageDetail.employee_id.asc(), WageDetail.work_date.asc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def month_sum(self, period_month: str) -> tuple[int, float]:
        stmt = select(
            func.count(WageDetail.id), func.coalesce(func.sum(WageDetail.total_amount), 0)
        ).where(
            WageDetail.tenant_id == self.tenant_id,
            WageDetail.period_month == period_month,
            WageDetail.is_deleted == 0,
        )
        count, total = (await self.session.execute(stmt)).one()
        return int(count or 0), float(total or 0)


class WagePeriodRepo(BaseRepository):
    model = WagePeriod
    entity = "工资期间"
    spec = SearchSpec(
        model=WagePeriod,
        filters={"periodMonth": "period_month", "status": "status"},
        sorts={"periodMonth": "period_month"},
        default_sort=("-period_month",),
    )

    async def by_month(self, period_month: str) -> WagePeriod | None:
        return await self.find_one(period_month=period_month)

    async def is_locked(self, period_month: str) -> bool:
        period = await self.by_month(period_month)
        return bool(period and period.status == "LOCKED")


class WageAdjustmentRepo(BaseRepository):
    model = WageAdjustment
    entity = "工资调整单"
    spec = SearchSpec(
        model=WageAdjustment,
        filters={
            "id": "id",
            "adjustNo": "adjust_no",
            "employeeId": "employee_id",
            "periodMonth": "period_month",
            "adjustType": "adjust_type",
            "approvalStatus": "approval_status",
            "effective": "effective",
        },
        sorts={"createdAt": "created_at", "amount": "amount"},
        keyword_columns=("adjust_no", "employee_name", "reason"),
        default_sort=("-created_at",),
    )

    async def approved_sum(self, period_month: str) -> dict[int, tuple[float, float]]:
        """返回 {employee_id: (加项合计, 扣项合计)}，仅统计已审批生效的调整单。"""
        stmt = select(
            WageAdjustment.employee_id, WageAdjustment.amount
        ).where(
            WageAdjustment.tenant_id == self.tenant_id,
            WageAdjustment.period_month == period_month,
            WageAdjustment.approval_status == "APPROVED",
            WageAdjustment.effective == 1,
            WageAdjustment.is_deleted == 0,
        )
        result: dict[int, list[float]] = {}
        for employee_id, amount in (await self.session.execute(stmt)).all():
            bucket = result.setdefault(int(employee_id), [0.0, 0.0])
            value = float(amount or 0)
            if value >= 0:
                bucket[0] += value
            else:
                bucket[1] += -value
        return {key: (value[0], value[1]) for key, value in result.items()}


class WageRecalcLogRepo(BaseRepository):
    model = WageRecalcLog
    entity = "工资重算日志"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=WageRecalcLog,
        filters={"periodMonth": "period_month", "employeeId": "employee_id", "scope": "scope"},
        sorts={"createdAt": "created_at"},
        default_sort=("-id",),
    )
