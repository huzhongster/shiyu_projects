"""MRP 物料需求运算接口（PU-006~016）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.mrp_service import MrpService

router = APIRouter(prefix="/mrp", tags=["MRP 运算"], route_class=EnvelopeRoute)

view = require_any("mrp:view")
run = require_all("mrp:run")
convert = require_all("mrp:convert")


def _svc(session: AsyncSession) -> MrpService:
    return MrpService(session)


@router.get("/meta", summary="MRP 字典")
async def meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return _svc(session).meta()


# --------------------------------------------------------------------------- 运算
@router.post("/simulate", summary="MRP 试算（不落库）")
async def simulate(payload: dict | None = None, session: AsyncSession = Depends(get_db),
                   ctx=Depends(view)):
    return await _svc(session).simulate(payload or {})


@router.post("/run", summary="执行 MRP 运算")
async def run_mrp(payload: dict | None = None, session: AsyncSession = Depends(get_db),
                  ctx=Depends(run)):
    result = await _svc(session).run(payload or {})
    await session.commit()
    return result


@router.get("/runs", summary="运算日志列表")
async def list_runs(request: Request, session: AsyncSession = Depends(get_db),
                    ctx=Depends(view)):
    return await _svc(session).run_page(dict(request.query_params))


@router.get("/runs/{run_id}", summary="运算日志详情")
async def run_detail(run_id: int, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await _svc(session).run_detail(run_id)


# --------------------------------------------------------------------------- 采购建议
@router.get("/suggestions", summary="采购建议列表")
async def list_suggestions(request: Request, session: AsyncSession = Depends(get_db),
                           ctx=Depends(view)):
    return await _svc(session).suggestion_page(dict(request.query_params))


@router.post("/suggestions/convert", summary="采购建议转采购订单")
async def convert_suggestions(payload: dict, session: AsyncSession = Depends(get_db),
                              ctx=Depends(convert)):
    result = await _svc(session).convert(payload)
    await session.commit()
    return result


@router.post("/suggestions/ignore", summary="忽略采购建议")
async def ignore_suggestions(payload: dict, session: AsyncSession = Depends(get_db),
                             ctx=Depends(convert)):
    result = await _svc(session).ignore_suggestions(payload)
    await session.commit()
    return result


# --------------------------------------------------------------------------- 物料计划参数
@router.get("/plans", summary="物料计划参数列表")
async def list_plans(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await _svc(session).plan_page(dict(request.query_params))


@router.post("/plans", summary="新增/修改物料计划参数")
async def save_plan(payload: dict, session: AsyncSession = Depends(get_db),
                    ctx=Depends(run)):
    result = await _svc(session).save_plan(payload)
    await session.commit()
    return result


@router.delete("/plans/{plan_id}", summary="删除物料计划参数")
async def delete_plan(plan_id: int, session: AsyncSession = Depends(get_db),
                      ctx=Depends(run)):
    result = await _svc(session).delete_plan(plan_id)
    await session.commit()
    return result
