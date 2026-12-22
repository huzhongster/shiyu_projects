"""请求 ID、结构化访问日志、安全头、限流四类中间件。"""
from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings
from app.core.errors import RateLimitError
from app.core.logging import get_logger, request_id_ctx
from app.i18n.locale import reset_locale, resolve_locale, set_locale

log = get_logger("app.http")

_SAFE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}


class RequestContextMiddleware(BaseHTTPMiddleware):
    """为每个请求注入 request_id，并输出结构化访问日志。"""

    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
        token = request_id_ctx.set(rid)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            elapsed = (time.perf_counter() - started) * 1000
            log.exception(
                "请求处理异常",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "elapsed_ms": round(elapsed, 1),
                },
            )
            raise
        finally:
            request_id_ctx.reset(token)

        elapsed = (time.perf_counter() - started) * 1000
        response.headers["X-Request-ID"] = rid
        log.info(
            "http_request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "elapsed_ms": round(elapsed, 1),
                "client": request.client.host if request.client else "-",
            },
        )
        return response


class LocaleMiddleware(BaseHTTPMiddleware):
    """按请求头/查询参数解析当前语言，并写入 ContextVar 供服务层读取。"""

    async def dispatch(self, request: Request, call_next):
        token = set_locale(resolve_locale(request))
        request.state.locale = resolve_locale(request)
        try:
            return await call_next(request)
        finally:
            reset_locale(token)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """统一安全响应头；生产环境附加 HSTS。"""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        for key, value in _SAFE_HEADERS.items():
            response.headers.setdefault(key, value)
        if get_settings().is_production:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """轻量滑动窗口限流，按客户端 IP + 路径分组。"""

    def __init__(self, app, *, limit: int = 300, window_seconds: int = 60):
        super().__init__(app)
        self.limit = limit
        self.window = window_seconds
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    async def dispatch(self, request: Request, call_next):
        if request.url.path in ("/health", "/ready", "/api/v1/events/stream"):
            return await call_next(request)

        client = request.client.host if request.client else "unknown"
        key = f"{client}:{request.url.path}"
        now = time.monotonic()
        bucket = self._buckets[key]
        while bucket and now - bucket[0] > self.window:
            bucket.popleft()

        if len(bucket) >= self.limit:
            err = RateLimitError(details={"limit": self.limit, "window_seconds": self.window})
            return JSONResponse(
                status_code=err.status_code,
                content={"error": err.to_payload()},
                headers={"Retry-After": str(self.window)},
            )
        bucket.append(now)
        return await call_next(request)
