"""排产甘特接口（MF-011~016）：产能日历、甘特视图、拖拽调整、规则排序与插单。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.schedule_service import ScheduleService

router = APIRouter(prefix="/schedule", tags=["排产甘特"], route_class=EnvelopeRoute)

view = require_any("schedule:view")
edit = require_all("schedule:update")
plan = require_all("schedule:plan")
calendar = require_all("schedule:calendar")
ai = require_all("schedule:ai")
insert = require_all("schedule:insert")


def _svc(session: AsyncSession) -> ScheduleService:
    return ScheduleService(session)


# ------------------------------------------------------------------ 元数据
@router.get("/meta", summary="排产字典")
async def schedule_meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).meta()


# ------------------------------------------------------------------ 甘特与负荷
@router.get("/gantt", summary="排产甘特数据")
async def schedule_gantt(request: Request, session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await _svc(session).gantt(dict(request.query_params))


@router.get("/load", summary="产能负荷")
async def schedule_load(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).load_summary(dict(request.query_params))


@router.get("/runs", summary="排产运行记录")
async def schedule_runs(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).run_page(dict(request.query_params))


# ------------------------------------------------------------------ 调整与排序
@router.post("/tasks/{task_id}/drag", summary="拖拽调整任务计划时间")
async def schedule_drag(task_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(edit)):
    result = await _svc(session).drag_update(task_id, payload)
    await session.commit()
    return result


@router.post("/auto-order", summary="规则排序（预览）")
async def schedule_auto_order(payload: dict, session: AsyncSession = Depends(get_db),
                              ctx=Depends(plan)):
    return await _svc(session).auto_order(payload)


@router.post("/apply", summary="应用排产结果")
async def schedule_apply(payload: dict, session: AsyncSession = Depends(get_db),
                         ctx=Depends(plan)):
    result = await _svc(session).apply_plan(payload)
    await session.commit()
    return result


@router.post("/insert", summary="紧急插单")
async def schedule_insert(payload: dict, session: AsyncSession = Depends(get_db),
                          ctx=Depends(insert)):
    result = await _svc(session).insert_urgent(payload)
    await session.commit()
    return result


@router.get("/ai-suggest", summary="AI 排产建议")
async def schedule_ai_suggest(request: Request, session: AsyncSession = Depends(get_db),
                              ctx=Depends(ai)):
    return await _svc(session).ai_suggest(dict(request.query_params))


# ------------------------------------------------------------------ 产能日历
@router.get("/calendars", summary="产能日历列表")
async def schedule_calendar_list(request: Request, session: AsyncSession = Depends(get_db),
                                 ctx=Depends(view)):
    return await _svc(session).calendar_page(dict(request.query_params))


@router.post("/calendars", summary="新建产能日历")
async def schedule_calendar_create(payload: dict, session: AsyncSession = Depends(get_db),
                                   ctx=Depends(calendar)):
    result = await _svc(session).calendar_create(payload)
    await session.commit()
    return result


@router.get("/calendars/{calendar_id}", summary="产能日历详情")
async def schedule_calendar_detail(calendar_id: int, session: AsyncSession = Depends(get_db),
                                   ctx=Depends(view)):
    return await _svc(session).calendar_detail(calendar_id)


@router.put("/calendars/{calendar_id}", summary="修改产能日历")
async def schedule_calendar_update(calendar_id: int, payload: dict,
                                   session: AsyncSession = Depends(get_db),
                                   ctx=Depends(calendar)):
    result = await _svc(session).calendar_update(calendar_id, payload)
    await session.commit()
    return result


@router.delete("/calendars/{calendar_id}", summary="删除产能日历")
async def schedule_calendar_delete(calendar_id: int, session: AsyncSession = Depends(get_db),
                                   ctx=Depends(calendar)):
    result = await _svc(session).calendar_delete(calendar_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 产能例外
@router.get("/exceptions", summary="产能例外列表")
async def schedule_exception_list(request: Request, session: AsyncSession = Depends(get_db),
                                  ctx=Depends(view)):
    return await _svc(session).exception_page(dict(request.query_params))


@router.post("/exceptions", summary="新建产能例外")
async def schedule_exception_create(payload: dict, session: AsyncSession = Depends(get_db),
                                    ctx=Depends(calendar)):
    result = await _svc(session).exception_create(payload)
    await session.commit()
    return result


@router.put("/exceptions/{exception_id}", summary="修改产能例外")
async def schedule_exception_update(exception_id: int, payload: dict,
                                    session: AsyncSession = Depends(get_db),
                                    ctx=Depends(calendar)):
    result = await _svc(session).exception_update(exception_id, payload)
    await session.commit()
    return result


@router.delete("/exceptions/{exception_id}", summary="删除产能例外")
async def schedule_exception_delete(exception_id: int, session: AsyncSession = Depends(get_db),
                                    ctx=Depends(calendar)):
    result = await _svc(session).exception_delete(exception_id)
    await session.commit()
    return result
