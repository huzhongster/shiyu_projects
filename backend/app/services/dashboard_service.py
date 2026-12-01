"""数据看板 / 大屏服务。

- :class:`DashboardService` —— 看板 CRUD、批量保存画布布局、发布与下线
- :class:`ScreenTokenService` —— 大屏匿名访问令牌（发布 → 生成 token → 免登录播放）

发布后 ``/screen/{token}`` 返回脱敏后的看板快照：工资、成本、客户联系方式等
字段一律剔除，符合 PRD 的「数据投屏安全」要求。
"""

from __future__ import annotations

import datetime as dt
import secrets
from typing import Any, Mapping

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.report import Dashboard, DashboardWidget
from app.repositories.report_repo import DashboardRepo, DashboardWidgetRepo, ScreenTokenRepo
from app.services.crud import CrudService

#: 大屏脱敏字段（命中即剔除）
SENSITIVE_KEYS = {
    "salary", "wage", "wageAmount", "pieceAmount", "timeAmount", "pointAmount",
    "payableAmount", "cost", "unitCost", "avgCost", "profit", "margin",
    "customerPhone", "customerName", "phone", "mobile", "email", "idCard",
}
TOKEN_BYTES = 32


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _sanitize(item) for key, item in value.items() if key not in SENSITIVE_KEYS}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    return value


class DashboardService(CrudService):
    repo_class = DashboardRepo
    entity = "数据看板"
    unique_fields = ("code",)
    writable_fields = (
        "code", "name", "kind", "canvasW", "canvasH", "grid", "theme", "themeTokens",
        "layout", "refreshInterval", "carouselInterval", "status", "isBuiltin", "remark",
    )

    # ---- 画布 ----------------------------------------------------------
    @transactional
    async def save_canvas(self, pk: int, payload: Mapping[str, Any]) -> dict:
        """一次性保存画布与全部组件（设计器「保存」动作）。"""
        board = await self.repo.require(pk, message="数据看板不存在")
        for key in ("canvasW", "canvasH", "grid", "theme", "themeTokens", "refreshInterval",
                    "carouselInterval", "name"):
            if key in payload and payload[key] is not None:
                setattr(board, key, payload[key])
        widgets = payload.get("widgets")
        if isinstance(widgets, list):
            repo = DashboardWidgetRepo(self.session)
            await repo.delete_by_dashboard(pk)
            for index, item in enumerate(widgets):
                repo.new(
                    dashboard_id=pk,
                    widget_type=str(item.get("widgetType") or item.get("type") or "KPI"),
                    title=item.get("title"),
                    data_source=item.get("dataSource") or item.get("config") or {},
                    style=item.get("style") or {},
                    interaction=item.get("interaction") or {},
                    x=int(item.get("x") or 0),
                    y=int(item.get("y") or 0),
                    w=int(item.get("w") or 4),
                    h=int(item.get("h") or 3),
                    z=int(item.get("z") or index),
                    locked=bool(item.get("locked") or False),
                    visible=item.get("visible", True),
                    sort_no=index,
                )
        board.version_no = int(board.version_no or 1) + 1
        await self.session.flush()
        return {
            "id": board.id,
            "versionNo": board.version_no,
            "widgetCount": len(widgets) if isinstance(widgets, list) else None,
            "savedAt": dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
        }

    async def widgets(self, pk: int) -> list[dict]:
        from app.schemas.serializer import serialize_list

        await self.repo.require(pk, message="数据看板不存在")
        rows = await DashboardWidgetRepo(self.session).by_dashboard(pk)
        return serialize_list(rows)

    async def detail_with_widgets(self, pk: int) -> dict:
        data = await self.detail(pk)
        data["widgets"] = await self.widgets(pk)
        return data

    # ---- 发布 ----------------------------------------------------------
    @transactional
    async def publish(self, pk: int) -> dict:
        """发布看板并签发一个免登录播放令牌（旧令牌保留，便于兼容）。"""
        board = await self.repo.require(pk, message="数据看板不存在")
        board.status = "PUBLISHED"
        board.published_at = dt.datetime.now()
        board.published_by = self.ctx.user_id
        board.version_no = int(board.version_no or 1) + 1
        token_service = ScreenTokenService(self.session)
        token = await token_service.issue(board)
        await self.session.flush()
        return {
            "id": board.id,
            "status": board.status,
            "versionNo": board.version_no,
            "token": token["token"],
            "url": f"/scr/{token['token']}",
            "publishedAt": board.published_at.isoformat(sep=" ", timespec="seconds"),
        }

    @transactional
    async def offline(self, pk: int) -> dict:
        board = await self.repo.require(pk, message="数据看板不存在")
        board.status = "OFFLINE"
        await ScreenTokenRepo(self.session).revoke_by_dashboard(pk)
        await self.session.flush()
        return {"id": pk, "status": board.status}

    @transactional
    async def issue_token(self, pk: int, *, name: str | None = None,
                          expires_at: dt.datetime | None = None) -> dict:
        board = await self.repo.require(pk, message="数据看板不存在")
        token = await ScreenTokenService(self.session).issue(
            board, name=name, expires_at=expires_at,
            tenant_id=board.tenant_id, user_id=self.ctx.user_id)
        await self.session.flush()
        return {**token, "url": f"/scr/{token['token']}"}

    async def duplicate(self, pk: int) -> dict:
        board = await self.repo.require(pk, message="数据看板不存在")
        widgets = await DashboardWidgetRepo(self.session).by_dashboard(pk)
        payload = {
            "code": f"{board.code}-COPY-{secrets.token_hex(2)}",
            "name": f"{board.name}（副本）",
            "kind": board.kind,
            "canvasW": board.canvas_w,
            "canvasH": board.canvas_h,
            "grid": board.grid,
            "theme": board.theme,
            "themeTokens": board.theme_tokens,
            "layout": board.layout,
            "refreshInterval": board.refresh_interval,
            "carouselInterval": board.carousel_interval,
            "status": "DRAFT",
        }
        created = await self.create(payload)
        await self.save_canvas(created["id"], {
            "widgets": [
                {
                    "widgetType": widget.widget_type, "title": widget.title,
                    "dataSource": widget.data_source, "style": widget.style,
                    "interaction": widget.interaction, "x": widget.x, "y": widget.y,
                    "w": widget.w, "h": widget.h, "z": widget.z,
                    "locked": widget.locked, "visible": widget.visible,
                }
                for widget in widgets
            ]
        })
        return created


class ScreenTokenService:
    """大屏播放令牌（匿名只读）。"""

    def __init__(self, session) -> None:
        self.session = session
        self.repo = ScreenTokenRepo(session)

    # ---- 签发 / 撤销 ----------------------------------------------------
    async def issue(self, board: Dashboard, *, name: str | None = None,
                    expires_at: dt.datetime | None = None, tenant_id: int | None = None,
                    user_id: int | None = None) -> dict:
        token = secrets.token_urlsafe(TOKEN_BYTES)
        obj = self.repo.new(
            token=token,
            token_prefix=token[:8],
            name=name or f"{board.name} 播放链接",
            scope="SCREEN",
            board=board.code,
            dashboard_id=board.id,
            revoked=0,
            expires_at=expires_at,
            tenant_id=tenant_id if tenant_id is not None else board.tenant_id,
            created_by=user_id,
        )
        await self.session.flush()
        return {"id": obj.id, "token": token, "dashboardId": board.id}

    @transactional
    async def revoke(self, token_id: int) -> dict:
        await self.repo.revoke_by_id(token_id)
        await self.session.flush()
        return {"success": True, "id": token_id}

    async def list(self, dashboard_id: int | None = None) -> list[dict]:
        rows = await self.repo.list_by_dashboard(dashboard_id) if dashboard_id \
            else await self.repo.find_all(limit=200)
        return [
            {
                "id": row.id,
                "name": row.name,
                "tokenPrefix": row.token_prefix,
                "dashboardId": row.dashboard_id,
                "board": row.board,
                "revoked": bool(row.revoked),
                "expiresAt": row.expires_at.isoformat(sep=" ", timespec="seconds")
                if row.expires_at else None,
                "lastUsedAt": row.last_used_at.isoformat(sep=" ", timespec="seconds")
                if row.last_used_at else None,
                "requestCount": row.request_count,
                "createdAt": row.created_at.isoformat(sep=" ", timespec="seconds")
                if row.created_at else None,
            }
            for row in rows
        ]

    # ---- 播放 ----------------------------------------------------------
    async def resolve(self, token: str) -> dict:
        """校验令牌并返回脱敏看板快照。"""
        row = await self.repo.find_valid(token)
        if row is None:
            # 语义上属于「大屏令牌无效」，与 ``public_token_checker`` 保持一致，
            # 前端据此判定链接过期而非用户未登录。
            raise AppError(ErrorCode.SCREEN_TOKEN_INVALID, "播放链接无效或已失效")
        # 匿名播放请求没有登录态，``get_ctx().tenant_id`` 为 None，
        # 走仓库默认查询会命中 ``tenant_id IS NULL`` 而查不到看板；
        # 此处令牌本身已是授权凭据，故跨租户直查。
        board_repo = DashboardRepo(self.session)
        board = None
        if row.dashboard_id:
            stmt = board_repo.query(with_tenant=False).where(Dashboard.id == row.dashboard_id)
            board = (await self.session.execute(stmt)).scalars().first()
        if board is None and row.board:
            stmt = board_repo.query(with_tenant=False).where(Dashboard.code == row.board)
            board = (await self.session.execute(stmt)).scalars().first()
        if board is None or board.status != "PUBLISHED":
            raise AppError(ErrorCode.NOT_FOUND, "看板不存在或已下线")
        widget_stmt = (
            DashboardWidgetRepo(self.session)
            .query(with_tenant=False)
            .where(DashboardWidget.dashboard_id == board.id)
            .order_by(DashboardWidget.z, DashboardWidget.sort_no, DashboardWidget.id)
        )
        widgets = list((await self.session.execute(widget_stmt)).scalars().all())
        await self.repo.touch(row)
        await self.session.flush()
        return _sanitize({
            "dashboardId": board.id,
            "code": board.code,
            "name": board.name,
            "canvasW": board.canvas_w,
            "canvasH": board.canvas_h,
            "grid": board.grid,
            "theme": board.theme,
            "themeTokens": board.theme_tokens,
            "refreshInterval": board.refresh_interval,
            "carouselInterval": board.carousel_interval,
            "versionNo": board.version_no,
            "widgets": [
                {
                    "id": widget.id,
                    "widgetType": widget.widget_type,
                    "title": widget.title,
                    "dataSource": widget.data_source,
                    "style": widget.style,
                    "interaction": widget.interaction,
                    "x": widget.x, "y": widget.y, "w": widget.w, "h": widget.h,
                    "z": widget.z, "visible": bool(widget.visible),
                }
                for widget in widgets
                if widget.visible
            ],
        })


__all__ = ["DashboardService", "SENSITIVE_KEYS", "ScreenTokenService"]
