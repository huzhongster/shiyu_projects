# -*- coding: utf-8 -*-
"""routes.api_v1.audit_routes —— 安全审计日志查询与完整性校验（仅 auditor）。"""
from __future__ import annotations

import re

from fastapi import APIRouter, Query, Request

from core import audit_log
from core.api_errors import bad_param
from core.permissions import require_permission
from routes.api_v1.envelope import Timer, new_trace_id, ok

router = APIRouter(prefix="/audit", tags=["v1 · audit"])


def _day(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value).strip().replace("-", "")
    if not re.fullmatch(r"\d{8}", text):
        raise bad_param("日期格式应为 YYYYMMDD 或 YYYY-MM-DD")
    return text


def _actor_uid(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    return str(user.get("userUid") or user.get("id") or "")


@router.get("/logs", summary="查询防篡改安全审计日志")
def query_logs(
    request: Request,
    start: str | None = Query(None, description="起始 UTC 日期 YYYY-MM-DD"),
    end: str | None = Query(None, description="结束 UTC 日期 YYYY-MM-DD"),
    event: str | None = Query(None, max_length=96),
    outcome: str | None = Query(None, max_length=16),
    actor: str | None = Query(None, max_length=128),
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
):
    require_permission(request, "logs:read")
    with Timer() as t:
        data = audit_log.query(
            start_day=_day(start), end_day=_day(end), event=event,
            outcome=outcome, actor=actor, page=page, page_size=page_size,
        )
        audit_log.emit(
            "logs.viewed", "success", actor=_actor_uid(request),
            request_id=getattr(request.state, "trace_id", None),
            route="GET /api/v1/audit/logs",
            details={"page": page, "count": len(data.get("items") or [])},
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/verify", summary="校验审计日志 HMAC 哈希链与锚点")
def verify_logs(
    request: Request,
    start: str | None = Query(None),
    end: str | None = Query(None),
):
    require_permission(request, "logs:verify")
    with Timer() as t:
        result = audit_log.verify(start_day=_day(start), end_day=_day(end))
        audit_log.emit(
            "logs.verified",
            "success" if result.get("valid") else "failure",
            actor=_actor_uid(request),
            route="GET /api/v1/audit/verify",
            reason="chain_ok" if result.get("valid") else "chain_invalid",
            details={"count": int(result.get("records") or 0)},
        )
    return ok(result, query_ms=t.ms, trace_id=new_trace_id())
