"""工资与绩效接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.wage_service import WageService

router = APIRouter(prefix="/wage", tags=["工资绩效"], route_class=EnvelopeRoute)

view = require_any("wage:view")
edit = require_all("wage:adjust")


@router.get("/daily", summary="日报工资明细")
async def daily(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WageService(session).daily(dict(request.query_params))


@router.get("/mine", summary="我的工资")
async def mine(request: Request, session: AsyncSession = Depends(get_db),
               ctx=Depends(require_any("wage:mine", "wage:view"))):
    return await WageService(session).mine(dict(request.query_params))


@router.get("/summary", summary="工资汇总")
async def summary(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WageService(session).summary(dict(request.query_params))


@router.get("/periods", summary="工资期间列表")
async def periods(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WageService(session).periods()


@router.post("/recalc", summary="重新核算工资")
async def recalc(payload: dict | None = None, session: AsyncSession = Depends(get_db),
                 ctx=Depends(require_all("wage:recalc"))):
    result = await WageService(session).recalc(payload or {})
    await session.commit()
    return result


@router.post("/periods/lock", summary="锁定工资期间")
async def lock_period(payload: dict, session: AsyncSession = Depends(get_db),
                      ctx=Depends(require_all("wage:lock"))):
    result = await WageService(session).lock_period(payload)
    await session.commit()
    return result


@router.post("/periods/unlock", summary="解锁工资期间")
async def unlock_period(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_all("wage:lock"))):
    result = await WageService(session).unlock_period(payload)
    await session.commit()
    return result


@router.get("/recalc-logs", summary="核算日志")
async def recalc_logs(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await WageService(session).recalc_logs(dict(request.query_params))


@router.get("/employees/{employee_id}", summary="员工工资明细")
async def employee_detail(employee_id: int, request: Request,
                          session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WageService(session).employee_detail(employee_id, dict(request.query_params))


# ------------------------------------------------------------------ 调整单
@router.get("/adjustments", summary="工资调整单列表")
async def adjustments(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await WageService(session).adjustments_page(dict(request.query_params))


@router.post("/adjustments", summary="新建调整单")
async def create_adjustment(payload: dict, session: AsyncSession = Depends(get_db),
                            ctx=Depends(edit)):
    result = await WageService(session).create_adjustment(payload)
    await session.commit()
    return result


@router.post("/adjustments/batch-approve", summary="批量审批调整单")
async def batch_approve(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_all("wage:approve"))):
    result = await WageService(session).batch_adjust_approve(payload)
    await session.commit()
    return result


@router.post("/adjustments/{adjustment_id}/submit", summary="提交调整单")
async def submit_adjustment(adjustment_id: int, session: AsyncSession = Depends(get_db),
                            ctx=Depends(edit)):
    result = await WageService(session).submit_adjustment(adjustment_id)
    await session.commit()
    return result


@router.post("/adjustments/{adjustment_id}/approve", summary="审批调整单")
async def approve_adjustment(adjustment_id: int, payload: dict | None = None,
                             session: AsyncSession = Depends(get_db),
                             ctx=Depends(require_all("wage:approve"))):
    result = await WageService(session).approve_adjustment(adjustment_id, payload or {})
    await session.commit()
    return result


@router.post("/adjustments/{adjustment_id}/reject", summary="驳回调整单")
async def reject_adjustment(adjustment_id: int, payload: dict | None = None,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(require_all("wage:approve"))):
    result = await WageService(session).reject_adjustment(adjustment_id, payload or {})
    await session.commit()
    return result


@router.delete("/adjustments/{adjustment_id}", summary="删除调整单")
async def delete_adjustment(adjustment_id: int, session: AsyncSession = Depends(get_db),
                            ctx=Depends(edit)):
    result = await WageService(session).delete_adjustment(adjustment_id)
    await session.commit()
    return result
