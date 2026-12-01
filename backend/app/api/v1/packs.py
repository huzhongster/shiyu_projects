"""配置包接口（F-PLT-006）。

- ``GET  /packs``                     配置包目录
- ``GET  /packs/{id}``                包详情 + 版本列表
- ``POST /packs/export``              当前租户配置导出为包（定制分 > 60 拒绝）
- ``GET  /packs/{id}/versions/{v}/payload``  包内容（manifest + assets）
- ``POST /packs/preflight``           安装前预检（三方值对比）
- ``POST /packs/{id}/install``        安装到当前租户
- ``GET  /packs/installed``           已安装列表
- ``GET  /packs/jobs``                安装任务
- ``GET  /packs/overrides``           三方值明细（packDefault / tenantOverride / effective）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext
from app.services import feature_gate
from app.services.pack_service import PackService

router = APIRouter(prefix="/packs", tags=["配置包"], route_class=EnvelopeRoute)

view = require_any("config:view", "system:view")
edit = require_all("config:update")


@router.get("", tags=["配置包"], summary="配置包目录")
async def pack_list(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await PackService(session).list_packs()


@router.get("/installed", tags=["配置包"], summary="已安装配置包")
async def pack_installed(
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await PackService(session).installed()


@router.get("/jobs", tags=["配置包"], summary="配置包安装任务")
async def pack_jobs(
    limit: int = 20,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await PackService(session).jobs(limit=limit)


@router.get("/overrides", tags=["配置包"], summary="三方值明细")
async def pack_overrides(
    module: str | None = None,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await PackService(session).overrides(module)


@router.post("/export", tags=["配置包"], summary="导出配置包")
async def pack_export(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(edit),
):
    await feature_gate.require(session, "CONFIG_PACK")
    result = await PackService(session).export_pack(payload)
    await session.commit()
    return result


@router.post("/preflight", tags=["配置包"], summary="安装预检")
async def pack_preflight(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await PackService(session).preflight(payload)


@router.post("/{pack_id}/install", tags=["配置包"], summary="安装配置包")
async def pack_install(
    pack_id: int,
    payload: dict,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(edit),
):
    await feature_gate.require(session, "CONFIG_PACK")
    result = await PackService(session).install(pack_id, payload)
    await session.commit()
    return result


@router.get("/{pack_id}", tags=["配置包"], summary="配置包详情")
async def pack_detail(
    pack_id: int,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await PackService(session).detail(pack_id)


@router.get("/{pack_id}/versions/{version}/payload", tags=["配置包"],
            summary="配置包内容")
async def pack_payload(
    pack_id: int,
    version: str,
    session: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(view),
):
    return await PackService(session).payload(pack_id, version)


__all__ = ["router"]
