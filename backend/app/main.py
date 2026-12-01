"""应用入口：``uvicorn app.main:app``。

职责：装配中间件、异常处理器、路由与生命周期资源，
不承载任何业务逻辑（业务在 ``app/services``）。
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.envelope import EnvelopeRoute
from app.api.v1.open_v1 import router as open_v1_router
from app.api.v1.router import router as v1_router
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import configure_logging
from app.api.idempotency import IdempotencyMiddleware
from app.core.middleware import (
    AccessLogMiddleware,
    IpPolicyMiddleware,
    RateLimitMiddleware,
    TraceMiddleware,
)
from app.infra.db import dispose_engine, get_engine
from app.infra.redis import get_cache

logger = logging.getLogger("app")


def _trace(request: Request) -> str:
    return getattr(request.state, "trace_id", None) or "-"


def _envelope(code: int, message: str, trace_id: str, *, data=None, errors=None) -> dict:
    body = {"code": int(code), "message": message, "data": data, "traceId": trace_id}
    if errors:
        body["errors"] = errors
    return body


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging("DEBUG" if settings.debug else "INFO")
    logger.info("application starting", extra={"env": settings.env,
                                              "db": settings.database_url})
    get_cache()  # 预热缓存（Redis 不可用时降级为进程内实现）
    get_engine()
    # 进程内定时任务：订单关单 + 到期预警（见 ``app/tasks/scheduler.py``）
    from app.tasks.scheduler import start_scheduler, stop_scheduler

    tasks = await start_scheduler()
    # Agent 巡检默认关闭（会调大模型），见 ``app/tasks/agent_patrol.py``
    from app.tasks.agent_patrol import start_patrol, stop_patrol

    patrol_tasks = await start_patrol()
    try:
        yield
    finally:
        await stop_patrol(patrol_tasks)
        await stop_scheduler(tasks)
        await dispose_engine()
        await get_cache().close()
        logger.info("application stopped")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description=f"{settings.app_name} · 后端服务（分层：api → service → repository → model）",
        default_response_class=JSONResponse,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )
    #: 全局默认路由类：返回值自动包统一信封
    app.router.route_class = EnvelopeRoute

    # --- 中间件（后添加者先执行）---
    # 幂等放在限流之内、业务路由之外：全部写接口自动生效
    app.add_middleware(IdempotencyMiddleware)
    app.add_middleware(IpPolicyMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(TraceMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Trace-Id", "X-Response-Time"],
    )

    # --- 异常处理器：统一信封 ---
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        return JSONResponse(
            status_code=exc.http_status or 400,
            content=_envelope(int(exc.code), exc.message, _trace(request),
                              data={"detail": exc.detail} if exc.detail is not None else None,
                              errors=exc.errors),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        errors = [
            {
                "field": ".".join(str(p) for p in err.get("loc", []) if p != "body"),
                "message": err.get("msg"),
                "type": err.get("type"),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=400,
            content=_envelope(ErrorCode.VALIDATION, "参数校验失败", _trace(request),
                              errors=errors),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        code = exc.status_code * 100 + 1 if exc.status_code >= 400 else 0
        message = exc.detail if isinstance(exc.detail, str) else "请求失败"
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(code, message, _trace(request)),
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        logger.exception("unhandled error", extra={"path": request.url.path,
                                                   "traceId": _trace(request)})
        return JSONResponse(
            status_code=500,
            content=_envelope(ErrorCode.INTERNAL, "服务暂时不可用，请稍后重试",
                              _trace(request)),
        )

    # --- 路由 ---
    app.include_router(v1_router, prefix=settings.api_prefix)
    app.include_router(open_v1_router)

    @app.get("/health", tags=["开放接口"])
    async def health():
        return {"status": "ok", "env": settings.env, "app": settings.app_name}

    return app


app = create_app()
