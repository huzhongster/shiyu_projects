"""应用工厂：装配中间件、路由与静态资源。

中间件顺序很关键（Starlette 是后注册先执行）：
注册顺序 CORS -> RequestContext -> 异常兜底，
实际执行顺序 异常兜底 -> RequestContext -> CORS。
"""
from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routers import auth as auth_router
from app.api.routers import market as market_router
from app.api.routers import me as me_router
from app.core.config import settings
from app.core.database import session_scope
from app.core.errors import AppError, DatabaseError
from app.core.logging import configure_logging, get_logger, request_id_ctx
from app.core.ratelimit import limiter
from app.schemas import HealthResponse, ReadyResponse
from app.services.catalog import scan_skills
from app.repositories import SkillRepository

VERSION = "1.0.0"
logger = get_logger("skillhub.app")

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


def sync_skill_catalog() -> int:
    """把 skills/ 目录同步进数据库。幂等，可反复执行。"""
    records = scan_skills(settings.skills_root_path)
    if not records:
        return 0
    with session_scope() as db:
        created, updated = SkillRepository(db).upsert_many(records)
    logger.info(
        "技能目录同步完成",
        extra={"extra_fields": {"created": created, "updated": updated, "total": len(records)}},
    )
    return len(records)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(settings.log_level)
    logger.info(
        "服务启动",
        extra={
            "extra_fields": {
                "app": settings.app_name,
                "environment": settings.environment,
                "version": VERSION,
            }
        },
    )
    if settings.skill_scan_on_startup:
        try:
            sync_skill_catalog()
        except Exception as exc:  # 目录缺失不应阻断启动
            logger.error("技能目录同步失败", extra={"extra_fields": {"reason": str(exc)}})
    yield
    logger.info("服务停止")


def create_app() -> FastAPI:
    app = FastAPI(
        title=f"{settings.app_name} API",
        version=VERSION,
        description="汽车制造全场景 Agent 技能市场 —— 认证、目录、安装关系",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-Id"],
        max_age=600,
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        token = request_id_ctx.set(rid)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)

        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        response.headers["X-Request-Id"] = rid
        # 安全头
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        logger.info(
            "请求完成",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
                "user_id": getattr(request.state, "user_id", None),
                "client_ip": request.client.host if request.client else None,
            },
        )
        return response

    # ── 异常处理：客户端只看到规范化结构，绝不泄漏堆栈 ──────────────────
    @app.exception_handler(AppError)
    async def _app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [
            {"field": ".".join(str(x) for x in e.get("loc", [])[1:]) or "body", "message": e.get("msg", "")}
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "请求参数不合法",
                    "details": {"fields": fields},
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": f"HTTP_{exc.status_code}", "message": str(exc.detail)}},
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(SQLAlchemyError)
    async def _db_error(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.error("数据库异常", extra={"extra_fields": {"reason": type(exc).__name__}}, exc_info=True)
        err = DatabaseError()
        return JSONResponse(status_code=err.status_code, content=err.to_payload())

    @app.exception_handler(Exception)
    async def _unhandled(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("未捕获异常", extra={"extra_fields": {"reason": type(exc).__name__}}, exc_info=True)
        message = str(exc) if settings.debug else "服务内部错误，请稍后重试"
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR", "message": message}},
        )

    # ── 健康检查 ────────────────────────────────────────────────────────
    @app.get("/health", response_model=HealthResponse, tags=["ops"])
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok", app=settings.app_name, environment=settings.environment, version=VERSION
        )

    @app.get("/ready", response_model=ReadyResponse, tags=["ops"])
    def ready() -> ReadyResponse:
        db_state = "ok"
        skills_loaded = 0
        try:
            with session_scope() as db:
                skills_loaded = SkillRepository(db).count()
        except Exception as exc:
            logger.error("就绪检查失败", extra={"extra_fields": {"reason": str(exc)}})
            db_state = "error"
        return ReadyResponse(
            status="ready" if db_state == "ok" else "degraded",
            database=db_state,
            skills_loaded=skills_loaded,
        )

    if settings.debug or not settings.is_production:
        @app.post("/api/v1/testing/reset-rate-limit", tags=["ops"], include_in_schema=False)
        def _reset_rate_limit() -> dict:
            """仅非生产可用：自动化测试用，清空进程内限流计数。"""
            limiter.reset()
            return {"reset": True}

    # ── 业务路由 ────────────────────────────────────────────────────────
    app.include_router(auth_router.router, prefix="/api/v1")
    app.include_router(market_router.router, prefix="/api/v1")
    app.include_router(me_router.router, prefix="/api/v1")

    # ── 前端静态资源 ────────────────────────────────────────────────────
    if FRONTEND_DIR.exists():
        assets = FRONTEND_DIR / "assets"
        if assets.exists():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

        @app.get("/login", include_in_schema=False)
        def login_page() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

    return app


app = create_app()
