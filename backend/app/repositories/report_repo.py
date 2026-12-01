"""报表看板域仓储：自定义报表、订阅、看板与组件、大屏令牌。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import select, update

from app.models.report import Dashboard, DashboardWidget, ReportDef, ReportSubscription
from app.models.system import ScreenToken
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


# ------------------------------------------------------------------ 自定义报表
class ReportDefRepo(BaseRepository):
    model = ReportDef
    entity = "自定义报表"
    # 报表定义是租户内共享的配置，不按人/部门裁剪
    data_scoped = False
    spec = SearchSpec(
        model=ReportDef,
        filters={
            "id": "id",
            "code": "code",
            "name": "name",
            "group": "group",
            "dataSource": "data_source",
            "status": "status",
            "isBuiltin": "is_builtin",
            "isShared": "is_shared",
            "createdBy": "created_by",
        },
        sorts={"code": "code", "name": "name", "viewCount": "view_count", "lastRunAt": "last_run_at"},
        keyword_columns=("code", "name"),
        default_sort=("-updated_at", "id"),
    )

    async def by_code(self, code: str) -> ReportDef | None:
        stmt = self.query().where(ReportDef.code == code).limit(1)
        return (await self.session.execute(stmt)).scalars().first()

    async def code_exists(self, code: str, exclude_id: int | None = None) -> bool:
        stmt = self.query().where(ReportDef.code == code)
        if exclude_id:
            stmt = stmt.where(ReportDef.id != exclude_id)
        return (await self.session.execute(stmt.with_only_columns(ReportDef.id).limit(1))).first() is not None

    async def touch_run(self, obj: ReportDef) -> None:
        obj.last_run_at = dt.datetime.now().replace(microsecond=0)
        obj.view_count = int(obj.view_count or 0) + 1


# ------------------------------------------------------------------ 订阅
class ReportSubscriptionRepo(BaseRepository):
    model = ReportSubscription
    entity = "报表订阅"
    data_scoped = False
    spec = SearchSpec(
        model=ReportSubscription,
        filters={
            "id": "id",
            "reportCode": "report_code",
            "reportDefId": "report_def_id",
            "enabled": "enabled",
            "createdBy": "created_by",
        },
        sorts={"name": "name", "lastRunAt": "last_run_at"},
        keyword_columns=("name", "report_code"),
        default_sort=("-id",),
    )

    async def by_report(self, report_code: str) -> list[ReportSubscription]:
        stmt = self.query().where(
            ReportSubscription.report_code == report_code,
            ReportSubscription.enabled == 1,
        ).order_by(ReportSubscription.id.asc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def by_user(self, user_id: int) -> list[ReportSubscription]:
        stmt = self.query().where(ReportSubscription.created_by == user_id).order_by(
            ReportSubscription.id.desc()
        )
        return list((await self.session.execute(stmt)).scalars().all())


# ------------------------------------------------------------------ 看板
class DashboardRepo(BaseRepository):
    model = Dashboard
    entity = "看板"
    data_scoped = False
    spec = SearchSpec(
        model=Dashboard,
        filters={
            "id": "id",
            "code": "code",
            "name": "name",
            "kind": "kind",
            "status": "status",
            "isBuiltin": "is_builtin",
        },
        sorts={"code": "code", "name": "name", "publishedAt": "published_at"},
        keyword_columns=("code", "name"),
        default_sort=("id",),
    )

    async def by_code(self, code: str) -> Dashboard | None:
        stmt = self.query().where(Dashboard.code == code).limit(1)
        return (await self.session.execute(stmt)).scalars().first()

    async def published(self) -> list[Dashboard]:
        stmt = self.query().where(Dashboard.status == "PUBLISHED").order_by(Dashboard.id.asc())
        return list((await self.session.execute(stmt)).scalars().all())


class DashboardWidgetRepo(BaseRepository):
    model = DashboardWidget
    entity = "看板组件"
    data_scoped = False
    spec = SearchSpec(
        model=DashboardWidget,
        filters={"id": "id", "dashboardId": "dashboard_id", "widgetType": "widget_type"},
        sorts={"sortNo": "sort_no"},
        default_sort=("z", "sort_no", "id"),
    )

    async def by_dashboard(self, dashboard_id: int) -> list[DashboardWidget]:
        stmt = self.query().where(DashboardWidget.dashboard_id == dashboard_id).order_by(
            DashboardWidget.z.asc(), DashboardWidget.sort_no.asc(), DashboardWidget.id.asc()
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def delete_by_dashboard(self, dashboard_id: int) -> None:
        stmt = (
            update(DashboardWidget)
            .where(
                DashboardWidget.tenant_id == self.tenant_id,
                DashboardWidget.dashboard_id == dashboard_id,
                DashboardWidget.is_deleted == 0,
            )
            .values(is_deleted=1, deleted_at=dt.datetime.now().replace(microsecond=0))
        )
        await self.session.execute(stmt)


# ------------------------------------------------------------------ 大屏令牌
class ScreenTokenRepo(BaseRepository):
    model = ScreenToken
    entity = "大屏令牌"
    soft_delete_enabled = False
    data_scoped = False
    spec = SearchSpec(
        model=ScreenToken,
        filters={
            "id": "id",
            "token": "token",
            "scope": "scope",
            "board": "board",
            "revoked": "revoked",
            "dashboardId": "dashboard_id",
        },
        default_sort=("-id",),
    )

    async def find_by_token(self, token: str) -> ScreenToken | None:
        stmt = select(ScreenToken).where(ScreenToken.token == token).limit(1)
        return (await self.session.execute(stmt)).scalars().first()

    async def find_valid(self, token: str) -> ScreenToken | None:
        """有效令牌：未吊销且未过期。"""
        row = await self.find_by_token(token)
        if row is None or int(row.revoked or 0) == 1:
            return None
        if row.expires_at is not None and row.expires_at < dt.datetime.now():
            return None
        return row

    async def list_by_dashboard(self, dashboard_id: int) -> list[ScreenToken]:
        stmt = self.query().where(ScreenToken.dashboard_id == dashboard_id).order_by(
            ScreenToken.id.desc()
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def touch(self, row: ScreenToken) -> None:
        row.last_used_at = dt.datetime.now().replace(microsecond=0)
        row.request_count = int(row.request_count or 0) + 1

    async def revoke(self, row: ScreenToken) -> None:
        row.revoked = 1
        row.last_used_at = dt.datetime.now().replace(microsecond=0)

    async def revoke_by_id(self, token_id: int) -> None:
        row = await self.get_by_id(token_id)
        if row is not None:
            await self.revoke(row)

    async def revoke_by_dashboard(self, dashboard_id: int) -> int:
        """看板下线时批量吊销其全部令牌。"""
        rows = await self.list_by_dashboard(dashboard_id)
        count = 0
        for row in rows:
            if not int(row.revoked or 0):
                await self.revoke(row)
                count += 1
        return count


__all__ = [
    "DashboardRepo",
    "DashboardWidgetRepo",
    "ReportDefRepo",
    "ReportSubscriptionRepo",
    "ScreenTokenRepo",
]
