# -*- coding: utf-8 -*-
"""routes.usage_routes — LLM 用量统计与费用估算（``/api/usage``）。

数据源是 ``llm_usage_log``（请求明细）与 ``llm_usage_daily``（日聚合）两张表，
由 ``core.usage_store`` 在每次对话请求收尾时写入。本模块**只读**，不做任何写入。

端点前缀：``/api/usage``

  统计查询
    GET /daily      日统计（默认近 30 天）
    GET /weekly     周统计（ISO 周，标签形如 2026-W45）
    GET /monthly    月统计（标签形如 2026-11）
    GET /custom     自定义时间窗（granularity=hour|day|week|month，走明细表）
    GET /summary    汇总 + Top 用户排行
    GET /requests   请求明细分页审计（status/endpoint/时间过滤）

  元信息
    GET /pricing    当前计费单价表（config/llm_config.json → pricing）

与 deepagent_plc 的差异
-----------------------
* **删除全部鉴权**：``_require_user`` / ``_is_admin`` / ``_resolve_target_user_id``
  三道关卡一并移除——本项目无用户体系，``user_id`` 只是可选过滤条件。
* **删除 ``GET /quota``**：无租户 ⇒ 无配额水位。
* 删除 ``sys.path`` 注入（本项目从项目根目录启动，包天然可导入）。

约定
----
* 所有 ``user_id`` 均为 NULL（匿名），查询返回的聚合行会归一为
  ``username="匿名用户"`` + ``is_anonymous=true``。
* 费用是**查询时点估算**：按 ``config/llm_config.json`` 的当前单价计算，
  改价后历史账单会随之变化（不做价格快照）。
* pymysql 是同步驱动，所有查询经 ``asyncio.to_thread`` 走线程池，不阻塞事件循环。
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query

from core.usage_store import (
    ANONYMOUS_USER_ID,
    query_custom,
    query_daily,
    query_monthly,
    query_requests,
    query_summary,
    query_weekly,
)
from core.usage_tracker import calculate_cost, load_pricing

logger = logging.getLogger("changcheng_agent")

router = APIRouter(prefix="/api/usage", tags=["用量统计与计费"])

# 单次查询允许的最大时间跨度（天）
_MAX_SPAN_DAYS = 366 * 2


# ============================================================
# 参数与结果处理
# ============================================================

def _parse_date(value: str, field: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{field} 格式应为 YYYY-MM-DD")


def _parse_datetime(value: str, field: str) -> datetime:
    # ISO 的 T 分隔符也接受，方便前端直接传 new Date().toISOString() 的截断形式
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    raise HTTPException(
        status_code=400,
        detail=f"{field} 格式应为 YYYY-MM-DD[ HH:MM:SS]（日期与时间用空格或 T 分隔）",
    )


def _validate_date_range(start: date, end: date, max_days: int = _MAX_SPAN_DAYS) -> None:
    if start > end:
        raise HTTPException(status_code=400, detail="start_date 不能晚于 end_date")
    if (end - start).days > max_days:
        raise HTTPException(status_code=400, detail=f"时间跨度不能超过 {max_days} 天")


def _default_range() -> tuple[date, date]:
    """默认统计窗口：近 30 天（含今日）。"""
    today = date.today()
    return today - timedelta(days=29), today


def _resolve_range(start_date: Optional[str], end_date: Optional[str],
                   default_days: int) -> tuple[date, date]:
    """按默认天数回推窗口，允许只给一端。"""
    today = date.today()
    start = _parse_date(start_date, "start_date") if start_date else today - timedelta(days=default_days - 1)
    end = _parse_date(end_date, "end_date") if end_date else today
    _validate_date_range(start, end)
    return start, end


def _attach_cost(row: dict[str, Any]) -> dict[str, Any]:
    """为聚合行追加费用估算（聚合行无 model 维度，使用默认单价）。"""
    row["cost"] = calculate_cost(
        row.get("prompt_tokens") or 0,
        row.get("completion_tokens") or 0,
        row.get("cache_hit_tokens") or 0,
    )
    return row


def _normalize_username(row: dict[str, Any]) -> dict[str, Any]:
    """匿名哨兵 user_id=0 展示为「匿名用户」。"""
    if row.get("user_id") == ANONYMOUS_USER_ID:
        row["username"] = "匿名用户"
        row["is_anonymous"] = True
    else:
        row["is_anonymous"] = False
    return row


def _decorate(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for r in rows:
        _normalize_username(r)
        _attach_cost(r)
    return rows


async def _run(func, /, *args, **kwargs):
    """pymysql 同步查询 → 线程池，避免阻塞事件循环。"""
    try:
        return await asyncio.to_thread(func, *args, **kwargs)
    except Exception as e:  # noqa: BLE001
        logger.exception("[usage] 查询失败 | func=%s error=%s",
                         getattr(func, "__name__", func), e)
        raise HTTPException(status_code=500, detail=f"用量查询失败: {e}")


# ============================================================
# 统计查询端点
# ============================================================

@router.get("/daily", summary="日用量统计（含费用估算）")
async def get_daily_usage(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
):
    start, end = _resolve_range(start_date, end_date, 30)
    rows = _decorate(await _run(query_daily, start, end, user_id=user_id))
    return {"success": True, "data": rows, "total": len(rows),
            "start_date": str(start), "end_date": str(end)}


@router.get("/weekly", summary="周用量统计（ISO 周）")
async def get_weekly_usage(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 8 周"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
):
    start, end = _resolve_range(start_date, end_date, 56)
    rows = _decorate(await _run(query_weekly, start, end, user_id=user_id))
    return {"success": True, "data": rows, "total": len(rows),
            "start_date": str(start), "end_date": str(end)}


@router.get("/monthly", summary="月用量统计")
async def get_monthly_usage(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 12 个月"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
):
    start, end = _resolve_range(start_date, end_date, 365)
    rows = _decorate(await _run(query_monthly, start, end, user_id=user_id))
    return {"success": True, "data": rows, "total": len(rows),
            "start_date": str(start), "end_date": str(end)}


@router.get("/custom", summary="自定义时间窗统计（hour/day/week/month 粒度，走明细表）")
async def get_custom_usage(
    start: str = Query(..., description="窗口起点 YYYY-MM-DD[ HH:MM:SS]"),
    end: str = Query(..., description="窗口终点 YYYY-MM-DD[ HH:MM:SS]"),
    granularity: str = Query("day", pattern="^(hour|day|week|month)$",
                             description="聚合粒度"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
):
    start_dt = _parse_datetime(start, "start")
    end_dt = _parse_datetime(end, "end")
    if start_dt >= end_dt:
        raise HTTPException(status_code=400, detail="start 必须早于 end")
    if end_dt - start_dt > timedelta(days=_MAX_SPAN_DAYS):
        raise HTTPException(status_code=400, detail=f"时间跨度不能超过 {_MAX_SPAN_DAYS} 天")
    rows = _decorate(await _run(query_custom, start_dt, end_dt,
                                granularity=granularity, user_id=user_id))
    return {"success": True, "data": rows, "total": len(rows),
            "start": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "end": end_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "granularity": granularity}


@router.get("/summary", summary="汇总统计与 Top 用户排行")
async def get_usage_summary(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    top: int = Query(10, ge=1, le=100, description="Top N 用户数"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
):
    start, end = _resolve_range(start_date, end_date, 30)
    result = await _run(query_summary, start, end, top=top, user_id=user_id)
    totals = result.get("totals") or {}
    _attach_cost(totals)
    for u in result.get("top_users") or []:
        _normalize_username(u)
        _attach_cost(u)
    return {"success": True, "data": result,
            "start_date": str(start), "end_date": str(end)}


@router.get("/requests", summary="请求明细分页审计")
async def get_usage_requests(
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
    endpoint: Optional[str] = Query(None, description="按入口过滤：/chat 或 /chat/stream"),
    status: Optional[str] = Query(None, pattern="^(ok|error)$", description="按状态过滤"),
    start: str = Query(None, description="开始时间 YYYY-MM-DD[ HH:MM:SS]"),
    end: str = Query(None, description="结束时间 YYYY-MM-DD[ HH:MM:SS]"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    start_dt = _parse_datetime(start, "start") if start else None
    end_dt = _parse_datetime(end, "end") if end else None
    if start_dt and end_dt and start_dt >= end_dt:
        raise HTTPException(status_code=400, detail="start 必须早于 end")
    result = await _run(
        query_requests,
        user_id=user_id, endpoint=endpoint, status=status,
        start_dt=start_dt, end_dt=end_dt, page=page, page_size=page_size,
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
    """返回 ``config/llm_config.json`` 的 pricing 节点（查询时估算用的单价）。

    单位：元 / 百万 token。改配置文件后无需重启（按 mtime 热重载）。
    """
    return {"success": True, "data": load_pricing()}
