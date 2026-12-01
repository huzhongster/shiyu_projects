"""术语别名接口（F-PLT-004）。

- ``GET  /terms/dict``       前端启动/登录后拉取的术语字典
- ``GET  /terms``            已改名的别名列表
- ``POST /terms``            单条保存（改回默认即删除）
- ``POST /terms/batch``      批量保存
- ``POST /terms/reset``      恢复默认
- ``DELETE /terms/{id}``     删除单条
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_ctx, get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext
from app.services.term_service import TermService

router = APIRouter(prefix="/terms", tags=["术语别名"], route_class=EnvelopeRoute)

view = require_any("config:view", "system:view")
edit = require_all("config:update")


@router.get("/dict", tags=["术语别名"], summary="术语字典")
async def term_dict(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(current_ctx),
):
    return await TermService(session).dict_view()


@router.get("", tags=["术语别名"], summary="术语别名列表")
async def term_list(
    entity: str | None = None,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await TermService(session).list_aliases(entity)


@router.post("", tags=["术语别名"], summary="保存术语别名")
async def term_save(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(edit),
):
    result = await TermService(session).save(payload)
    await session.commit()
    return result


@router.post("/batch", tags=["术语别名"], summary="批量保存术语别名")
async def term_save_batch(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(edit),
):
    result = await TermService(session).save_batch(payload)
    await session.commit()
    return result


@router.post("/reset", tags=["术语别名"], summary="恢复默认术语")
async def term_reset(
    payload: dict | None = None,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(edit),
):
    entity = (payload or {}).get("entity")
    result = await TermService(session).reset(entity)
    await session.commit()
    return result


@router.delete("/{pk}", tags=["术语别名"], summary="删除术语别名")
async def term_delete(
    pk: int,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(edit),
):
    result = await TermService(session).remove(pk)
    await session.commit()
    return result


__all__ = ["router"]
