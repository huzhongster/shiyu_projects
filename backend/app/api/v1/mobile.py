"""移动端聚合接口：首页、我的任务、快捷报工与扫码。"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_ctx, get_db, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext, get_ctx
from app.core.errors import AppError, ErrorCode
from app.services.auth_service import AuthService
from app.services.report_service import ReportService
from app.services.task_service import TaskService
from app.services.work_report_service import WorkReportService

router = APIRouter(prefix="/mobile", tags=["移动端"], route_class=EnvelopeRoute)

task_view = require_any("task:view", "work_report:create")


@router.get("/home", summary="移动端首页聚合")
async def home(request: Request, session: AsyncSession = Depends(get_db),
               ctx: RequestContext = Depends(task_view)):
    tasks = await TaskService(session).mine({"page": 1, "pageSize": 5})
    reports = await WorkReportService(session).recent(5)
    dashboard = await ReportService(session).dashboard({})

    # 我的今日 / 本月工资：工人端首屏只关心「今天挣了多少」，不再翻列表。
    # 未绑定工牌时一律返回零值，避免把全租户报工算进个人收入（越权）。
    today = dt.date.today()
    month_start = today.replace(day=1)
    if ctx.employee_id:
        summary = await WorkReportService(session).my_wage_summary(
            employee_id=ctx.employee_id, month_start=month_start, today=today
        )
    else:
        summary = {"today": 0.0, "month": 0.0, "reportCount": 0, "pendingApprovals": 0}
    my_wage = {
        "employeeId": ctx.employee_id,
        "bound": ctx.employee_id is not None,
        "today": summary["today"],
        "month": summary["month"],
        "reportCount": summary["reportCount"],
        "pendingApprovals": summary["pendingApprovals"],
    }
    return {
        "tasks": tasks,
        "recentReports": reports,
        "dashboard": dashboard,
        "myWage": my_wage,
    }


@router.get("/bind", summary="当前账号的工牌绑定")
async def bind_status(session: AsyncSession = Depends(get_db),
                      ctx: RequestContext = Depends(current_ctx)):
    return await AuthService(session).binding()


@router.post("/bind", summary="绑定工牌（扫码或选人）")
async def bind_employee(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx: RequestContext = Depends(current_ctx)):
    result = await AuthService(session).bind_employee(
        employee_id=payload.get("employeeId"),
        employee_no=payload.get("employeeNo"),
    )
    await session.commit()
    return result


@router.delete("/bind", summary="解绑工牌")
async def unbind_employee(session: AsyncSession = Depends(get_db),
                          ctx: RequestContext = Depends(current_ctx)):
    result = await AuthService(session).unbind_employee()
    await session.commit()
    return result


@router.get("/tasks", summary="移动端我的任务")
async def tasks(request: Request, session: AsyncSession = Depends(get_db),
                ctx=Depends(task_view)):
    return await TaskService(session).mine(dict(request.query_params))


@router.get("/available-tasks", summary="移动端可领取任务")
async def available_tasks(request: Request, session: AsyncSession = Depends(get_db),
                          ctx=Depends(task_view)):
    return await TaskService(session).available(dict(request.query_params))


@router.get("/reports", summary="移动端我的报工")
async def reports(request: Request, session: AsyncSession = Depends(get_db),
                  ctx=Depends(require_any("work_report:view", "work_report:create"))):
    params = dict(request.query_params)
    params.setdefault("mine", "1")
    return await WorkReportService(session).list_page(params)


@router.post("/reports", summary="移动端快捷报工")
async def create_report(payload: dict, session: AsyncSession = Depends(get_db),
                        ctx=Depends(require_any("work_report:create"))):
    result = await WorkReportService(session).create(payload)
    await session.commit()
    return result


@router.get("/report-form/{task_id}", summary="移动端报工表单预填")
async def report_form(task_id: int, request: Request,
                      session: AsyncSession = Depends(get_db),
                      ctx=Depends(require_any("work_report:create", "work_report:view"))):
    detail = await TaskService(session).detail(task_id)
    # 查询参数透传：未绑定工牌的账号（管理员代报）用 `reporterId` 指定报工员工，
    # 数量步进时也复用同一个接口实时试算工资。
    payload = {**dict(request.query_params), "taskId": task_id}
    service = WorkReportService(session)
    try:
        preview = await service.preview(payload)
        needs_reporter = False
    except AppError as err:
        # 没绑工牌又没指定代报人：表单照样要能打开，先让人选「我是谁」。
        if err.code != ErrorCode.MISSING_PARAM:
            raise
        remaining = detail.get("remainingQty")
        preview = {
            "reportQty": 0.0,
            "wageAmount": 0.0,
            "priceMissing": True,
            "remainingQty": float(remaining or 0),
            "overReport": False,
            "paySnapshot": None,
        }
        needs_reporter = True
    return {"task": detail, "preview": preview, "needsReporter": needs_reporter}


@router.get("/scan/{code}", summary="移动端扫码")
async def scan(code: str, session: AsyncSession = Depends(get_db),
               ctx=Depends(require_any("work_report:create", "task:view"))):
    return await WorkReportService(session).scan(code)


@router.get("/profile", summary="移动端个人信息")
async def profile(session: AsyncSession = Depends(get_db),
                  ctx=Depends(require_any("task:view", "work_report:create"))):
    return await AuthService(session).me()


@router.get("/device", summary="当前设备信息")
async def device():
    ctx = get_ctx()
    return {
        "device": ctx.device,
        "timezone": ctx.timezone,
        "employeeId": ctx.employee_id,
        "deptId": ctx.dept_id,
    }
