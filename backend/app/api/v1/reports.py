"""报表接口：报表目录、通用查询、导出、订阅、首页驾驶舱聚合。

两套引擎并存（兼容期）：

- 新引擎 :class:`ReportQueryService` —— 8 张 PRD 报表（PROD_PROGRESS / OUTPUT_STATS /
  WO_SUMMARY / WIP / DEFECT_ANALYSIS / EMPLOYEE_PERF / WAGE_SHEET / INV_STOCK），
  支持多维聚合、KPI、图表、60 秒缓存与刷新。
- 旧引擎 :class:`ReportService` —— 7 张历史报表代码，保证既有前端与测试不回归。

``GET /reports/{code}/query`` 按 code 自动路由；新代码也可用 ``POST`` 传复杂筛选。

``GET /reports/home/{overview,todos,trends}`` 是首页（``/rs/RS-10``）专用聚合，
把原先「4 个报表查询 + 客户端聚合」压成 2 个标量请求（趋势单独一个）。
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.home_service import HomeService
from app.services.report_def_service import ReportSubscriptionService
from app.services.report_query import ReportQueryService
from app.services.report_service import ReportService

router = APIRouter(prefix="/reports", tags=["报表看板"], route_class=EnvelopeRoute)

view = require_any("report:view")
exporter = require_all("report:export")
config = require_any("report:config", "report:view")
subscriber = require_any("report:subscribe", "report:view")
#: 首页驾驶舱：看板与报表同权，避免新增 ``home:view`` 权限码
home_view = require_any("report:view", "work_order:view")


@router.get("/catalog", summary="报表目录（历史引擎，保持兼容）")
async def catalog(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return ReportService(session).catalog()


@router.get("/engine/catalog", summary="报表目录（报表引擎，RS-01~RS-08）")
async def engine_catalog(ctx=Depends(view)):
    items = ReportQueryService.catalog()
    return {
        "list": items,
        "total": len(items),
        "groups": sorted({item["group"] for item in items}),
    }


@router.get("/dashboard", summary="工作台看板")
async def dashboard(request: Request, session: AsyncSession = Depends(get_db),
                    ctx=Depends(require_any("report:view", "work_order:view"))):
    return await ReportService(session).dashboard(dict(request.query_params))


@router.get("/screen", summary="车间大屏")
async def screen(request: Request, session: AsyncSession = Depends(get_db),
                 ctx=Depends(require_any("report:view", "report:export"))):
    return await ReportService(session).screen(dict(request.query_params))


# --------------------------------------------------------------- 首页驾驶舱
# 注意：这三条必须声明在 ``/{code}/…`` 之前，避免被路径参数吞掉。
@router.get("/home/overview", summary="首页总览聚合")
async def home_overview(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(home_view)):
    return await HomeService(session).overview(dict(request.query_params))


@router.get("/home/todos", summary="首页待办聚合")
async def home_todos(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(home_view)):
    return await HomeService(session).todos(dict(request.query_params))


@router.get("/home/trends", summary="首页产量趋势")
async def home_trends(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(home_view)):
    return await HomeService(session).trends(dict(request.query_params))


@router.get("/home/time-scopes", summary="首页快捷时间区间与推荐")
async def home_time_scopes(request: Request, session: AsyncSession = Depends(get_db),
                           ctx=Depends(home_view)):
    return await HomeService(session).time_scopes(dict(request.query_params))


@router.get("/home/todo-logs", summary="待办处置台账")
async def home_todo_logs(request: Request, session: AsyncSession = Depends(get_db),
                         ctx=Depends(home_view)):
    return await HomeService(session).todo_logs(dict(request.query_params))


@router.post("/home/todo-actions", summary="记录待办处置（已阅 / 已派单 / 已完成）")
async def home_todo_action(payload: dict = Body(default_factory=dict),
                           session: AsyncSession = Depends(get_db),
                           ctx=Depends(require_any("report:view", "task:dispatch"))):
    return await HomeService(session).record_todo_action(payload)


# --------------------------------------------------------------------- 查询
@router.get("/{code}/query", summary="执行报表查询（GET 查询串）")
async def query(code: str, request: Request, session: AsyncSession = Depends(get_db),
                ctx=Depends(view)):
    params = dict(request.query_params)
    service = ReportQueryService(session)
    if service.supports(code):
        return await service.query(code, params)
    return await ReportService(session).query(code, params)


@router.post("/{code}/query", summary="执行报表查询（POST 复杂入参）")
async def query_post(code: str, payload: dict = Body(default_factory=dict),
                     session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    service = ReportQueryService(session)
    if service.supports(code):
        return await service.query(code, payload)
    flat = {**(payload.get("filters") or {}), **{k: v for k, v in payload.items()
                                                 if not isinstance(v, (dict, list))}}
    return await ReportService(session).query(code, {k: str(v) for k, v in flat.items()})


@router.get("/{code}/meta", summary="报表元信息（列/筛选/动作）")
async def meta(code: str, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    service = ReportQueryService(session)
    if not service.supports(code):
        return {"code": code, "source": "LEGACY", "columns": [], "meta": {}}
    payload = await service.query(code, {"pageSize": 1, "refresh": 1})
    return {
        "code": payload["code"],
        "name": payload["name"],
        "group": payload["group"],
        "columns": payload["columns"],
        "kpis": payload["kpis"],
        "meta": payload["meta"],
        "source": "REPORT_ENGINE",
    }


# --------------------------------------------------------------------- 导出
@router.get("/{code}/export", summary="导出报表数据（同步返回全量行）")
async def export(code: str, request: Request, session: AsyncSession = Depends(get_db),
                 ctx=Depends(exporter)):
    params = dict(request.query_params)
    service = ReportQueryService(session)
    if service.supports(code):
        return await service.export_rows(code, params)
    return await ReportService(session).export_rows(code, params)


@router.post("/{code}/export", summary="导出报表数据（POST）")
async def export_post(code: str, payload: dict = Body(default_factory=dict),
                      session: AsyncSession = Depends(get_db), ctx=Depends(exporter)):
    service = ReportQueryService(session)
    if service.supports(code):
        return await service.export_rows(code, payload)
    return await ReportService(session).export_rows(code, payload)


# --------------------------------------------------------------------- 订阅
@router.get("/subscriptions", summary="订阅列表")
async def list_subscriptions(reportCode: str | None = Query(default=None),
                             session: AsyncSession = Depends(get_db),
                             ctx=Depends(subscriber)):
    service = ReportSubscriptionService(session)
    if reportCode:
        return {"list": await service.by_report(reportCode)}
    return await service.list_page({"pageSize": 100})


@router.post("/subscriptions", summary="新建订阅")
async def create_subscription(payload: dict = Body(...),
                              session: AsyncSession = Depends(get_db),
                              ctx=Depends(subscriber)):
    return await ReportSubscriptionService(session).create(payload)


@router.put("/subscriptions/{sub_id}", summary="修改订阅")
async def update_subscription(sub_id: int, payload: dict = Body(...),
                              session: AsyncSession = Depends(get_db),
                              ctx=Depends(subscriber)):
    return await ReportSubscriptionService(session).update(sub_id, payload)


@router.delete("/subscriptions/{sub_id}", summary="删除订阅")
async def delete_subscription(sub_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(subscriber)):
    return await ReportSubscriptionService(session).delete(sub_id)


@router.post("/subscriptions/{sub_id}/toggle", summary="启用/停用订阅")
async def toggle_subscription(sub_id: int, payload: dict = Body(default_factory=dict),
                              session: AsyncSession = Depends(get_db),
                              ctx=Depends(subscriber)):
    return await ReportSubscriptionService(session).toggle(
        sub_id, bool(payload.get("enabled", True)))


@router.post("/subscriptions/{sub_id}/run", summary="立即执行订阅（演示）")
async def run_subscription(sub_id: int, session: AsyncSession = Depends(get_db),
                           ctx=Depends(subscriber)):
    return await ReportSubscriptionService(session).run_now(sub_id)
