"""FastAPI 应用装配：中间件顺序、全局异常处理、生命周期、静态资源。"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.middleware import (
    LocaleMiddleware, RateLimitMiddleware, RequestContextMiddleware, SecurityHeadersMiddleware,
)
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import configure_logging, get_logger
from app.db import models  # noqa: F401  确保模型注册到 metadata
from app.db.session import Base, engine, run_additive_migrations
from app.i18n import tmsg
from app.realtime.broker import broker
from app.services.alert_scheduler import run_daily_scan_loop

settings = get_settings()
configure_logging(settings.log_level)
log = get_logger("app.main")

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动：绑定事件循环供 SSE 跨线程投递
    broker.bind_loop(asyncio.get_running_loop())
    applied = run_additive_migrations()
    Base.metadata.create_all(bind=engine)
    if applied:
        log.info("已补齐缺失字段", extra={"columns": applied})
    # 英文译文目录自动回填（幂等）：保证从夹具/新库启动时开箱即有英文数据
    try:
        from app.db.session import session_scope
        from app.i18n.backfill import backfill_missing_alert_texts, seed_translations

        with session_scope() as db:
            seed_translations(db)
            db.commit()
            backfill_missing_alert_texts(db)
            db.commit()
    except Exception:  # noqa: BLE001 启动不因译文回填失败而阻断
        log.exception("英文译文回填失败")
    log.info(
        "应用启动",
        extra={
            "env": settings.app_env,
            "cors_origins": settings.cors_origin_list,
            "db": settings.database_url.split("///")[-1],
        },
    )
    # 告警每日扫描：内置 asyncio 定时任务，启动即扫一次
    scan_task = asyncio.create_task(run_daily_scan_loop())
    yield
    log.info("应用开始优雅停机：正在关闭连接与数据库引擎")
    scan_task.cancel()
    try:
        await scan_task
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass
    engine.dispose()
    log.info("优雅停机完成")


app = FastAPI(
    title="PMS-APQP 项目管理工作台 API",
    description=(
        "基于《PMS-APQP对照任务清单-含状态管理》构建的全栈项目管理后端。"
        "覆盖 46 项 PMS-APQP 对照任务、28 项投产任务、GR2A/GR2B/GR3/GR4 门评审、"
        "会议邀请、交付物检查表与实时看板。"
    ),
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

# 中间件顺序：先加的最外层。请求流：RequestContext -> CORS -> Security -> RateLimit
app.add_middleware(RateLimitMiddleware, limit=600, window_seconds=60)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=settings.cors_allow_credentials,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization", "Content-Type", "X-Request-ID", "X-Locale", "Accept-Language",
    ],
    expose_headers=["X-Request-ID"],
    max_age=600,
)
app.add_middleware(RequestContextMiddleware)
app.add_middleware(LocaleMiddleware)


# ------------------------------------------------------------ 异常处理
@app.exception_handler(AppError)
async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    if exc.status_code >= 500:
        log.error("业务异常", extra={"code": exc.code, "path": request.url.path})
    else:
        log.warning(
            "请求被拒绝",
            extra={"code": exc.code, "path": request.url.path, "detail": exc.message},
        )
    return JSONResponse(status_code=exc.status_code, content={"error": exc.to_payload()})


@app.exception_handler(RequestValidationError)
async def handle_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = [
        {"field": ".".join(str(x) for x in e.get("loc", [])[1:]), "message": e.get("msg", "")}
        for e in exc.errors()
    ]
    log.warning("入参校验失败", extra={"path": request.url.path, "errors": errors})
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": tmsg("error.validation"),
                "details": errors,
            }
        },
    )


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": f"HTTP_{exc.status_code}",
                "message": str(exc.detail),
            }
        },
    )


@app.exception_handler(Exception)
async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    # 绝不把堆栈暴露给客户端，仅落在结构化日志中
    log.exception("未捕获异常", extra={"path": request.url.path})
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "INTERNAL_ERROR", "message": tmsg("error.internal")}},
    )


# ------------------------------------------------------------ 健康检查
@app.get("/health", tags=["ops"])
def health() -> dict:
    return {"status": "ok", "service": settings.app_name, "env": settings.app_env}


@app.get("/ready", tags=["ops"])
def ready() -> dict:
    checks: dict[str, str] = {}
    healthy = True
    try:
        from sqlalchemy import text

        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:  # pragma: no cover
        checks["database"] = f"error: {exc}"
        healthy = False
    checks["sse_subscribers"] = str(broker.subscriber_count)
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ready" if healthy else "degraded", "checks": checks},
    )


app.include_router(api_router)


# ------------------------------------------------------------ 前端静态资源
if FRONTEND_DIST.exists():
    app.mount(
        "/assets",
        StaticFiles(directory=FRONTEND_DIST / "assets"),
        name="assets",
    )

    @app.get("/", include_in_schema=False)
    def spa_root() -> FileResponse:
        return FileResponse(FRONTEND_DIST / "index.html")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        candidate = FRONTEND_DIST / full_path
        if candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
