"""安灯异常（MF-055~059）仓储：异常单 / 处理流水 / SLA 规则。"""

from __future__ import annotations

import datetime as dt
from typing import Sequence

from sqlalchemy import select

from app.models.andon import AndonAction, AndonCall, AndonSlaRule
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec

OPEN_STATUSES = ("OPEN", "ACK", "HANDLING", "RESOLVED")


class AndonCallRepo(BaseRepository):
    model = AndonCall
    entity = "安灯异常"
    spec = SearchSpec(
        model=AndonCall,
        filters={
            "id": "id",
            "andonNo": "andon_no",
            "type": "type",
            "level": "level",
            "status": "status",
            "woId": "wo_id",
            "woNo": "wo_no",
            "taskId": "task_id",
            "processId": "process_id",
            "deviceId": "device_id",
            "deptId": "dept_id",
            "teamId": "team_id",
            "reporterId": "reporter_id",
            "handlerId": "handler_id",
            "escalated": "escalated",
            "isLineStop": "is_line_stop",
        },
        sorts={
            "createdAt": "created_at",
            "reportedAt": "reported_at",
            "level": "level",
            "status": "status",
            "downtimeMinutes": "downtime_minutes",
        },
        keyword_columns=("andon_no", "title", "description", "wo_no", "device_name",
                         "process_name", "reporter_name"),
        default_sort=("-reported_at", "-id"),
        date_columns=("created_at", "reported_at", "response_due_at", "resolve_due_at",
                      "acked_at", "resolved_at", "closed_at"),
    )

    async def open_calls(self, limit: int = 200) -> Sequence[AndonCall]:
        stmt = (
            select(AndonCall)
            .where(
                AndonCall.tenant_id == self.tenant_id,
                AndonCall.status.in_(OPEN_STATUSES),
            )
            .order_by(AndonCall.reported_at.desc(), AndonCall.id.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def overdue(self, now: dt.datetime | None = None) -> list[AndonCall]:
        """超时未响应 / 超时未解决 的未闭环异常。"""
        moment = now or dt.datetime.now()
        stmt = select(AndonCall).where(
            AndonCall.tenant_id == self.tenant_id,
            AndonCall.status.in_(OPEN_STATUSES),
            AndonCall.escalated == 0,
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        result: list[AndonCall] = []
        for row in rows:
            due = row.acked_at is None and row.response_due_at or (
                row.resolved_at is None and row.resolve_due_at
            )
            if due and due <= moment:
                result.append(row)
        return result


class AndonActionRepo(BaseRepository):
    model = AndonAction
    entity = "安灯处理流水"
    soft_delete_enabled = False
    data_scoped = False
    spec = SearchSpec(
        model=AndonAction,
        filters={"id": "id", "andonId": "andon_id", "action": "action",
                 "userId": "user_id"},
        sorts={"createdAt": "created_at"},
        keyword_columns=("note", "user_name"),
        default_sort=("id",),
        date_columns=("created_at",),
    )

    async def of(self, andon_id: int) -> list[AndonAction]:
        stmt = (
            select(AndonAction)
            .where(
                AndonAction.tenant_id == self.tenant_id,
                AndonAction.andon_id == andon_id,
            )
            .order_by(AndonAction.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class AndonSlaRuleRepo(BaseRepository):
    model = AndonSlaRule
    entity = "安灯SLA规则"
    data_scoped = False
    spec = SearchSpec(
        model=AndonSlaRule,
        filters={"id": "id", "type": "type", "level": "level", "enabled": "enabled"},
        sorts={"type": "type", "level": "level"},
        keyword_columns=("type", "escalate_role"),
        default_sort=("type", "level"),
    )

    async def match(self, call_type: str, level: str) -> AndonSlaRule | None:
        stmt = select(AndonSlaRule).where(
            AndonSlaRule.tenant_id == self.tenant_id,
            AndonSlaRule.enabled == 1,
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        exact = [
            row for row in rows
            if row.type == call_type and row.level == level
        ]
        if exact:
            return exact[0]
        by_type = [row for row in rows if row.type == call_type and row.level in (None, "")]
        if by_type:
            return by_type[0]
        by_level = [row for row in rows if row.type == "*" and row.level == level]
        if by_level:
            return by_level[0]
        any_rule = [row for row in rows if row.type == "*"]
        return any_rule[0] if any_rule else None
