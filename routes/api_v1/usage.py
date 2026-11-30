# -*- coding: utf-8 -*-
"""``/api/v1/usage`` + ``/api/v1/efficiency`` —— 用量与 AI 人效台账。

数据来自本地 sqlite（``data/store/service.sqlite3`` 的 ``usage_events``），
由 ``routes/chat_routes.py`` 在每次对话结束时写入。**MES 库一行不写。**

* ``/usage/*`` 只报事实：多少次请求、多少 token、多久、成本（单价没配就不报）
* ``/efficiency/*`` 在此之上套一层**估算口径**，响应里必定带 ``assumptions``
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from services import efficiency_service, usage_store

from .envelope import ok, ok_page

router = APIRouter(prefix="/usage", tags=["usage"])
efficiency_router = APIRouter(prefix="/efficiency", tags=["efficiency"])


# ── 用量 ──────────────────────────────────────────────────────
@router.get("/summary", summary="用量总览（默认近 30 天）")
def usage_summary(
    days: int = Query(30, ge=0, le=3650, description="0 表示不限时间"),
    thread_id: str = Query("", max_length=80),
) -> dict[str, Any]:
    return ok(usage_store.summary(days=days, thread_id=thread_id))


@router.get("/trend", summary="用量趋势（day/week/month/hour）")
def usage_trend(
    granularity: str = Query("day", max_length=10),
    days: int = Query(30, ge=0, le=3650),
    thread_id: str = Query("", max_length=80),
    kind: str = Query("", max_length=20),
) -> dict[str, Any]:
    payload = usage_store.trend(
        granularity=granularity, days=days, thread_id=thread_id, kind=kind
    )
    return ok(payload["points"], total=payload["count"], granularity=payload["granularity"],
              days=payload["days"], thread_id=payload["thread_id"])


@router.get("/requests", summary="用量明细（新→旧，可分页）")
def usage_requests(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    thread_id: str = Query("", max_length=80),
    ok_only: bool = Query(False, description="只看成功"),
    failed_only: bool = Query(False, description="只看失败"),
    days: int = Query(0, ge=0, le=3650),
) -> dict[str, Any]:
    flag = True if ok_only else (False if failed_only else None)
    payload = usage_store.requests(
        limit=limit, offset=offset, thread_id=thread_id, ok=flag, days=days
    )
    return ok_page(payload["items"], total=payload["total"], page=offset // limit + 1, size=limit)


@router.get("/pricing", summary="单价表（没配就只报用量）")
def usage_pricing() -> dict[str, Any]:
    return ok(usage_store.pricing())


@router.get("/cost", summary="按模型估算成本（未配单价时 cost 为 null）")
def usage_cost(days: int = Query(30, ge=0, le=3650)) -> dict[str, Any]:
    return ok(usage_store.cost_summary(days=days))


@router.post("/purge", summary="清理老用量记录（默认 dry_run）")
def usage_purge(
    days: int = Query(180, ge=1, le=3650),
    dry_run: bool = Query(True),
) -> dict[str, Any]:
    return ok(usage_store.purge(days=days, dry_run=dry_run))


# ── 人效 ──────────────────────────────────────────────────────
@efficiency_router.get("/summary", summary="AI 人效总览（含换算假设）")
def efficiency_summary(days: int = Query(30, ge=1, le=3650)) -> dict[str, Any]:
    return ok(efficiency_service.summary(days=days))


@efficiency_router.get("/threads", summary="按会话的人效分布")
def efficiency_threads(
    days: int = Query(30, ge=1, le=3650),
    limit: int = Query(20, ge=1, le=200),
) -> dict[str, Any]:
    payload = efficiency_service.threads(days=days, limit=limit)
    return ok_page(payload["items"], total=payload["count"], size=limit,
                   days=days, currency=payload["currency"],
                   assumptions=payload["assumptions"])


@efficiency_router.get("/hourly", summary="24 小时使用分布（看班次）")
def efficiency_hourly(days: int = Query(30, ge=1, le=3650)) -> dict[str, Any]:
    return ok(efficiency_service.hourly(days=days))


__all__ = ["router", "efficiency_router"]
