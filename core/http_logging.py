# -*- coding: utf-8 -*-
"""core.http_logging —— HTTP 访问日志中间件与 trace 响应头。

与 uvicorn 自带 access log 的区别：
  * 统一格式（日期、级别、文件名:函数:行号、trace_id）；
  * 有耗时 ``duration_ms``（uvicorn 不提供）；
  * 默认跳过 5 秒一次的 ``/health`` 与 2 秒轮询的 ``/api/v1/ts/live/*``，
    避免日志被高频轮询淹没；4xx/5xx 永远记录。

访问日志写 ``logs/access-YYYYMMDD.log``（见 ``core.logging_setup.setup_logging(access=True)``）。
"""
from __future__ import annotations

import os
import time

from core import audit_log
from core.logging_setup import get_logger, log_context
from core.trace import new_trace_id, normalize_trace_id

__all__ = ["access_log_middleware", "should_log_request"]

access_logger = get_logger("jac.access")


def _flag(name: str, default: str = "0") -> bool:
    return str(os.environ.get(name, default)).strip().lower() in ("1", "true", "yes", "on")


def should_log_request(path: str, status: int) -> bool:
    """是否记录一条访问日志（错误始终记录）。"""
    if status >= 400:
        return True
    if path == "/health" and not _flag("JAC_LOG_HEALTH", "0"):
        return False
    if path.startswith("/api/v1/ts/live/") and not _flag("JAC_LOG_ACCESS_ALL", "0"):
        return False
    if path in ("/favicon.ico",):
        return False
    return True


async def access_log_middleware(request, call_next):  # noqa: ANN001 - Starlette 签名
    """为每个请求建立 trace 上下文、记录耗时/状态，并回写 ``X-Trace-Id``。"""
    trace_id = normalize_trace_id(request.headers.get("x-trace-id")) or new_trace_id()
    request.state.trace_id = trace_id
    method = request.method
    path = request.url.path
    started = time.perf_counter()

    def _route_template() -> str:
        try:
            route = request.scope.get("route")
            return str(getattr(route, "path", "") or path)
        except Exception:  # noqa: BLE001
            return path

    def _actor() -> str:
        user = getattr(getattr(request, "state", None), "user", None) or {}
        return str(user.get("userUid") or user.get("id") or "")

    with log_context(trace_id=trace_id):
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = (time.perf_counter() - started) * 1000
            audit_log.emit(
                "http.access", "failure", actor=_actor(), request_id=trace_id,
                route=f"{method} {_route_template()}", reason="unhandled_exception",
                details={"method": method, "status": 500, "durationMs": round(duration_ms, 1)},
            )
            access_logger.exception(
                "request | method=%s route=%s status=500 duration_ms=%.1f",
                method, _route_template(), duration_ms,
            )
            raise

        duration_ms = (time.perf_counter() - started) * 1000
        response.headers.setdefault("X-Trace-Id", trace_id)
        response.headers.setdefault("X-Query-Ms", str(int(duration_ms)))
        status = int(getattr(response, "status_code", 0) or 0)
        route = f"{method} {_route_template()}"
        validation = "failed" if getattr(request.state, "validation_failed", False) else "passed"
        outcome = "success" if status < 400 else ("blocked" if status in (401, 403) else "failure")
        actor = _actor()
        audit_log.emit(
            "http.access", outcome, actor=actor, request_id=trace_id, route=route,
            details={"method": method, "status": status,
                     "durationMs": round(duration_ms, 1), "validation": validation},
        )
        if method not in ("GET", "HEAD", "OPTIONS"):
            has_input = method in ("POST", "PUT", "PATCH", "DELETE") or bool(request.query_params)
            if has_input and status < 400:
                audit_log.emit(
                    "validation", "success", actor=actor, request_id=trace_id, route=route,
                    reason="input_valid", details={"method": method},
                )
            if status < 400:
                audit_log.emit(
                    "state_change", "success", actor=actor, request_id=trace_id, route=route,
                    details={"method": method, "status": status},
                )
        if should_log_request(path, status):
            resp_bytes = response.headers.get("content-length") or "-"
            access_logger.info(
                "request | method=%s route=%s status=%s duration_ms=%.1f resp_bytes=%s",
                method, _route_template(), status, duration_ms, resp_bytes,
            )
        return response
