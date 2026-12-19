#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM 用量统计与费用估算 — REST API 路由
=====================================
基于 `llm_usage_log`（请求明细）与 `llm_usage_daily`（日聚合）两张表，
提供按 用户/日期 维度的请求次数、Token 细分（prompt/completion/缓存命中）
与费用估算查询，并透出当前计费单价与租户配额水位。

端点前缀: /api/usage

  统计查询:
    GET /api/usage/daily      日统计（默认近 30 天）
    GET /api/usage/weekly     周统计（ISO 周，标签形如 2026-W35）
    GET /api/usage/monthly    月统计（标签形如 2026-08）
    GET /api/usage/custom     自定义时间窗（granularity=hour|day|week|month，走明细表）
    GET /api/usage/summary    汇总 + Top 用户排行
    GET /api/usage/requests   请求明细分页审计（status/endpoint/时间过滤）

  元信息:
    GET /api/usage/pricing    当前计费单价表（config/llm_config.json → pricing）
    GET /api/usage/quota      当前租户今日配额使用水位

鉴权: 需 Bearer JWT；admin 角色可查全部用户（可传 user_id 过滤），
非 admin 强制只查自己；未认证返回 401。

依赖:
  - core/usage_store.py   统计查询（pymysql 同步，路由内以 asyncio.to_thread 包装）
  - core/usage_tracker.py 计费单价加载与费用计算
  - core/quota_manager.py 租户配额水位
  - auth/jwt_handler.py   JWT 解析
"""
from __future__ import annotations

import asyncio
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/usage", tags=["用量统计与计费"])

# ── 依赖路径注入（与其他 routes 模块保持一致） ──
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from auth.jwt_handler import get_user_from_token  # noqa: E402
from core.usage_tracker import calculate_cost, load_pricing  # noqa: E402
from core.usage_store import (  # noqa: E402
    ANONYMOUS_USER_ID,
    query_custom,
    query_daily,
    query_monthly,
    query_requests,
    query_summary,
    query_weekly,
)

try:  # 配额管理器为可选依赖（core/__init__ 聚合导出）
    from core import get_quota_manager  # noqa: E402
except Exception:  # pragma: no cover
    get_quota_manager = None  # type: ignore[assignment]


# ============================================================
# 鉴权辅助
# ============================================================

def _require_user(request: Request) -> dict[str, Any]:
    """解析 Bearer JWT；失败抛 401。返回 user_info 字典。"""
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="未提供有效的 Bearer Token")
    user_info = get_user_from_token(auth[7:])
    if not user_info:
        raise HTTPException(status_code=401, detail="Token 无效或已过期")
    return user_info


def _is_admin(user_info: dict[str, Any]) -> bool:
    """admin 角色（JWT role 字段）可查看全部用户数据。"""
    return str(user_info.get("role", "")).lower() == "admin"


def _resolve_target_user_id(
    user_info: dict[str, Any],
    requested: Optional[int],
) -> Optional[int]:
    """权限收敛：非 admin 只能查自己。"""
    if _is_admin(user_info):
        return requested  # admin 可选查看任意用户；None=全部
    return int(user_info["user_id"])


def _validate_date_range(start: date, end: date, max_days: int = 366 * 2) -> None:
    if start > end:
        raise HTTPException(status_code=400, detail="start_date 不能晚于 end_date")
    if (end - start).days > max_days:
        raise HTTPException(status_code=400, detail=f"时间跨度不能超过 {max_days} 天")


def _default_range() -> tuple[date, date]:
    """默认统计窗口：近 30 天（含今日）。"""
    today = date.today()
    return today - timedelta(days=29), today


def _parse_date(value: str, field: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{field} 格式应为 YYYY-MM-DD")


def _parse_datetime(value: str, field: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    raise HTTPException(status_code=400, detail=f"{field} 格式应为 YYYY-MM-DD[ HH:MM:SS]")


def _attach_cost(row: dict[str, Any]) -> dict[str, Any]:
    """为聚合行追加费用估算（聚合行无 model 维度，使用默认单价）。"""
    cost = calculate_cost(
        row.get("prompt_tokens") or 0,
        row.get("completion_tokens") or 0,
        row.get("cache_hit_tokens") or 0,
    )
    row["cost"] = cost
    return row


def _normalize_username(row: dict[str, Any]) -> dict[str, Any]:
    """匿名哨兵 user_id=0 展示为「匿名用户」。"""
    if row.get("user_id") == ANONYMOUS_USER_ID:
        row["username"] = "匿名用户"
        row["is_anonymous"] = True
    else:
        row["is_anonymous"] = False
    return row


async def _run(func, /, *args, **kwargs):
    """pymysql 同步查询 → 线程池，避免阻塞事件循环。"""
    try:
        return await asyncio.to_thread(func, *args, **kwargs)
    except Exception as e:  # noqa: BLE001
        logger.exception("[usage_routes] 查询失败 | func=%s error=%s", getattr(func, "__name__", func), e)
        raise HTTPException(status_code=500, detail=f"用量查询失败: {e}")


# ============================================================
# 统计查询端点
# ============================================================

@router.get("/daily", summary="日用量统计（含费用估算）")
async def get_daily_usage(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用；非 admin 自动限定为自己）"),
):
    user_info = _require_user(request)
    start = _parse_date(start_date, "start_date") if start_date else None
    end = _parse_date(end_date, "end_date") if end_date else None
    start, end = _default_range() if not (start or end) else (start or end - timedelta(days=29), end or date.today())
    _validate_date_range(start, end)
    rows = await _run(query_daily, start, end, user_id=_resolve_target_user_id(user_info, user_id))
    for r in rows:
        _normalize_username(r)
        _attach_cost(r)
    return {"success": True, "data": rows, "total": len(rows),
            "start_date": str(start), "end_date": str(end)}


@router.get("/weekly", summary="周用量统计（ISO 周）")
async def get_weekly_usage(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 8 周"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用）"),
):
    user_info = _require_user(request)
    today = date.today()
    start = _parse_date(start_date, "start_date") if start_date else today - timedelta(days=55)
    end = _parse_date(end_date, "end_date") if end_date else today
    _validate_date_range(start, end)
    rows = await _run(query_weekly, start, end, user_id=_resolve_target_user_id(user_info, user_id))
    for r in rows:
        _normalize_username(r)
        _attach_cost(r)
    return {"success": True, "data": rows, "total": len(rows),
            "start_date": str(start), "end_date": str(end)}


@router.get("/monthly", summary="月用量统计")
async def get_monthly_usage(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 12 个月"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用）"),
):
    user_info = _require_user(request)
    today = date.today()
    start = _parse_date(start_date, "start_date") if start_date else today - timedelta(days=364)
    end = _parse_date(end_date, "end_date") if end_date else today
    _validate_date_range(start, end)
    rows = await _run(query_monthly, start, end, user_id=_resolve_target_user_id(user_info, user_id))
    for r in rows:
        _normalize_username(r)
        _attach_cost(r)
    return {"success": True, "data": rows, "total": len(rows),
            "start_date": str(start), "end_date": str(end)}


@router.get("/custom", summary="自定义时间窗统计（hour/day/week/month 粒度，走明细表）")
async def get_custom_usage(
    request: Request,
    start: str = Query(..., description="窗口起点 YYYY-MM-DD[ HH:MM:SS]"),
    end: str = Query(..., description="窗口终点 YYYY-MM-DD[ HH:MM:SS]"),
    granularity: str = Query("day", pattern="^(hour|day|week|month)$", description="聚合粒度"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用）"),
):
    user_info = _require_user(request)
    start_dt = _parse_datetime(start, "start")
    end_dt = _parse_datetime(end, "end")
    if start_dt >= end_dt:
        raise HTTPException(status_code=400, detail="start 必须早于 end")
    if end_dt - start_dt > timedelta(days=366 * 2):
        raise HTTPException(status_code=400, detail="时间跨度不能超过 2 年")
    rows = await _run(
        query_custom, start_dt, end_dt, granularity=granularity,
        user_id=_resolve_target_user_id(user_info, user_id),
    )
    for r in rows:
        _normalize_username(r)
        _attach_cost(r)
    return {"success": True, "data": rows, "total": len(rows),
            "start": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "end": end_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "granularity": granularity}


@router.get("/summary", summary="汇总统计与 Top 用户排行")
async def get_usage_summary(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    top: int = Query(10, ge=1, le=100, description="Top N 用户数"),
):
    user_info = _require_user(request)
    start, end = _default_range()
    if start_date:
        start = _parse_date(start_date, "start_date")
    if end_date:
        end = _parse_date(end_date, "end_date")
    _validate_date_range(start, end)
    # summary 面向 admin/运营；非 admin 也允许查看自己范围内的汇总
    target = None if _is_admin(user_info) else int(user_info["user_id"])
    result = await _run(query_summary, start, end, top=top, user_id=target)
    totals = result.get("totals") or {}
    _attach_cost(totals)
    for u in result.get("top_users") or []:
        _attach_cost(u)
    return {"success": True, "data": result,
            "start_date": str(start), "end_date": str(end)}


@router.get("/requests", summary="请求明细分页审计")
async def get_usage_requests(
    request: Request,
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用）"),
    endpoint: Optional[str] = Query(None, description="按入口过滤：/chat、/chat/stream、/api/approve、/recommended_questions"),
    status: Optional[str] = Query(None, pattern="^(ok|error)$", description="按状态过滤"),
    start: str = Query(None, description="开始时间 YYYY-MM-DD[ HH:MM:SS]"),
    end: str = Query(None, description="结束时间 YYYY-MM-DD[ HH:MM:SS]"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    user_info = _require_user(request)
    start_dt = _parse_datetime(start, "start") if start else None
    end_dt = _parse_datetime(end, "end") if end else None
    if start_dt and end_dt and start_dt >= end_dt:
        raise HTTPException(status_code=400, detail="start 必须早于 end")
    result = await _run(
        query_requests,
        user_id=_resolve_target_user_id(user_info, user_id),
        endpoint=endpoint,
        status=status,
        start_dt=start_dt,
        end_dt=end_dt,
        page=page,
        page_size=page_size,
    )
    rows = result.get("data") or []
    total = int(result.get("total") or 0)
    for r in rows:
        _normalize_username(r)
        # 明细行带 model，按实际模型单价估算
        r["cost"] = calculate_cost(
            r.get("prompt_tokens") or 0,
            r.get("completion_tokens") or 0,
            r.get("cache_hit_tokens") or 0,
            model=r.get("model"),
        )
    total_pages = (total + page_size - 1) // page_size
    return {"success": True, "data": rows, "total": total,
            "page": page, "page_size": page_size, "total_pages": total_pages}


# ============================================================
# 元信息端点
# ============================================================

@router.get("/pricing", summary="当前计费单价表")
async def get_pricing():
    """返回 config/llm_config.json → pricing 节点（查询时估算用的单价）。"""
    return {"success": True, "data": load_pricing()}


@router.get("/quota", summary="当前租户今日配额水位")
async def get_tenant_quota(request: Request):
    user_info = _require_user(request)
    if get_quota_manager is None:
        return {"success": True, "data": None, "message": "配额管理器未启用"}
    tenant_id = user_info.get("tenant_id") or "default"
    try:
        manager = get_quota_manager()
        usage = manager.get_usage(tenant_id)
        limits = manager.get_limits(tenant_id)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"配额查询失败: {e}")

    def _pct(cur: int, lim: int) -> float:
        return round(cur / lim * 100, 2) if lim else 0.0

    data = {
        "tenant_id": tenant_id,
        "usage": {
            "daily_api_calls": usage.daily_api_calls,
            "daily_tokens": usage.daily_tokens,
        },
        "limits": {
            "max_daily_api_calls": limits.max_daily_api_calls,
            "max_daily_tokens": limits.max_daily_tokens,
        },
        "remaining": {
            "daily_api_calls": max(0, limits.max_daily_api_calls - usage.daily_api_calls),
            "daily_tokens": max(0, limits.max_daily_tokens - usage.daily_tokens),
        },
        "usage_percent": {
            "daily_api_calls": _pct(usage.daily_api_calls, limits.max_daily_api_calls),
            "daily_tokens": _pct(usage.daily_tokens, limits.max_daily_tokens),
        },
    }
    return {"success": True, "data": data}
