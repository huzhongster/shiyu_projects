"""通用 CRUD 路由工厂。

基础资料（单位、产品、客户、仓库……）的列表/详情/新增/修改/删除形态一致，
用工厂统一生成，避免 16 份重复控制器。
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_ctx, get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext


def build_crud_router(
    *,
    service_cls: type,
    prefix: str,
    tags: Sequence[str],
    perm: str | None = None,
    list_perm: str | None = None,
    write_perm: str | None = None,
    options_enabled: bool = True,
    summary_name: str = "记录",
    extra: Callable[[APIRouter], None] | None = None,
) -> APIRouter:
    """生成标准 CRUD 路由。

    :param perm 统一权限前缀，如 ``master``（自动拼 ``:view`` / ``:create``）
    """
    read_code = list_perm or (f"{perm}:view" if perm else None)
    create_code = write_perm or (f"{perm}:create" if perm else None)
    update_code = write_perm or (f"{perm}:update" if perm else None)
    delete_code = write_perm or (f"{perm}:delete" if perm else None)

    read_dep = require_any(read_code) if read_code else current_ctx
    create_dep = require_all(create_code) if create_code else current_ctx
    update_dep = require_all(update_code) if update_code else current_ctx
    delete_dep = require_all(delete_code) if delete_code else current_ctx

    router = APIRouter(prefix=prefix, tags=list(tags), route_class=EnvelopeRoute)

    @router.get("", summary=f"{summary_name}列表")
    async def list_items(
        request: Request,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(read_dep),
    ):
        params = {key: value for key, value in request.query_params.items() if value != ""}
        return await service_cls(session).list_page(params)

    @router.get("/options", summary=f"{summary_name}下拉选项")
    async def options(
        keyword: str | None = None,
        limit: int = 50,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(read_dep),
    ):
        if not options_enabled:
            return []
        return await service_cls(session).options(keyword=keyword, limit=limit)

    # 扩展路由（如 /tree、/by-code/{code}）必须先于 /{pk} 注册，否则会被动态段吞掉。
    if extra is not None:
        extra(router)

    @router.get("/{pk}", summary=f"{summary_name}详情")
    async def detail(
        pk: int,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(read_dep),
    ):
        return await service_cls(session).detail(pk)

    @router.post("", summary=f"新增{summary_name}")
    async def create(
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(create_dep),
    ):
        result = await service_cls(session).create(payload)
        await session.commit()
        return result

    @router.put("/{pk}", summary=f"修改{summary_name}")
    async def update(
        pk: int,
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(update_dep),
    ):
        result = await service_cls(session).update(pk, payload)
        await session.commit()
        return result

    @router.delete("/{pk}", summary=f"删除{summary_name}")
    async def delete(
        pk: int,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(delete_dep),
    ):
        result = await service_cls(session).delete(pk)
        await session.commit()
        return result

    @router.post("/batch-delete", summary=f"批量删除{summary_name}")
    async def batch_delete(
        payload: dict,
        session: AsyncSession = Depends(get_db),
        ctx: RequestContext = Depends(delete_dep),
    ):
        ids = payload.get("ids") or []
        result = await service_cls(session).batch_delete([int(item) for item in ids])
        await session.commit()
        return result

    return router


__all__ = ["build_crud_router"]
