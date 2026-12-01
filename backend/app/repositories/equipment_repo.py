"""设备运行仓储：保养计划、点检记录、设备日报。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select

from app.models.equipment import DeviceDailyReport, DeviceMaintenancePlan, DeviceSpotCheck
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class DeviceMaintenancePlanRepo(BaseRepository):
    model = DeviceMaintenancePlan
    entity = "保养计划"
    spec = SearchSpec(
        model=DeviceMaintenancePlan,
        filters={"id": "id", "planNo": "plan_no", "deviceId": "device_id", "kind": "kind",
                 "status": "status", "executorId": "executor_id"},
        sorts={"planDate": "plan_date", "createdAt": "created_at"},
        keyword_columns=("plan_no", "device_code", "device_name"),
        default_sort=("plan_date", "id"),
        date_columns=("plan_date", "done_date", "created_at"),
    )


class DeviceSpotCheckRepo(BaseRepository):
    model = DeviceSpotCheck
    entity = "点检记录"
    spec = SearchSpec(
        model=DeviceSpotCheck,
        filters={"id": "id", "deviceId": "device_id", "result": "result",
                 "shift": "shift", "reportId": "reported", "checkerId": "checker_id"},
        sorts={"checkDate": "check_date", "createdAt": "created_at"},
        keyword_columns=("device_code", "device_name", "abnormal_desc"),
        default_sort=("-check_date", "-id"),
        date_columns=("check_date", "created_at"),
    )


class DeviceDailyReportRepo(BaseRepository):
    model = DeviceDailyReport
    entity = "设备日报"
    spec = SearchSpec(
        model=DeviceDailyReport,
        filters={"id": "id", "deviceId": "device_id", "reportDate": "report_date"},
        sorts={"reportDate": "report_date"},
        keyword_columns=("device_code", "device_name"),
        default_sort=("-report_date", "-id"),
        date_columns=("report_date",),
    )

    async def of_device(self, device_id: int, *, since: dt.date) -> list[DeviceDailyReport]:
        stmt = (
            select(DeviceDailyReport)
            .where(
                DeviceDailyReport.tenant_id == self.tenant_id,
                DeviceDailyReport.device_id == device_id,
                DeviceDailyReport.is_deleted == 0,
                DeviceDailyReport.report_date >= since,
            )
            .order_by(DeviceDailyReport.report_date.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def sum_between(self, device_id: int, start: dt.date, end: dt.date) -> dict:
        stmt = select(
            func.coalesce(func.sum(DeviceDailyReport.run_minutes), 0),
            func.coalesce(func.sum(DeviceDailyReport.down_minutes), 0),
            func.coalesce(func.sum(DeviceDailyReport.available_minutes), 0),
            func.coalesce(func.sum(DeviceDailyReport.output_qty), 0),
        ).where(
            DeviceDailyReport.tenant_id == self.tenant_id,
            DeviceDailyReport.device_id == device_id,
            DeviceDailyReport.is_deleted == 0,
            DeviceDailyReport.report_date >= start,
            DeviceDailyReport.report_date <= end,
        )
        run_minutes, down_minutes, available_minutes, output_qty = (
            await self.session.execute(stmt)
        ).one()
        return {
            "runMinutes": float(run_minutes or 0),
            "downMinutes": float(down_minutes or 0),
            "availableMinutes": float(available_minutes or 0),
            "outputQty": float(output_qty or 0),
        }


__all__ = ["DeviceMaintenancePlanRepo", "DeviceSpotCheckRepo", "DeviceDailyReportRepo"]
