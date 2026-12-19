# -*- coding: utf-8 -*-
"""core.resource_middleware —— 全局/账号级并发、频率、体量与流量配额。

必须注册在 auth_middleware 之内（先注册 auth，再注册本中间件前的顺序见
server.py 说明）：这样可利用服务端已解析的 ``request.state.user_id``，且
未通过认证的请求不会消耗账号配额。
"""
from __future__ import annotations

import logging
import time

from fastapi import Request
from starlette.responses import Response

from core.api_errors import ApiError, ErrorCode
from routes.api_v1.envelope import error_response
from services import resource_control

logger = logging.getLogger("jac_s800.resource_middleware")

__all__ = ["resource_middleware"]


def _content_length(request: Request) -> int:
    raw = request.headers.get("content-length")
    if not raw:
        return 0
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def _error_response(request: Request, exc: resource_control.QuotaExceeded):
    code = (ErrorCode.PAYLOAD_TOO_LARGE if exc.status == 413
            else ErrorCode.RATE_LIMITED if exc.status == 429
            else ErrorCode.INTERNAL)
    err = ApiError(
        code, exc.message,
        detail={"reason": exc.reason, "retryAfter": exc.retry_after,
                "limit": exc.limit, "active": exc.active},
    )
    resp = error_response(err)
    if exc.retry_after > 0:
        resp.headers["Retry-After"] = str(int(exc.retry_after))
    resp.headers.setdefault("X-Server-Time", str(int(time.time() * 1000)))
    return resp


def _audit_rejected(request: Request, exc: resource_control.QuotaExceeded) -> None:
    try:
        from core import audit_log

        user = getattr(getattr(request, "state", None), "user", None) or {}
        audit_log.emit(
            "resource.limit_rejected", "blocked",
            actor=user.get("userUid") or user.get("id"),
            request_id=getattr(request.state, "trace_id", None),
            route=f"{request.method} {request.url.path}", reason=exc.reason,
            details={"resource": exc.resource, "limit": exc.limit,
                     "active": exc.active},
        )
    except Exception:  # noqa: BLE001
        pass


def _wrap_streaming(response: Response, lease: resource_control.Lease) -> None:
    original = getattr(response, "body_iterator", None)
    if original is None:
        return

    async def guarded():
        try:
            async for chunk in original:
                yield chunk
        finally:
            try:
                resource_control.release(lease)
            finally:
                close = getattr(original, "aclose", None)
                if close:
                    try:
                        await close()
                    except Exception:  # noqa: BLE001
                        pass

    response.body_iterator = guarded()


async def resource_middleware(request: Request, call_next):
    if request.method.upper() == "OPTIONS":
        return await call_next(request)

    uid = getattr(request.state, "user_id", None)
    try:
        lease = resource_control.admit(
            int(uid) if uid else None,
            method=request.method,
            content_length=_content_length(request),
        )
    except resource_control.QuotaExceeded as exc:
        _audit_rejected(request, exc)
        return _error_response(request, exc)

    response = None
    try:
        response = await call_next(request)
    except Exception:
        resource_control.release(lease)
        raise
    if hasattr(response, "body_iterator"):
        _wrap_streaming(response, lease)
    else:
        resource_control.release(lease)
    return response
