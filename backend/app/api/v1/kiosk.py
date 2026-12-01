"""工位机（Kiosk）接口：设备登录、任务看板、扫码报工。

工位机同样是"登录后无状态调用"，只是 ``device`` 标记为 ``KIOSK``，
以便后端在会话与审计上做区分（见 ``docs/03`` 多端章节）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, device_of, get_db, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext, reset_ctx, set_ctx
from app.core.errors import AppError, ErrorCode
from app.repositories.system_repo import TenantRepo
from app.services.auth_service import AuthService
from app.services.report_service import ReportService
from app.services.task_service import TaskService
from app.services.work_report_service import WorkReportService

router = APIRouter(prefix="/kiosk", tags=["工位机"], route_class=EnvelopeRoute)

view = require_any("task:view", "work_report:create")


@router.post("/login", summary="工位机登录（刷卡/工号+口令）")
async def login(payload: dict, request: Request, session: AsyncSession = Depends(get_db)):
    tenant_code = str(payload.get("tenantCode") or "F001")
    tenant = await TenantRepo(session).by_code(tenant_code)
    if tenant is None:
        raise AppError(ErrorCode.NOT_FOUND, "工厂不存在或已停用", detail={"tenantCode": tenant_code})

    token = set_ctx(RequestContext(
        tenant_id=tenant.id,
        device="KIOSK",
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
        trace_id=getattr(request.state, "trace_id", None) or "login",
        timezone=tenant.timezone or "Asia/Shanghai",
    ))
    try:
        result = await AuthService(session).login(
            payload, ip=client_ip(request),
            user_agent=request.headers.get("user-agent"), device="KIOSK",
        )
        await session.commit()
        return result
    finally:
        reset_ctx(token)


@router.get("/board", summary="工位机任务看板")
async def board(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    params = dict(request.query_params)
    # 工位机看板默认只看「在制」任务：READY 待开工 / DISPATCHED 已派工 / RUNNING 进行中。
    # 早期写的 PENDING,PROCESSING 里 PROCESSING 不是任务状态，筛选永远落空。
    params.setdefault("status", "READY,DISPATCHED,RUNNING")
    return await TaskService(session).list_page(params)


@router.get("/tasks", summary="工位机我的任务")
async def tasks(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await TaskService(session).mine(dict(request.query_params))


@router.get("/scan/{code}", summary="工位机扫码")
async def scan(code: str, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await WorkReportService(session).scan(code)


@router.post("/reports", summary="工位机快捷报工")
async def create_report(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_any("work_report:create"))):
    payload.setdefault("device", "KIOSK")
    result = await WorkReportService(session).create(payload)
    await session.commit()
    return result


@router.get("/metrics", summary="工位机产量指标卡")
async def metrics(request: Request, session: AsyncSession = Depends(get_db),
                  ctx=Depends(require_any("report:view", "task:view"))):
    return await ReportService(session).screen(dict(request.query_params))


@router.get("/device", summary="工位机信息")
async def device(request: Request):
    return {"device": "KIOSK", "clientDevice": device_of(request), "ip": client_ip(request)}
