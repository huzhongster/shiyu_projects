"""HTTP 中间件：TraceId、访问日志、限流、IP 策略。

顺序（由外到内，见 ``docs/00`` §5）：

    TraceId → 访问日志 → 限流 → IP 策略 → 业务路由

中间件只做横切关注点，不允许访问业务 service；需要读写库的策略
（如 IP 黑白名单）通过缓存快照实现，避免每请求一次数据库往返。
"""

from __future__ import annotations

import logging
import secrets
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import settings
from app.core.context import RequestContext, reset_ctx, set_ctx
from app.core.errors import DEFAULT_MESSAGES, ErrorCode
from app.infra.redis import get_cache, rate_key

logger = logging.getLogger("app.access")

TRACE_HEADER = "X-Trace-Id"
_SKIP_PATHS = ("/health", "/open/health", "/docs", "/openapi.json", "/redoc")


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _error_body(code: int, message: str, trace_id: str, detail=None) -> dict:
    data = {"detail": detail} if detail is not None else None
    return {"code": code, "message": message, "data": data, "traceId": trace_id}


def _rate_policy(path: str, method: str = "GET") -> tuple[str, int, int, int]:
    """按路径 + 方法判定限流桶，返回 ``(bucket, limit, error_code, window_seconds)``。

    导入/导出只统计**写操作**（POST/PUT/DELETE）：列表、模板、任务详情这些
    只读请求落到普通接口桶，否则打开一次导入中心（模板 + 任务两个请求）
    就会吃掉整点配额。导出仍然是下载即计数。
    """
    write = method.upper() not in ("GET", "HEAD", "OPTIONS")
    if path.endswith("/auth/login") or path.endswith("/kiosk/login"):
        return "login", settings.rate_limit_login, ErrorCode.RATE_LIMITED_LOGIN, 60
    if path.startswith("/api/v1/ai/"):
        return "ai", settings.rate_limit_ai, ErrorCode.RATE_LIMITED, 60
    if path.startswith("/api/v1/agents/"):
        # Agent 运行是 SSE 长连接 + 多轮工具调用，成本远高于一次问数；
        # 但卡片、预警、建议、配置这些普通读写要留在默认桶里 —— 打开一次
        # Agent 市场页就要发 4~5 个请求，按 run 的配额算会被自己限死。
        if write and "/run" in path:
            return "agent", settings.rate_limit_agent, ErrorCode.RATE_LIMITED, 60
        return "api", settings.rate_limit_user, ErrorCode.RATE_LIMITED, 60
    if "/import" in path and write:
        return "import", settings.rate_limit_import, ErrorCode.RATE_LIMITED_IMPORT, 3600
    if "/export" in path:
        return "export", settings.rate_limit_export, ErrorCode.RATE_LIMITED_EXPORT, 3600
    return "api", settings.rate_limit_user, ErrorCode.RATE_LIMITED, 60


class TraceMiddleware(BaseHTTPMiddleware):
    """为每个请求生成 traceId，写入 ``request.state`` 与上下文。"""

    async def dispatch(self, request: Request, call_next):
        trace_id = request.headers.get(TRACE_HEADER) or secrets.token_hex(16)
        request.state.trace_id = trace_id
        token = set_ctx(RequestContext(
            device=(request.headers.get("x-device") or "WEB").upper(),
            ip=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            trace_id=trace_id,
            timezone=settings.default_timezone,
        ))
        try:
            response = await call_next(request)
        finally:
            reset_ctx(token)
        response.headers[TRACE_HEADER] = trace_id
        return response


class AccessLogMiddleware(BaseHTTPMiddleware):
    """结构化访问日志：方法、路径、状态、耗时、traceId。"""

    async def dispatch(self, request: Request, call_next):
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:  # noqa: BLE001 - 交由全局异常处理器
            cost = (time.perf_counter() - started) * 1000
            logger.exception("request failed", extra={
                "method": request.method, "path": request.url.path, "costMs": round(cost, 2),
                "traceId": getattr(request.state, "trace_id", None),
            })
            raise
        cost = (time.perf_counter() - started) * 1000
        logger.info("request", extra={
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "costMs": round(cost, 2),
            "ip": _client_ip(request),
            "traceId": getattr(request.state, "trace_id", None),
        })
        response.headers["X-Response-Time"] = f"{cost:.1f}ms"
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """基于缓存的限流（用户/IP 维度 + 登录 / 导出 / 导入专项）。

    命中限流返回 429，并按场景给出细分错误码：

    ==========  =======  ==================================
    场景         错误码    窗口与默认阈值
    ==========  =======  ==================================
    普通接口      42901    60s / ``rate_limit_user``
    登录          42903    60s / ``rate_limit_login``
    智能问数      42901    60s / ``rate_limit_ai``
    导出          42904    3600s / ``rate_limit_export``
    导入          42905    3600s / ``rate_limit_import``（仅写操作）
    ==========  =======  ==================================

    未超限的响应同样带 ``X-RateLimit-Limit`` / ``-Remaining`` / ``-Reset``，
    便于前端提前提示。

    两个开关：``rate_limit_enabled`` 总闸（``APP_RATE_LIMIT_ENABLED=false``），
    以及单桶阈值 ``<= 0`` 表示该桶不限流（``APP_RATE_LIMIT_USER=0``）。
    """

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not settings.rate_limit_enabled:
            return await call_next(request)
        if any(path.startswith(p) for p in _SKIP_PATHS):
            return await call_next(request)

        bucket, limit, code, window = _rate_policy(path, request.method)
        if limit <= 0:
            return await call_next(request)

        cache = get_cache()
        ip = _client_ip(request)
        now = time.time()
        slot = int(now // window)
        key = rate_key(bucket, f"{ip}:{slot}")
        count = await cache.incr(key, ttl=window + 10)
        remaining = max(limit - count, 0)
        reset = int(window - (now % window)) or 1
        headers = {
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(reset),
            "X-RateLimit-Bucket": bucket,
        }

        if count > limit:
            trace_id = getattr(request.state, "trace_id", "")
            headers["Retry-After"] = str(reset)
            base = DEFAULT_MESSAGES.get(code) or "请求过于频繁，请稍后再试"
            # 把重试等待时间写进 message：前端直接弹这句话，用户才知道等多久
            return JSONResponse(
                status_code=429,
                headers=headers,
                content=_error_body(code, f"{base}（{reset} 秒后可重试）",
                                    trace_id, {"limit": limit, "retryAfter": reset}),
            )

        response = await call_next(request)
        for name, value in headers.items():
            response.headers[name] = value
        return response


class IpPolicyMiddleware(BaseHTTPMiddleware):
    """IP 黑名单拦截。

    黑名单快照由系统配置接口写入缓存键 ``ip:block:<ip>``（TTL 由配置方决定），
    中间件只读缓存，保证不产生额外数据库往返。
    """

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if any(path.startswith(p) for p in _SKIP_PATHS):
            return await call_next(request)
        ip = _client_ip(request)
        cache = get_cache()
        if await cache.get(f"ip:block:{ip}"):
            trace_id = getattr(request.state, "trace_id", "")
            return JSONResponse(
                status_code=403,
                content=_error_body(40305, "当前 IP 不被允许访问", trace_id),
            )
        return await call_next(request)
