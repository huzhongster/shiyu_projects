"""车间大屏接口：大屏数据、公开令牌与健康探测。"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_any
from app.api.envelope import EnvelopeRoute
from app.core.context import get_ctx
from app.core.errors import AppError, ErrorCode
from app.services.dashboard_service import ScreenTokenService, _sanitize
from app.services.report_query import ReportQueryService
from app.services.report_service import ReportService

router = APIRouter(prefix="/screen", tags=["大屏"], route_class=EnvelopeRoute)


@router.get("/metrics", summary="大屏核心指标")
async def metrics(request: Request, session: AsyncSession = Depends(get_db),
                  ctx=Depends(require_any("report:view"))):
    return await ReportService(session).screen(dict(request.query_params))


@router.get("/dashboard", summary="大屏看板（含趋势）")
async def dashboard(request: Request, session: AsyncSession = Depends(get_db),
                    ctx=Depends(require_any("report:view"))):
    return await ReportService(session).dashboard(dict(request.query_params))


@router.get("/reports/{code}", summary="大屏报表块")
async def block(code: str, request: Request, session: AsyncSession = Depends(get_db),
                ctx=Depends(require_any("report:view"))):
    return await ReportService(session).query(code, dict(request.query_params))


@router.get("/context", summary="大屏上下文（刷新节奏/时区）")
async def context():
    ctx = get_ctx()
    return {"timezone": ctx.timezone, "device": ctx.device, "traceId": ctx.trace_id}


async def public_token_checker(token: str) -> str:
    """免登录接口的「令牌自校验」依赖，替代用户权限依赖。"""
    if len(token or "") < 16:
        raise AppError(ErrorCode.SCREEN_TOKEN_INVALID, "播放链接无效或已失效")
    return token


# ---------------------------------------------------------------- 免登录播放
@router.get("/play/{token}", summary="播放令牌解析（匿名）")
async def play(token: str, session: AsyncSession = Depends(get_db)):
    """按发布令牌返回脱敏看板快照，无需登录（大屏投屏场景）。"""
    return await ScreenTokenService(session).resolve(token)


@router.post("/play/{token}/data", summary="播放令牌取数（匿名）")
async def play_data(token: str, payload: dict = Body(default_factory=dict),
                    session: AsyncSession = Depends(get_db),
                    _guard: str = Depends(public_token_checker)):
    """大屏组件取数：仅允许已发布看板声明的报表代码。"""
    snapshot = await ScreenTokenService(session).resolve(token)
    code = str(payload.get("code") or "").upper()
    allowed = {
        str((widget.get("dataSource") or {}).get("code") or "").upper()
        for widget in snapshot["widgets"]
    }
    if not code or code not in allowed:
        raise AppError(ErrorCode.FORBIDDEN_PERMISSION, "该报表未在看板中配置",
                       detail={"code": code})
    params = dict(payload.get("params") or {})
    params.setdefault("pageSize", 50)
    data = await ReportQueryService(session).query(code, params)
    for key in ("rows", "list", "totals", "summary", "kpis", "chart"):
        if key in data:
            data[key] = _sanitize(data[key])
    # 列定义只保留脱敏后仍存在的字段，供大屏渲染表头 / 判断列类型
    kept = {
        str(key)
        for row in (data.get("rows") or [])[:1]
        if isinstance(row, dict)
        for key in row
    }
    if isinstance(data.get("columns"), list):
        data["columns"] = [
            item
            for item in data["columns"]
            if isinstance(item, dict) and str(item.get("key")) in kept
        ]
    return data
