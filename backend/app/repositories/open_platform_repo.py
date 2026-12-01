"""开放平台（IF-09~IF-22）仓储：应用 / 随机串 / 幂等 / Webhook 订阅与投递 / 调用汇总。"""

from __future__ import annotations

import datetime as dt
from typing import Sequence

from sqlalchemy import func, select

from app.models.open_platform import (
    OpenApiCallStat,
    OpenApp,
    OpenIdempotency,
    OpenNonce,
    WebhookDelivery,
    WebhookEndpoint,
)
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec

#: 投递成功的终态
DELIVERY_DONE = ("SUCCESS",)


class OpenAppRepo(BaseRepository):
    model = OpenApp
    entity = "开放应用"
    spec = SearchSpec(
        model=OpenApp,
        filters={
            "id": "id",
            "appKey": "app_key",
            "appName": "app_name",
            "status": "status",
            "contact": "contact",
        },
        sorts={"createdAt": "created_at", "appName": "app_name", "callCount": "call_count",
               "lastUsedAt": "last_used_at"},
        keyword_columns=("app_key", "app_name", "contact", "note"),
        default_sort=("-created_at", "-id"),
        date_columns=("created_at", "last_used_at"),
    )

    async def by_key(self, app_key: str) -> OpenApp | None:
        # 鉴权阶段租户未知：appKey 全局唯一，跨租户查找
        stmt = self.query(with_tenant=False).where(
            OpenApp.app_key == str(app_key or "")
        )
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    async def get_any(self, app_id: int) -> OpenApp | None:
        """按主键跨租户取应用（令牌里的 app claim 查找）。"""
        stmt = self.query(with_tenant=False).where(OpenApp.id == int(app_id))
        return (await self.session.execute(stmt.limit(1))).scalars().first()


class OpenNonceRepo(BaseRepository):
    model = OpenNonce
    entity = "请求随机串"
    soft_delete_enabled = False

    async def seen(self, app_id: int, nonce: str) -> bool:
        # 鉴权阶段租户未知，且 app_id+nonce 本身已全局定位
        stmt = (
            self.query(with_tenant=False)
            .with_only_columns(OpenNonce.id)
            .where(OpenNonce.app_id == app_id, OpenNonce.nonce == nonce)
            .limit(1)
        )
        return (await self.session.execute(stmt)).first() is not None

    async def purge_expired(self, before: dt.datetime | None = None) -> int:
        """清理过期随机串，避免防重放表无限增长。"""
        moment = before or dt.datetime.now()
        stmt = (
            OpenNonce.__table__.delete()
            .where(OpenNonce.expires_at.is_not(None), OpenNonce.expires_at < moment)
        )
        result = await self.session.execute(stmt)
        return int(result.rowcount or 0)


class OpenIdempotencyRepo(BaseRepository):
    model = OpenIdempotency
    entity = "外部幂等键"
    soft_delete_enabled = False

    async def find(self, external_id: str, *, app_id: int | None = None) -> OpenIdempotency | None:
        stmt = self.query().where(OpenIdempotency.external_id == str(external_id or ""))
        if app_id is not None:
            stmt = stmt.where(OpenIdempotency.app_id == int(app_id))
        return (await self.session.execute(stmt.limit(1))).scalars().first()


class WebhookEndpointRepo(BaseRepository):
    model = WebhookEndpoint
    entity = "Webhook 订阅"
    spec = SearchSpec(
        model=WebhookEndpoint,
        filters={
            "id": "id",
            "code": "code",
            "name": "name",
            "enabled": "enabled",
            "status": "status",
        },
        sorts={"createdAt": "created_at", "name": "name", "lastSuccessAt": "last_success_at",
               "failStreak": "fail_streak"},
        keyword_columns=("code", "name", "url", "note"),
        default_sort=("-created_at", "-id"),
        date_columns=("created_at", "last_success_at", "last_failure_at"),
    )

    async def enabled_rows(self, limit: int = 200) -> list[WebhookEndpoint]:
        stmt = (
            self.query()
            .where(WebhookEndpoint.enabled == 1, WebhookEndpoint.status == "ACTIVE")
            .order_by(WebhookEndpoint.id.asc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def by_code(self, code: str) -> WebhookEndpoint | None:
        stmt = self.query().where(WebhookEndpoint.code == str(code or ""))
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    async def subscribed(self, event_type: str, limit: int = 200) -> list[WebhookEndpoint]:
        """订阅了指定事件（``events`` 为空表示全部）的启用端点。"""
        event = str(event_type or "")
        rows = await self.enabled_rows(limit=limit)
        picked: list[WebhookEndpoint] = []
        for row in rows:
            events = row.events or []
            if not events or event in [str(item) for item in events]:
                picked.append(row)
        return picked


class WebhookDeliveryRepo(BaseRepository):
    model = WebhookDelivery
    entity = "Webhook 投递"
    #: 投递记录是流水，没有 ``is_deleted``，不支持软删
    soft_delete_enabled = False
    spec = SearchSpec(
        model=WebhookDelivery,
        filters={
            "id": "id",
            "eventId": "event_id",
            "eventType": "event_type",
            "endpointId": "endpoint_id",
            "status": "status",
            "entity": "entity",
            "entityId": "entity_id",
        },
        sorts={"createdAt": "created_at", "attempts": "attempts", "status": "status",
               "deliveredAt": "delivered_at"},
        keyword_columns=("event_id", "event_type", "endpoint_url", "last_error"),
        default_sort=("-created_at", "-id"),
        date_columns=("created_at", "next_retry_at", "delivered_at"),
    )

    async def pending(self, limit: int = 50, *, now: dt.datetime | None = None,
                      ids: Sequence[int] | None = None) -> list[WebhookDelivery]:
        """待投递：``PENDING``/``FAILED`` 且到了重试时间（``next_retry_at`` 为空视为立即）。"""
        moment = now or dt.datetime.now()
        stmt = (
            self.query()
            .where(
                WebhookDelivery.status.in_(("PENDING", "FAILED")),
                (WebhookDelivery.next_retry_at.is_(None)) | (WebhookDelivery.next_retry_at <= moment),
            )
            .order_by(WebhookDelivery.id.asc())
            .limit(limit)
        )
        if ids:
            stmt = self.query().where(WebhookDelivery.id.in_([int(item) for item in ids]))
        return list((await self.session.execute(stmt)).scalars().all())

    async def dead(self, limit: int = 200) -> list[WebhookDelivery]:
        stmt = (
            self.query()
            .where(WebhookDelivery.status == "DEAD")
            .order_by(WebhookDelivery.id.asc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def status_counts(self, since: dt.datetime | None = None) -> dict[str, int]:
        stmt = self.query().with_only_columns(
            WebhookDelivery.status, func.count(WebhookDelivery.id)
        ).group_by(WebhookDelivery.status)
        if since is not None:
            stmt = stmt.where(WebhookDelivery.created_at >= since)
        rows = (await self.session.execute(stmt)).all()
        return {str(status): int(count) for status, count in rows}


class OpenApiCallStatRepo(BaseRepository):
    model = OpenApiCallStat
    entity = "开放接口调用统计"
    soft_delete_enabled = False

    async def daily(self, *, days: int = 14, app_id: int | None = None) -> Sequence[OpenApiCallStat]:
        stmt = self.query().order_by(OpenApiCallStat.stat_date.desc())
        if app_id is not None:
            stmt = stmt.where(OpenApiCallStat.app_id == int(app_id))
        return list((await self.session.execute(stmt.limit(max(days, 1) * 20))).scalars().all())


__all__ = [
    "DELIVERY_DONE",
    "OpenAppRepo",
    "OpenNonceRepo",
    "OpenIdempotencyRepo",
    "WebhookEndpointRepo",
    "WebhookDeliveryRepo",
    "OpenApiCallStatRepo",
]
