"""工序任务接口：派工、领取、开工、报工完成。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.task_service import TaskService

router = APIRouter(prefix="/tasks", tags=["工序任务"], route_class=EnvelopeRoute)

view = require_any("task:view", "work_order:view")
dispatch = require_all("task:dispatch")
worker = require_any("task:claim", "task:dispatch")


@router.get("", summary="任务列表")
async def list_tasks(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await TaskService(session).list_page(dict(request.query_params))


@router.get("/mine", summary="我的任务")
async def mine(request: Request, session: AsyncSession = Depends(get_db),
               ctx=Depends(require_any("task:view", "work_report:create"))):
    return await TaskService(session).mine(dict(request.query_params))


@router.get("/available", summary="可领取任务")
async def available(request: Request, session: AsyncSession = Depends(get_db),
                    ctx=Depends(require_any("task:view", "task:claim"))):
    return await TaskService(session).available(dict(request.query_params))


@router.post("/batch-dispatch", summary="批量派工")
async def batch_dispatch(payload: dict, session: AsyncSession = Depends(get_db),
                         ctx=Depends(dispatch)):
    result = await TaskService(session).batch_dispatch(payload)
    await session.commit()
    return result


@router.get("/{task_id}", summary="任务详情")
async def detail(task_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await TaskService(session).detail(task_id)


@router.get("/{task_id}/dispatch-records", summary="派工记录")
async def dispatch_records(task_id: int, session: AsyncSession = Depends(get_db),
                           ctx=Depends(view)):
    return await TaskService(session).dispatch_records(task_id)


@router.post("/{task_id}/dispatch", summary="派工")
async def do_dispatch(task_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                      ctx=Depends(dispatch)):
    result = await TaskService(session).dispatch(task_id, payload)
    await session.commit()
    return result


@router.post("/{task_id}/reassign", summary="改派")
async def reassign(task_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                   ctx=Depends(require_all("task:reassign"))):
    result = await TaskService(session).reassign(task_id, payload)
    await session.commit()
    return result


@router.post("/{task_id}/claim", summary="领取任务")
async def claim(task_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(worker)):
    result = await TaskService(session).claim(task_id)
    await session.commit()
    return result


@router.post("/{task_id}/release", summary="释放任务")
async def release(task_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(worker)):
    result = await TaskService(session).release(task_id)
    await session.commit()
    return result


@router.post("/{task_id}/start", summary="任务开工")
async def start(task_id: int, payload: dict | None = None,
                session: AsyncSession = Depends(get_db), ctx=Depends(worker)):
    result = await TaskService(session).start(task_id, payload or {})
    await session.commit()
    return result


@router.post("/{task_id}/finish", summary="任务完成")
async def finish(task_id: int, payload: dict | None = None,
                 session: AsyncSession = Depends(get_db), ctx=Depends(worker)):
    result = await TaskService(session).finish(task_id, payload or {})
    await session.commit()
    return result


@router.post("/{task_id}/skip", summary="跳过工序")
async def skip(task_id: int, payload: dict | None = None,
               session: AsyncSession = Depends(get_db),
               ctx=Depends(require_all("task:skip"))):
    result = await TaskService(session).skip(task_id, payload or {})
    await session.commit()
    return result


@router.post("/{task_id}/reopen", summary="重开任务")
async def reopen(task_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(dispatch)):
    result = await TaskService(session).reopen(task_id)
    await session.commit()
    return result


@router.post("/{task_id}/reset", summary="重置任务")
async def reset(task_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(dispatch)):
    result = await TaskService(session).reset(task_id)
    await session.commit()
    return result
