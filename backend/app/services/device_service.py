"""设备执行层服务：设备台账、稼动率、保养、点检、日报。

职责边界：
* 设备**主数据**的增删改查仍由 ``DeviceService``（``CrudService``）负责，权限沿用
  ``master:*``，避免影响既有基础资料页面与测试。
* 本服务只承载「执行类」动作（保养/点检/日报/稼动率），权限为
  ``device:maintain`` / ``device:report``。

稼动率两种口径（``Device.utilization_mode``）：

* ``REPORT_DERIVED``（默认）—— 用 ``work_report.duration_min`` 汇总，无需额外录入；
* ``MANUAL`` —— 用设备日报 ``device_daily_report.run_minutes``，适合无报工的设备。

``Device.available_hours`` 语义为**每日可用工时（分钟，默认 480）**，为避免既有
数据需要迁移，字段名保持历史拼写。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import Device
from app.models.work_report import WorkReport
from app.repositories.equipment_repo import (
    DeviceDailyReportRepo,
    DeviceMaintenancePlanRepo,
    DeviceSpotCheckRepo,
)
from app.repositories.master_repo import DeviceRepo
from app.schemas.serializer import serialize_row
from app.services.base import BaseService, dec, get, required

DEVICE_STATUS = {
    "RUNNING": {"label": "运行中", "color": "green"},
    "IDLE": {"label": "待机", "color": "blue"},
    "REPAIR": {"label": "维修中", "color": "orange"},
    "DISABLED": {"label": "停用", "color": "gray"},
}

DEVICE_STATUS_ALIASES = {"ACTIVE": "RUNNING"}

MAINTENANCE_KIND = {
    "PREVENTIVE": "预防性保养",
    "PREDICTIVE": "预测性维护",
    "CALIBRATION": "校准",
}

PLAN_STATUS = {
    "PENDING": {"label": "待执行", "color": "blue"},
    "DONE": {"label": "已完成", "color": "green"},
    "OVERDUE": {"label": "已逾期", "color": "red"},
    "SKIPPED": {"label": "已跳过", "color": "gray"},
}


def normalize_status(value: Any) -> str:
    status = str(value or "RUNNING").upper()
    return DEVICE_STATUS_ALIASES.get(status, status)


class DeviceOpsService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.devices = DeviceRepo(session)
        self.plans = DeviceMaintenancePlanRepo(session)
        self.checks = DeviceSpotCheckRepo(session)
        self.daily = DeviceDailyReportRepo(session)

    # ------------------------------------------------------------------ 元数据
    def meta(self) -> dict:
        return {
            "status": [{"value": key, **value} for key, value in DEVICE_STATUS.items()],
            "maintenanceKind": [
                {"value": key, "label": value} for key, value in MAINTENANCE_KIND.items()
            ],
            "planStatus": [{"value": key, **value} for key, value in PLAN_STATUS.items()],
            "utilizationMode": [
                {"value": "REPORT_DERIVED", "label": "按报工工时"},
                {"value": "MANUAL", "label": "按设备日报"},
            ],
        }

    # ------------------------------------------------------------------ 台账
    async def ledger(self, params: Mapping[str, Any] | None = None) -> dict:
        """设备台账：附带状态标签、保养到期提醒。"""
        query = dict(params or {})
        today = dt.date.today()
        warn_days = int(query.get("warnDays") or 7)
        page = await self.devices.paginate(query)
        items = [await self._enrich(row, today=today, warn_days=warn_days) for row in page.items]
        return {
            "items": items,
            "total": page.total,
            "page": page.page,
            "pageSize": page.page_size,
        }

    async def _enrich(self, row: Device, *, today: dt.date, warn_days: int) -> dict:
        data = serialize_row(row)
        status = normalize_status(row.status)
        data["status"] = status
        data["statusLabel"] = DEVICE_STATUS.get(status, {}).get("label", status)
        data["statusColor"] = DEVICE_STATUS.get(status, {}).get("color", "gray")
        due = row.next_maintenance_date
        data["maintenanceDue"] = bool(due and due <= today)
        data["maintenanceWarn"] = bool(due and today < due <= today + dt.timedelta(days=warn_days))
        data["daysToMaintenance"] = (due - today).days if due else None
        return data

    # ------------------------------------------------------------------ 详情/稼动率
    async def detail(self, device_id: int, *, days: int = 7) -> dict:
        row = await self.devices.require(device_id, message="设备不存在")
        today = dt.date.today()
        data = await self._enrich(row, today=today, warn_days=7)
        trend = await self.utilization(device_id, days=days)
        data["trend"] = trend["days"]
        data["gauge"] = trend["gauge"]
        data["recentPlans"] = [
            self._plan_payload(item)
            for item in await self.plans.find_all(device_id=device_id, limit=5,
                                                 order_by="-plan_date")
        ]
        data["recentChecks"] = [
            serialize_row(item)
            for item in await self.checks.find_all(device_id=device_id, limit=5,
                                                    order_by="-check_date")
        ]
        return data

    async def utilization(self, device_id: int, *, days: int = 7) -> dict:
        row = await self.devices.require(device_id, message="设备不存在")
        days = max(1, min(int(days or 7), 31))
        today = dt.date.today()
        start = today - dt.timedelta(days=days - 1)
        mode = str(row.utilization_mode or "REPORT_DERIVED").upper()
        available_min = float(dec(row.available_hours, "480")) or 480.0

        buckets: dict[dt.date, dict[str, float]] = {
            start + dt.timedelta(days=offset): {"run": 0.0, "down": 0.0, "output": 0.0}
            for offset in range(days)
        }

        if mode == "MANUAL":
            for report in await self.daily.of_device(device_id, since=start):
                slot = buckets.get(report.report_date)
                if slot is None:
                    continue
                slot["run"] += float(dec(report.run_minutes))
                slot["down"] += float(dec(report.down_minutes))
                slot["output"] += float(dec(report.output_qty))
        else:
            stmt = select(
                WorkReport.end_at, WorkReport.duration_min, WorkReport.good_qty
            ).where(
                WorkReport.tenant_id == self.tenant_id,
                WorkReport.device_id == device_id,
                WorkReport.is_deleted == 0,
                WorkReport.is_reverse == 0,
                WorkReport.end_at >= dt.datetime.combine(start, dt.time()),
            )
            for end_at, duration, good in (await self.session.execute(stmt)).all():
                if end_at is None:
                    continue
                slot = buckets.get(end_at.date())
                if slot is None:
                    continue
                slot["run"] += float(dec(duration))
                slot["output"] += float(dec(good))

        trend: list[dict] = []
        total_run = 0.0
        total_down = 0.0
        for day in sorted(buckets):
            slot = buckets[day]
            rate = 100.0 if available_min <= 0 else min(slot["run"] / available_min * 100.0, 100.0)
            total_run += slot["run"]
            total_down += slot["down"]
            trend.append({
                "date": day.isoformat(),
                "runMinutes": round(slot["run"], 2),
                "downMinutes": round(slot["down"], 2),
                "outputQty": round(slot["output"], 2),
                "utilization": round(rate, 1),
            })
        capacity = available_min * days
        average = 0.0 if capacity <= 0 else min(total_run / capacity * 100.0, 100.0)
        return {
            "deviceId": device_id,
            "mode": mode,
            "dayCount": days,
            "availableMinutesPerDay": available_min,
            "days": trend,
            "gauge": {
                "utilization": round(average, 1),
                "runMinutes": round(total_run, 2),
                "downMinutes": round(total_down, 2),
                "capacityMinutes": round(capacity, 2),
            },
        }

    # ------------------------------------------------------------------ 保养
    async def maintenance_due(self, *, days: int = 7, limit: int = 100) -> dict:
        today = dt.date.today()
        warn_days = max(0, int(days))
        deadline = today + dt.timedelta(days=warn_days)
        devices = [
            row
            for row in await self.devices.find_all(limit=1000)
            if row.next_maintenance_date and row.next_maintenance_date <= deadline
        ]
        items = [await self._enrich(row, today=today, warn_days=warn_days) for row in devices]
        items.sort(key=lambda item: item.get("daysToMaintenance") or 0)

        plan_items = [
            self._plan_payload(plan, today=today)
            for plan in await self.plans.find_all(limit=limit, order_by="-plan_date")
        ]
        return {
            "devices": items[:limit],
            "plans": plan_items,
            "overdue": sum(1 for item in plan_items if item["status"] == "OVERDUE"),
            "dueSoon": sum(1 for item in items if item.get("maintenanceWarn")),
        }

    def _plan_payload(self, plan, *, today: dt.date | None = None) -> dict:
        today = today or dt.date.today()
        data = serialize_row(plan)
        if plan.done_date:
            data["status"] = "DONE"
        elif plan.plan_date and plan.plan_date < today:
            data["status"] = "OVERDUE"
        data["statusLabel"] = PLAN_STATUS.get(data["status"], {}).get("label", data["status"])
        data["kindLabel"] = MAINTENANCE_KIND.get(plan.kind, plan.kind)
        return data

    @transactional
    async def maintain(self, device_id: int, payload: Mapping[str, Any]) -> dict:
        device = await self.devices.require(device_id, message="设备不存在")
        plan_date = payload.get("planDate") or dt.date.today()
        done = bool(get(payload, "done"))
        cost = dec(get(payload, "cost"))
        cycle = int(get(payload, "cycleDays") or device.maintenance_cycle_days or 0)
        plan_id = get(payload, "planId")

        if plan_id:
            plan = await self.plans.require(int(plan_id), message="保养计划不存在")
            self.plans.set_fields(plan, {
                "status": "DONE" if done else "PENDING",
                "done_date": dt.date.today() if done else None,
                "cost": cost,
                "executor_id": self.user_id,
                "executor_name": get(payload, "executorName") or plan.executor_name,
                "note": get(payload, "note") or plan.note,
            })
        else:
            seq = await self.plans.count() + 1
            plan = self.plans.new(
                plan_no=f"MP{int(self.tenant_id)}{seq:05d}",
                device_id=device.id,
                device_code=device.code,
                device_name=device.name,
                kind=str(get(payload, "kind") or "PREVENTIVE").upper(),
                cycle_days=cycle,
                plan_date=plan_date,
                done_date=dt.date.today() if done else None,
                status="DONE" if done else "PENDING",
                executor_id=self.user_id,
                executor_name=get(payload, "executorName"),
                items=get(payload, "items"),
                cost=cost,
                note=get(payload, "note"),
            )
        await self.session.flush()

        if done:
            device.last_maintain_at = dt.datetime.now()
            device.next_maintenance_date = (
                dt.date.today() + dt.timedelta(days=cycle) if cycle > 0 else None
            )
            if normalize_status(device.status) == "REPAIR":
                device.status = "RUNNING"
            await self.session.flush()
        return self._plan_payload(plan)

    # ------------------------------------------------------------------ 点检
    @transactional
    async def spot_check(self, device_id: int, payload: Mapping[str, Any]) -> dict:
        device = await self.devices.require(device_id, message="设备不存在")
        result = str(required(payload, "result", "点检结果")).upper()
        if result not in {"OK", "NG"}:
            raise AppError(
                ErrorCode.ENUM_INVALID,
                "点检结果只能是 OK / NG",
                detail={"field": "result", "value": result},
            )
        record = self.checks.new(
            device_id=device.id,
            device_code=device.code,
            device_name=device.name,
            check_date=payload.get("checkDate") or dt.date.today(),
            shift=str(get(payload, "shift") or "DAY").upper(),
            result=result,
            items=get(payload, "items"),
            abnormal_desc=get(payload, "abnormalDesc"),
            reported=1 if (result == "NG" and get(payload, "reported", True)) else 0,
            checker_id=self.user_id,
            checker_name=get(payload, "checkerName"),
            photo_urls=get(payload, "photoUrls") or [],
        )
        await self.session.flush()
        if result == "NG":
            device.status = "REPAIR"
            await self.session.flush()
        return serialize_row(record)

    async def check_history(self, device_id: int | None = None, *, limit: int = 100) -> list[dict]:
        rows = await self.checks.find_all(
            device_id=device_id, limit=limit, order_by="-check_date"
        )
        return [serialize_row(row) for row in rows]

    # ------------------------------------------------------------------ 日报
    @transactional
    async def daily_report(self, device_id: int, payload: Mapping[str, Any]) -> dict:
        device = await self.devices.require(device_id, message="设备不存在")
        report_date = payload.get("reportDate") or dt.date.today()
        run_minutes = dec(required(payload, "runMinutes", "运行时长"))
        down_minutes = dec(get(payload, "downMinutes"))
        available = dec(get(payload, "availableMinutes") or None) or dec(
            device.available_hours, "480"
        )
        values = {
            "device_id": device.id,
            "device_code": device.code,
            "device_name": device.name,
            "report_date": report_date,
            "run_minutes": run_minutes,
            "down_minutes": down_minutes,
            "available_minutes": available,
            "output_qty": dec(get(payload, "outputQty")),
            "down_reason": get(payload, "downReason"),
            "reporter_id": self.user_id,
            "reporter_name": get(payload, "reporterName"),
            "note": get(payload, "note"),
            "reported_at": dt.datetime.now(),
        }
        existing = await self.daily.find_one(device_id=device.id, report_date=report_date)
        if existing is not None:
            self.daily.set_fields(existing, values)
            await self.session.flush()
            return serialize_row(existing)
        record = self.daily.new(**values)
        await self.session.flush()
        return serialize_row(record)


__all__ = [
    "DeviceOpsService",
    "DEVICE_STATUS",
    "DEVICE_STATUS_ALIASES",
    "MAINTENANCE_KIND",
    "PLAN_STATUS",
    "normalize_status",
]
