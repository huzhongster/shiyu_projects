"""报工接口：报工、审批、冲销、扫码与产量预览。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.work_report_service import WorkReportService

router = APIRouter(prefix="/work-reports", tags=["报工"], route_class=EnvelopeRoute)

view = require_any("work_report:view")
write = require_all("work_report:create")


@router.get("", summary="报工列表")
async def list_reports(request: Request, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await WorkReportService(session).list_page(dict(request.query_params))


@router.get("/reportable-tasks", summary="可报工任务")
async def reportable_tasks(request: Request, session: AsyncSession = Depends(get_db),
                          ctx=Depends(require_any("work_report:view", "work_report:create"))):
    return await WorkReportService(session).reportable_tasks(dict(request.query_params))


@router.get("/recent", summary="最近报工")
async def recent(limit: int = 10, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WorkReportService(session).recent(limit)


@router.get("/scan/{code}", summary="扫码解析")
async def scan(code: str, session: AsyncSession = Depends(get_db),
               ctx=Depends(require_any("work_report:view", "work_report:create"))):
    return await WorkReportService(session).scan(code)


@router.post("/preview", summary="报工金额预览")
async def preview(payload: dict, session: AsyncSession = Depends(get_db),
                  ctx=Depends(require_any("work_report:view", "work_report:create"))):
    return await WorkReportService(session).preview(payload)


@router.post("/batch-approve", summary="批量审批")
async def batch_approve(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_all("work_report:approve"))):
    result = await WorkReportService(session).batch_approve(payload)
    await session.commit()
    return result


@router.get("/{report_id}", summary="报工详情")
async def detail(report_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WorkReportService(session).detail(report_id)


@router.post("", summary="新增报工")
async def create(payload: dict, session: AsyncSession = Depends(get_db), ctx=Depends(write)):
    result = await WorkReportService(session).create(payload)
    await session.commit()
    return result


@router.put("/{report_id}", summary="修改报工")
async def update(report_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                 ctx=Depends(require_all("work_report:update"))):
    result = await WorkReportService(session).update(report_id, payload)
    await session.commit()
    return result


@router.delete("/{report_id}", summary="删除报工")
async def delete(report_id: int, session: AsyncSession = Depends(get_db),
                 ctx=Depends(require_all("work_report:delete"))):
    result = await WorkReportService(session).delete(report_id)
    await session.commit()
    return result


@router.post("/{report_id}/submit", summary="提交报工")
async def submit(report_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(write)):
    result = await WorkReportService(session).submit(report_id)
    await session.commit()
    return result


@router.post("/{report_id}/approve", summary="审批通过")
async def approve(report_id: int, payload: dict | None = None,
                  session: AsyncSession = Depends(get_db),
                  ctx=Depends(require_all("work_report:approve"))):
    result = await WorkReportService(session).approve(report_id, payload or {})
    await session.commit()
    return result


@router.post("/{report_id}/reject", summary="审批驳回")
async def reject(report_id: int, payload: dict | None = None,
                 session: AsyncSession = Depends(get_db),
                 ctx=Depends(require_all("work_report:approve"))):
    result = await WorkReportService(session).reject(report_id, payload or {})
    await session.commit()
    return result


@router.post("/{report_id}/reverse", summary="冲销报工")
async def reverse(report_id: int, payload: dict | None = None,
                  session: AsyncSession = Depends(get_db),
                  ctx=Depends(require_all("work_report:reverse"))):
    result = await WorkReportService(session).reverse(report_id, payload or {})
    await session.commit()
    return result


@router.post("/{report_id}/sop-viewed", summary="记录 SOP 已读")
async def sop_viewed(report_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    result = await WorkReportService(session).mark_sop_viewed(report_id)
    await session.commit()
    return result
