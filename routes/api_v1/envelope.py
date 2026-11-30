# -*- coding: utf-8 -*-
"""``/api/v1`` 统一响应信封与异常处理。

信封形状（前端与 pytest 都依赖，别在路由里手写）::

    {"code": 0, "message": "ok", "data": ..., "meta": {...}}
    {"code": 40001, "message": "...", "data": null, "error": {...}}

``code == 0`` 时一定有 ``data``；失败时 ``data`` 恒为 ``None``。
"""
from __future__ import annotations

import logging
from typing import Any, Iterable

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.api_errors import ApiError, ErrorCode, code_for_http_status
from core.logging_setup import request_id_of

LOGGER = logging.getLogger("mes.api")

__all__ = [
    "ok",
    "ok_page",
    "fail",
    "register_error_handlers",
    "REQUIRED_ENDPOINTS",
]

#: 契约测试会逐条打这些路径，新增路由时同步登记。
REQUIRED_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/v1/meta"),
    ("GET", "/api/v1/tools"),
    ("GET", "/api/v1/tools/{name}"),
    ("POST", "/api/v1/tools/{name}"),
    ("GET", "/api/v1/skills"),
    ("POST", "/api/v1/skills/{name}/run"),
    ("GET", "/api/v1/subagents"),
    # ── 平台总览看板 ──────────────────────────────────────────────────
    ("GET", "/api/v1/dashboard/overview"),
    # ── 产线实时快照 ──────────────────────────────────────────────────
    ("GET", "/api/v1/live/snapshot"),
    ("GET", "/api/v1/live/stations/{code}"),
    # ── 生产计划达成 ──────────────────────────────────────────────
    ("GET", "/api/v1/plan/board"),
    ("GET", "/api/v1/plan/orders"),
    ("GET", "/api/v1/plan/caliber"),
    # ── 停机智能分析 + 改善建议 ──────────────────────────────────────
    ("GET", "/api/v1/downtime/board"),
    ("GET", "/api/v1/downtime/events"),
    ("GET", "/api/v1/downtime/advice"),
    ("GET", "/api/v1/downtime/advice/history"),
    ("POST", "/api/v1/downtime/advice/{advice_id}/status"),
    ("POST", "/api/v1/downtime/advice/{advice_id}/review"),
    # ── 结构化取数 / 追溯 / 质量（阶段 A）──────────────────────────────
    ("GET", "/api/v1/queries/oee"),
    ("GET", "/api/v1/queries/dashboard"),
    ("GET", "/api/v1/queries/integration"),
    ("POST", "/api/v1/trace/pack"),
    ("POST", "/api/v1/trace/module"),
    ("POST", "/api/v1/quality/fpy"),
    ("POST", "/api/v1/scaffold/entity"),
    ("POST", "/api/v1/ddl/impact"),
    ("POST", "/api/v1/ddl/migration"),
    # ── 结构化取数（阶段 A）────────────────────────────────────────────
    ("GET", "/api/v1/data/health"),
    ("POST", "/api/v1/data/query"),
    ("POST", "/api/v1/data/bundle"),
    ("POST", "/api/v1/data/profile"),
    ("GET", "/api/v1/data/sample/{table}"),
    ("POST", "/api/v1/data/export"),
    # ── CSV 导出批次（阶段 B）─────────────────────────────────
    ("POST", "/api/v1/exports"),
    ("GET", "/api/v1/exports"),
    ("GET", "/api/v1/exports/{batch}"),
    ("GET", "/api/v1/exports/{batch}/files/{filename}"),
    ("DELETE", "/api/v1/exports/{batch}"),
    # ── 表清单 JSON（质量中心选表用；字典/关系推断页面已下线）─────────────
    ("GET", "/api/v1/catalog/tables"),
    # ── 会话历史（阶段 C）─────────────────────────────────────────────
    ("GET", "/api/v1/conversations"),
    ("GET", "/api/v1/conversations/{thread_id}"),
    ("PUT", "/api/v1/conversations/{thread_id}"),
    ("GET", "/api/v1/conversations/{thread_id}/stats"),
    ("GET", "/api/v1/conversations/{thread_id}/trace"),
    ("GET", "/api/v1/conversations/{thread_id}/export"),
    ("POST", "/api/v1/conversations/batch-delete"),
    ("DELETE", "/api/v1/conversations/{thread_id}"),
    # ── 附件与门户（阶段 C）───────────────────────────────────────────
    # upload 在缺少 python-multipart 的环境里返回 501，但**路径必须存在**
    ("POST", "/api/v1/portal/upload"),
    ("GET", "/api/v1/portal/limits"),
    ("GET", "/api/v1/portal/files"),
    ("GET", "/api/v1/portal/files/{thread_id}/{stored_name}"),
    ("DELETE", "/api/v1/portal/files/{thread_id}/{stored_name}"),
    ("POST", "/api/v1/portal/prune"),
    # ── 规范限 + 过程能力（阶段 D）────────────────────────────────────
    ("GET", "/api/v1/quality/specifications"),
    ("GET", "/api/v1/quality/specifications/coverage"),
    ("GET", "/api/v1/quality/specifications/history"),
    ("GET", "/api/v1/quality/specifications/{table}/{column}"),
    ("POST", "/api/v1/quality/specifications"),
    ("PUT", "/api/v1/quality/specifications/{table}/{column}"),
    ("DELETE", "/api/v1/quality/specifications/{table}/{column}"),
    ("POST", "/api/v1/quality/capability"),
    ("GET", "/api/v1/quality/capability/dashboard"),
    ("GET", "/api/v1/quality/capability/trend/{table}/{column}"),
    ("GET", "/api/v1/quality/spc/{table}/{column}"),
    ("POST", "/api/v1/quality/spc/{table}/{column}"),
    ("GET", "/api/v1/quality/spc/history/{table}/{column}"),
    ("GET", "/api/v1/quality/overview"),
    ("GET", "/api/v1/quality/ops/overview"),
    ("GET", "/api/v1/quality/ops/eol"),
    ("GET", "/api/v1/quality/ops/screw"),
    ("GET", "/api/v1/quality/ops/welding"),
    ("GET", "/api/v1/quality/ops/glue"),
    ("POST", "/api/v1/quality/snapshots/purge"),
    # ── 用量 + 人效（阶段 E）──────────────────────────────────────
    ("GET", "/api/v1/usage/summary"),
    ("GET", "/api/v1/usage/trend"),
    ("GET", "/api/v1/usage/requests"),
    ("GET", "/api/v1/usage/pricing"),
    ("GET", "/api/v1/usage/cost"),
    ("POST", "/api/v1/usage/purge"),
    ("GET", "/api/v1/efficiency/summary"),
    ("GET", "/api/v1/efficiency/threads"),
    ("GET", "/api/v1/efficiency/hourly"),
    # ── 长城同名接口（阶段 F）：{success, data} 信封，前端整段复用 ──────
    ("GET", "/api/usage/summary"),
    ("GET", "/api/usage/daily"),
    ("GET", "/api/usage/weekly"),
    ("GET", "/api/usage/monthly"),
    ("GET", "/api/usage/custom"),
    ("GET", "/api/usage/requests"),
    ("GET", "/api/usage/pricing"),
    ("GET", "/api/ai-efficiency/summary"),
    ("GET", "/api/ai-efficiency/overview"),
    ("GET", "/api/ai-efficiency/timeline"),
    ("GET", "/api/ai-efficiency/by-intent"),
    ("GET", "/api/ai-efficiency/by-skill"),
    ("GET", "/api/ai-efficiency/by-source"),
    ("GET", "/api/ai-efficiency/by-user"),
    ("GET", "/api/ai-efficiency/records"),
    ("GET", "/api/ai-efficiency/conversation/{thread_id}"),
    ("GET", "/api/ai-efficiency/config"),
    # ── 例行化巡检中心（计划 / 台账 / 告警闭环 / 通知）──────────────────
    # 注意：/alarms/stats 与 /runs/latest 是静态段，注册顺序必须在 {id} 之前。
    ("GET", "/api/v1/inspect/overview"),
    ("GET", "/api/v1/inspect/scheduler"),
    ("GET", "/api/v1/inspect/plans"),
    ("GET", "/api/v1/inspect/plans/{task_id}"),
    ("PATCH", "/api/v1/inspect/plans/{task_id}"),
    ("POST", "/api/v1/inspect/plans/{task_id}/run"),
    ("POST", "/api/v1/inspect/run-all"),
    ("GET", "/api/v1/inspect/runs"),
    ("GET", "/api/v1/inspect/runs/latest"),
    ("GET", "/api/v1/inspect/runs/{run_id}"),
    ("GET", "/api/v1/inspect/alarms"),
    ("GET", "/api/v1/inspect/alarms/stats"),
    ("GET", "/api/v1/inspect/alarms/{alarm_id}"),
    ("GET", "/api/v1/inspect/alarms/{alarm_id}/actions"),
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/ack"),
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/mute"),
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/dispatch"),
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/close"),
    ("GET", "/api/v1/inspect/notify/channels"),
    ("POST", "/api/v1/inspect/notify/test"),
)


def ok(data: Any = None, *, message: str = "ok", **meta: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": int(ErrorCode.OK), "message": message, "data": data}
    if meta:
        payload["meta"] = meta
    return payload


def ok_page(
    items: Iterable[Any],
    *,
    total: int | None = None,
    page: int = 1,
    size: int | None = None,
    **meta: Any,
) -> dict[str, Any]:
    rows = list(items)
    size = size if size is not None else len(rows)
    return ok(
        rows,
        total=total if total is not None else len(rows),
        page=page,
        size=size,
        **meta,
    )


def fail(error: ApiError) -> dict[str, Any]:
    return error.to_payload()


def register_error_handlers(app: FastAPI) -> None:
    """把三类异常统一成信封：业务异常 / 参数校验 / 框架 HTTP 异常。"""

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:  # noqa: D401
        level = logging.ERROR if int(exc.http_status) >= 500 else logging.WARNING
        LOGGER.log(
            level,
            "API 异常 | rid=%s | %s %s -> %s | code=%s | %s | hint=%s",
            request_id_of(request),
            request.method,
            request.url.path,
            exc.http_status,
            exc.code,
            str(exc.message)[:300],
            str(exc.hint or "")[:200],
        )
        return JSONResponse(status_code=exc.http_status, content=exc.to_payload())

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        detail = exc.errors()
        LOGGER.warning(
            "参数校验失败 | rid=%s | %s %s | %s",
            request_id_of(request),
            request.method,
            request.url.path,
            str(detail)[:800],
        )
        return JSONResponse(
            status_code=422,
            content=ApiError(
                ErrorCode.BAD_PARAM,
                "请求参数校验失败",
                hint="检查查询参数/请求体类型",
                detail=detail,
                http_status=422,
            ).to_payload(),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = code_for_http_status(exc.status_code)
        level = logging.ERROR if int(exc.status_code) >= 500 else logging.WARNING
        LOGGER.log(
            level,
            "HTTP 异常 | rid=%s | %s %s -> %s | code=%s | %s",
            request_id_of(request),
            request.method,
            request.url.path,
            exc.status_code,
            code,
            str(exc.detail)[:300],
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=ApiError(code, str(exc.detail), http_status=exc.status_code).to_payload(),
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:  # noqa: D401
        LOGGER.exception(
            "未捕获异常 | rid=%s | %s %s | %s: %s",
            request_id_of(request),
            request.method,
            request.url.path,
            type(exc).__name__,
            str(exc)[:300],
        )
        return JSONResponse(
            status_code=500,
            content=ApiError(
                ErrorCode.INTERNAL,
                f"{type(exc).__name__}: {exc}",
                hint="详情见服务端日志",
                http_status=500,
            ).to_payload(),
        )
