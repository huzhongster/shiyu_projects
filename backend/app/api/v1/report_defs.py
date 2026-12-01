"""自定义报表定义接口（RS-10 / PRD-10）。

配置驱动的「取数 → 维度 → 指标 → 图表」四步定义，支持预览、发布与共享。
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_any
from app.api.envelope import EnvelopeRoute
from app.services.report_def_service import ReportDefService

router = APIRouter(prefix="/report-defs", tags=["报表定义"],
                   route_class=EnvelopeRoute)

view = require_any("report:view")
editor = require_any("report:config", "report:view")


@router.get("", summary="报表定义列表")
async def list_defs(request: Request, session: AsyncSession = Depends(get_db),
                    ctx=Depends(view)):
    return await ReportDefService(session).list_page(dict(request.query_params))


@router.get("/meta", summary="设计器元数据（数据源与字段）")
async def meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await ReportDefService(session).meta()


@router.post("/preview", summary="配置预览（实时聚合，上限 100 行）")
async def preview(payload: dict = Body(default_factory=dict),
                  session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await ReportDefService(session).preview(payload)


@router.get("/{def_id}", summary="报表定义详情")
async def detail(def_id: int, session: AsyncSession = Depends(get_db),
                 ctx=Depends(view)):
    return await ReportDefService(session).detail(def_id)


@router.post("", summary="新建报表定义")
async def create(payload: dict = Body(...), session: AsyncSession = Depends(get_db),
                 ctx=Depends(editor)):
    return await ReportDefService(session).create(payload)


@router.put("/{def_id}", summary="修改报表定义")
async def update(def_id: int, payload: dict = Body(...),
                 session: AsyncSession = Depends(get_db), ctx=Depends(editor)):
    return await ReportDefService(session).update(def_id, payload)


@router.delete("/{def_id}", summary="删除报表定义")
async def delete(def_id: int, session: AsyncSession = Depends(get_db),
                 ctx=Depends(editor)):
    return await ReportDefService(session).delete(def_id)


@router.post("/{def_id}/publish", summary="发布 / 停用报表定义")
async def publish(def_id: int, payload: dict = Body(default_factory=dict),
                  session: AsyncSession = Depends(get_db), ctx=Depends(editor)):
    return await ReportDefService(session).publish(
        def_id, str(payload.get("status") or "PUBLISHED"))
