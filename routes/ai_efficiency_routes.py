# -*- coding: utf-8 -*-
"""``/api/ai-efficiency/*`` —— AI 人效（对齐长城 10 个只读接口）。

## 口径（页面底部「口径说明」里也写着同一句话）

.. code-block:: text

    等效节省工时 = AI 实际耗时（小时） × 折算系数
    节省价值     = 等效节省工时 × 工时单价

## 与长城的差异（只有一处）

长城有用户体系（``by-user`` 会返回多人排行），华翔**没有登录**，
所以 ``/by-user`` 至多返回一行「匿名用户」，``is_anonymous`` 恒 ``true``。
其余字段名、默认窗口、分页语义全部照抄，前端页面可以整段复用。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Query

from ai_efficiency import models, repo
from core import ai_efficiency_config as config_module
from core import datewin
from core import intent as intent_module
from core.api_errors import ApiError, ErrorCode

router = APIRouter(prefix="/api/ai-efficiency", tags=["ai-efficiency"])

#: 人效侧最大跨度（约 3 年）—— 比用量侧宽，便于年度复盘。
MAX_SPAN_DAYS = 1098

#: 默认窗口天数（长城同值）。
DEFAULT_DAYS = 30

_START = Query(None, description="开始日期 YYYY-MM-DD（含）")
_END = Query(None, description="结束日期 YYYY-MM-DD（含）")

_DISCLAIMER = (
    "等效节省工时 = AI 实际耗时（小时）× 折算系数；"
    "节省价值 = 等效节省工时 × 工时单价。"
    "去重开启时，会话和报告作为主记录计入总量，其内部技能调用仅作下钻维度，不可与总量相加。"
)


def _range(start_date: str | None, end_date: str | None) -> tuple[date, date]:
    try:
        return datewin.resolve_range(start_date, end_date, DEFAULT_DAYS, max_span=MAX_SPAN_DAYS)
    except datewin.DateRangeError as exc:
        raise ApiError(ErrorCode.BAD_TIME_RANGE, str(exc)) from exc


def _meta(start: date, end: date) -> dict[str, Any]:
    return {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "days": (end - start).days + 1,
        "currency": repo.user_currency(),
        "disclaimer": _DISCLAIMER,
    }


def _dimension(dimension: str, start_date: str | None, end_date: str | None) -> dict[str, Any]:
    start, end = _range(start_date, end_date)
    return {
        "success": True,
        "data": repo.by_dimension(start, end, dimension),
        "dimension": dimension,
        **_meta(start, end),
    }


@router.get("/summary", summary="人效总览（KPI 五件套）")
def efficiency_summary(
    start_date: str | None = _START,
    end_date: str | None = _END,
) -> dict[str, Any]:
    start, end = _range(start_date, end_date)
    return {"success": True, "data": repo.totals(start, end), **_meta(start, end)}


@router.get("/overview", summary="人效概览（含启停状态与配置摘要）")
def efficiency_overview(
    start_date: str | None = _START,
    end_date: str | None = _END,
) -> dict[str, Any]:
    start, end = _range(start_date, end_date)
    config = config_module.load()
    bucket = repo.totals(start, end)
    return {
        "success": True,
        "data": {
            **bucket,
            "enabled": bool(config.get("enabled", True)),
            "event_total": repo.count(),
            "sources": repo.by_dimension(start, end, "source"),
        },
        **_meta(start, end),
    }


@router.get("/timeline", summary="人效趋势（day/week/month）")
def efficiency_timeline(
    start_date: str | None = _START,
    end_date: str | None = _END,
    granularity: str = Query("day", description="day / week / month"),
) -> dict[str, Any]:
    start, end = _range(start_date, end_date)
    label = granularity if granularity in {"day", "week", "month"} else "day"
    return {
        "success": True,
        "data": repo.timeline(start, end, label),
        "granularity": label,
        **_meta(start, end),
    }


@router.get("/by-intent", summary="按分析类型分布")
def efficiency_by_intent(
    start_date: str | None = _START,
    end_date: str | None = _END,
) -> dict[str, Any]:
    return _dimension("intent", start_date, end_date)


@router.get("/by-skill", summary="按技能分布")
def efficiency_by_skill(
    start_date: str | None = _START,
    end_date: str | None = _END,
) -> dict[str, Any]:
    return _dimension("skill", start_date, end_date)


@router.get("/by-source", summary="按来源构成")
def efficiency_by_source(
    start_date: str | None = _START,
    end_date: str | None = _END,
) -> dict[str, Any]:
    return _dimension("source", start_date, end_date)


@router.get("/by-user", summary="按用户排行（华翔无用户体系，仅匿名行）")
def efficiency_by_user(
    start_date: str | None = _START,
    end_date: str | None = _END,
) -> dict[str, Any]:
    start, end = _range(start_date, end_date)
    return {
        "success": True,
        "data": repo.by_user(start, end),
        "anonymous": True,
        **_meta(start, end),
    }


@router.get("/records", summary="人效明细（新→旧，可分页）")
def efficiency_records(
    start_date: str | None = _START,
    end_date: str | None = _END,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200, description="20 / 50 / 100 / 200"),
    order_by: str = Query("created_at", description="created_at / saved_hours / saved_value / ai_elapsed_ms / id"),
    order: str = Query("desc", description="asc / desc"),
    intent: str = Query("", max_length=64),
    skill: str = Query("", max_length=80),
    source_type: str = Query("", max_length=32),
    status: str = Query("", max_length=16),
    thread_id: str = Query("", max_length=80),
) -> dict[str, Any]:
    start, end = _range(start_date, end_date)
    payload = repo.records(
        start,
        end,
        page=page,
        page_size=page_size,
        order_by=order_by,
        order=order,
        intent=intent,
        skill=skill,
        source_type=source_type,
        status=status,
        thread_id=thread_id,
    )
    total = payload["total"]
    pages = (total + payload["page_size"] - 1) // payload["page_size"] if payload["page_size"] else 0
    return {
        "success": True,
        # 长城同时给 items 和 data —— 老页面读 items、新页面读 data，都别删
        "items": payload["items"],
        "data": payload["items"],
        "total": total,
        "page": payload["page"],
        "page_size": payload["page_size"],
        "pages": pages,
        **_meta(start, end),
    }


@router.get("/conversation/{thread_id}", summary="单个会话的人效溯源")
def efficiency_conversation(thread_id: str) -> dict[str, Any]:
    key = str(thread_id or "").strip()
    if not key:
        raise ApiError(ErrorCode.BAD_PARAM, "thread_id 不能为空")
    payload = repo.conversation(key)
    return {
        "success": True,
        "data": payload,
        "disclaimer": _DISCLAIMER,
    }


@router.get("/config", summary="当前生效的核算参数")
def efficiency_config() -> dict[str, Any]:
    config = config_module.load()
    multipliers = config.get("multipliers") or {}
    labor = config.get("labor_rate") or {}
    return {
        "success": True,
        "enabled": bool(config.get("enabled", True)),
        "data": {
            "enabled": bool(config.get("enabled", True)),
            "currency": config.get("currency"),
            "default_multiplier": multipliers.get("default", config.get("default_multiplier")),
            "min_elapsed_ms": config.get("min_elapsed_ms"),
            "max_saved_hours": config.get("max_saved_hours"),
            "default_hourly_rate": labor.get("default_hourly_rate"),
            "by_intent": multipliers.get("by_intent") or {},
            "by_skill": multipliers.get("by_skill") or {},
            "by_endpoint": multipliers.get("by_endpoint") or {},
            "intent_hourly_rates": labor.get("rates") or {},
            "skill_whitelist": config.get("skill_whitelist") or [],
            "skill_blacklist": config.get("skill_blacklist") or [],
            "aggregation": config.get("aggregation") or {},
            "intents": dict(intent_module.INTENT_LABELS),
            "disclaimer": _DISCLAIMER,
        },
    }


__all__ = ["router", "MAX_SPAN_DAYS", "DEFAULT_DAYS"]
