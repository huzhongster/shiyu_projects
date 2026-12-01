"""数据看板 / 大屏设计接口（RS-09 / RS-11）。

- 画布与组件：``PUT /dashboards/{id}/canvas`` 一次性保存布局
- 发布：``POST /dashboards/{id}/publish`` 返回免登录播放 token
- 令牌：``GET/POST/DELETE /dashboards/tokens``
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_any
from app.api.envelope import EnvelopeRoute
from app.services.dashboard_service import DashboardService, ScreenTokenService

router = APIRouter(prefix="/dashboards", tags=["数据看板"],
                   route_class=EnvelopeRoute)

view = require_any("report:view")
editor = require_any("report:board_config", "report:config", "report:view")


# --------------------------------------------------------------------- 令牌
@router.get("/tokens", summary="播放令牌列表")
async def list_tokens(dashboardId: int | None = None,
                      session: AsyncSession = Depends(get_db), ctx=Depends(editor)):
    return {"list": await ScreenTokenService(session).list(dashboardId)}


@router.delete("/tokens/{token_id}", summary="吊销播放令牌")
async def revoke_token(token_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(editor)):
    return await ScreenTokenService(session).revoke(token_id)


# --------------------------------------------------------------------- 看板
@router.get("", summary="看板列表")
async def list_boards(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await DashboardService(session).list_page(dict(request.query_params))


@router.get("/{board_id}", summary="看板详情（含组件）")
async def detail(board_id: int, session: AsyncSession = Depends(get_db),
                 ctx=Depends(view)):
    return await DashboardService(session).detail_with_widgets(board_id)


@router.post("", summary="新建看板")
async def create(payload: dict = Body(...), session: AsyncSession = Depends(get_db),
                 ctx=Depends(editor)):
    return await DashboardService(session).create(payload)


@router.put("/{board_id}", summary="修改看板属性")
async def update(board_id: int, payload: dict = Body(...),
                 session: AsyncSession = Depends(get_db), ctx=Depends(editor)):
    return await DashboardService(session).update(board_id, payload)


@router.delete("/{board_id}", summary="删除看板")
async def delete(board_id: int, session: AsyncSession = Depends(get_db),
                 ctx=Depends(editor)):
    return await DashboardService(session).delete(board_id)


@router.put("/{board_id}/canvas", summary="保存画布与组件")
async def save_canvas(board_id: int, payload: dict = Body(default_factory=dict),
                      session: AsyncSession = Depends(get_db), ctx=Depends(editor)):
    return await DashboardService(session).save_canvas(board_id, payload)


@router.get("/{board_id}/widgets", summary="看板组件列表")
async def widgets(board_id: int, session: AsyncSession = Depends(get_db),
                  ctx=Depends(view)):
    return {"list": await DashboardService(session).widgets(board_id)}


@router.post("/{board_id}/publish", summary="发布看板并签发播放令牌")
async def publish(board_id: int, session: AsyncSession = Depends(get_db),
                  ctx=Depends(editor)):
    return await DashboardService(session).publish(board_id)


@router.post("/{board_id}/offline", summary="下线看板（吊销令牌）")
async def offline(board_id: int, session: AsyncSession = Depends(get_db),
                  ctx=Depends(editor)):
    return await DashboardService(session).offline(board_id)


@router.post("/{board_id}/duplicate", summary="复制看板")
async def duplicate(board_id: int, session: AsyncSession = Depends(get_db),
                    ctx=Depends(editor)):
    return await DashboardService(session).duplicate(board_id)


@router.post("/{board_id}/tokens", summary="为看板签发新令牌")
async def issue_token(board_id: int, payload: dict = Body(default_factory=dict),
                      session: AsyncSession = Depends(get_db), ctx=Depends(editor)):
    expires = payload.get("expiresAt")
    expires_at = dt.datetime.fromisoformat(str(expires)) if expires else None
    return await DashboardService(session).issue_token(
        board_id, name=payload.get("name"), expires_at=expires_at)
