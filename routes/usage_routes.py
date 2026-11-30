# -*- coding: utf-8 -*-
"""``/api/usage/*`` —— Agent 用量统计（对齐长城命名的 7 个只读接口）。

## 契约

**与华翔 ``/api/v1`` 那套 ``{code,data,message}`` 不同**，这组接口照长城原样回
``{"success": true, "data": ...}`` —— 前端页面代码从长城整段搬过来，
少一层适配就少一类字段名错位。

错误响应仍走华翔全局处理器（``{code,message,data:null,error:{...}}``），
前端 ``pickError`` 两套都能读。

## 时间

默认窗口 30 天（``/weekly`` 56 天、``/monthly`` 365 天），单次最多 732 天。
日期一律 ``YYYY-MM-DD``，两端都含。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from core import datewin
from core.api_errors import ApiError, ErrorCode
from services import usage_analytics, usage_pricing

router = APIRouter(prefix="/api/usage", tags=["usage-v2"])

#: 用量侧的最大跨度（两年），比人效侧紧 —— 明细页一次最多也就看这么久。
MAX_SPAN_DAYS = 732

_START = Query(None, description="开始日期 YYYY-MM-DD（含）")
_END = Query(None, description="结束日期 YYYY-MM-DD（含）")


def _range(
    start_date: str | None,
    end_date: str | None,
    default_days: int,
):
    try:
        return datewin.resolve_range(
            start_date, end_date, default_days, max_span=MAX_SPAN_DAYS
        )
    except datewin.DateRangeError as exc:
        raise ApiError(ErrorCode.BAD_TIME_RANGE, str(exc)) from exc


def _bucket_payload(start_date: str | None, end_date: str | None, default_days: int, granularity: str):
    start, end = _range(start_date, end_date, default_days)
    points = usage_analytics.buckets(start, end, granularity)
    return {
        "success": True,
        "data": points,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "granularity": granularity,
        "currency": usage_pricing.load_pricing()["currency"],
        "pricing_configured": usage_pricing.load_pricing()["configured"],
    }


@router.get("/summary", summary="用量总览（请求数/Token/费用）")
def usage_summary(
    start_date: str | None = _START,
    end_date: str | None = _END,
) -> dict[str, Any]:
    start, end = _range(start_date, end_date, usage_analytics.DEFAULT_DAYS["daily"])
    return {
        "success": True,
        "data": usage_analytics.summary(start, end),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }


@router.get("/daily", summary="按天用量（默认近 30 天）")
def usage_daily(
    start_date: str | None = _START,
    end_date: str | None = _END,
) -> dict[str, Any]:
    return _bucket_payload(start_date, end_date, usage_analytics.DEFAULT_DAYS["daily"], "day")


@router.get("/weekly", summary="按周用量（默认近 56 天）")
def usage_weekly(
    start_date: str | None = _START,
    end_date: str | None = _END,
) -> dict[str, Any]:
    return _bucket_payload(start_date, end_date, usage_analytics.DEFAULT_DAYS["weekly"], "week")


@router.get("/monthly", summary="按月用量（默认近 365 天）")
def usage_monthly(
    start_date: str | None = _START,
    end_date: str | None = _END,
) -> dict[str, Any]:
    return _bucket_payload(start_date, end_date, usage_analytics.DEFAULT_DAYS["monthly"], "month")


@router.get("/custom", summary="自定义粒度用量（day/week/month）")
def usage_custom(
    start_date: str | None = _START,
    end_date: str | None = _END,
    granularity: str = Query("day", description="day / week / month"),
) -> dict[str, Any]:
    label = granularity if granularity in usage_analytics.GRANULARITIES else "day"
    return _bucket_payload(start_date, end_date, usage_analytics.DEFAULT_DAYS["custom"], label)


@router.get("/requests", summary="请求审计（新→旧，可分页）")
def usage_requests(
    start_date: str | None = _START,
    end_date: str | None = _END,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200, description="20 / 50 / 100 / 200"),
    kind: str = Query("", description="入口，如 chat / chat_sync"),
    status: str = Query("", description="ok / failed"),
    keyword: str = Query("", max_length=80, description="模型 / 线程 / 请求 id / 错误模糊匹配"),
) -> dict[str, Any]:
    start, end = _range(start_date, end_date, usage_analytics.DEFAULT_DAYS["requests"])
    payload = usage_analytics.requests(
        start, end, page=page, page_size=page_size, kind=kind, status=status, keyword=keyword
    )
    total = payload["total"]
    pages = (total + payload["page_size"] - 1) // payload["page_size"] if payload["page_size"] else 0
    return {
        "success": True,
        "data": payload["items"],
        "total": total,
        "page": payload["page"],
        "page_size": payload["page_size"],
        "pages": pages,
        "entrypoints": usage_analytics.entrypoints(),
        "pricing_configured": usage_pricing.load_pricing()["configured"],
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "currency": usage_pricing.load_pricing()["currency"],
    }


@router.get("/pricing", summary="计费规则与模型单价")
def usage_pricing_table() -> dict[str, Any]:
    return {"success": True, "data": usage_pricing.pricing_table()}


__all__ = ["router", "MAX_SPAN_DAYS"]
