"""排产（MF-011~016）仓储：产能日历 / 例外日 / 排产运行记录。"""

from __future__ import annotations

import datetime as dt
from typing import Sequence

from sqlalchemy import select

from app.models.schedule import CapacityCalendar, CapacityException, ScheduleRun
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class CapacityCalendarRepo(BaseRepository):
    model = CapacityCalendar
    entity = "产能日历"
    spec = SearchSpec(
        model=CapacityCalendar,
        filters={
            "id": "id",
            "code": "code",
            "scopeType": "scope_type",
            "scopeId": "scope_id",
            "isDefault": "is_default",
            "enabled": "enabled",
            "status": "status",
        },
        sorts={
            "code": "code",
            "name": "name",
            "scopeType": "scope_type",
            "createdAt": "created_at",
        },
        keyword_columns=("code", "name", "scope_name", "note"),
        default_sort=("-is_default", "code"),
        date_columns=("created_at",),
    )

    async def default_of(self) -> CapacityCalendar | None:
        """全局默认日历（scope_type=FACTORY 且 is_default=1 优先）。"""
        stmt = (
            select(CapacityCalendar)
            .where(
                CapacityCalendar.tenant_id == self.tenant_id,
                CapacityCalendar.enabled == 1,
            )
            .order_by(CapacityCalendar.is_default.desc(), CapacityCalendar.id.asc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()

    async def for_scope(
        self, scope_type: str, scope_id: int | None
    ) -> CapacityCalendar | None:
        stmt = (
            select(CapacityCalendar)
            .where(
                CapacityCalendar.tenant_id == self.tenant_id,
                CapacityCalendar.enabled == 1,
                CapacityCalendar.scope_type == scope_type,
            )
            .order_by(CapacityCalendar.is_default.desc(), CapacityCalendar.id.asc())
            .limit(5)
        )
        if scope_id:
            stmt = stmt.where(
                (CapacityCalendar.scope_id == scope_id) | (CapacityCalendar.scope_id.is_(None))
            )
            rows = list((await self.session.execute(stmt)).scalars().all())
            for row in rows:
                if row.scope_id and int(row.scope_id) == int(scope_id):
                    return row
            return rows[0] if rows else None
        rows = list((await self.session.execute(stmt)).scalars().all())
        return rows[0] if rows else None


class CapacityExceptionRepo(BaseRepository):
    model = CapacityException
    entity = "产能例外"
    data_scoped = False
    spec = SearchSpec(
        model=CapacityException,
        filters={
            "id": "id",
            "calendarId": "calendar_id",
            "scopeType": "scope_type",
            "scopeId": "scope_id",
            "kind": "kind",
            "deviceId": "device_id",
        },
        sorts={"startDate": "start_date", "kind": "kind"},
        keyword_columns=("reason", "note"),
        default_sort=("-start_date", "-id"),
        date_columns=("start_date", "end_date"),
    )

    async def overlapping(
        self, start: dt.date, end: dt.date, *, device_id: int | None = None
    ) -> list[CapacityException]:
        stmt = select(CapacityException).where(
            CapacityException.tenant_id == self.tenant_id,
            CapacityException.start_date <= end,
            CapacityException.end_date >= start,
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        if device_id:
            rows = [
                row for row in rows
                if row.device_id in (None, device_id)
            ]
        return rows


class ScheduleRunRepo(BaseRepository):
    model = ScheduleRun
    entity = "排产记录"
    soft_delete_enabled = False
    data_scoped = False
    spec = SearchSpec(
        model=ScheduleRun,
        filters={"id": "id", "runNo": "run_no", "mode": "mode", "rule": "rule",
                 "operatorId": "operator_id"},
        sorts={"createdAt": "created_at", "affectedCount": "affected_count"},
        keyword_columns=("run_no", "note"),
        default_sort=("-id",),
        date_columns=("created_at",),
    )

    async def last_runs(self, limit: int = 5) -> Sequence[ScheduleRun]:
        stmt = (
            select(ScheduleRun)
            .where(ScheduleRun.tenant_id == self.tenant_id)
            .order_by(ScheduleRun.id.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())
