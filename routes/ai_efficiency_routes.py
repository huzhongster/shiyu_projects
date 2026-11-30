# -*- coding: utf-8 -*-
"""routes.ai_efficiency_routes — AI 人效价值分析（``/api/ai-efficiency``）。

把「AI 协作的实际耗时」折算为「等效节省的人工工时与价值」，按
分析类型（intent）/ 技能（skill）/ 来源（source）/ 用户 / 日期提供查询。

端点前缀：``/api/ai-efficiency``

  统计查询
    GET /summary                  区间人效总量（含有效平均折算系数）
    GET /overview                 一次返回 summary + by_intent + by_skill
    GET /timeline                 人效趋势（granularity=day|week|month）
    GET /by-intent                按分析类型下钻
    GET /by-skill                 按技能下钻
    GET /by-source                按来源下钻（conversation/tool/skill/report）
    GET /by-user                  Top 用户排行

  明细与溯源
    GET /records                  人效明细分页审计
    GET /conversation/{thread_id} 按会话线程汇总（供历史记录关联人效数据）

  元信息
    GET /config                   当前人效核算配置（系数/单价/公式，热更新）

口径说明（重要）
----------------
* 等效节省工时 = AI 实际耗时(小时) × 折算系数；节省价值 = 等效节省工时 × 工时单价。
* 系数与单价来自 ``config/ai_efficiency_config.json``，改后热生效，**历史数据不回溯**。
* **去重**：``aggregation.dedupe_tool_under_conversation=true`` 时，
  ``conversation``/``report`` 记为主记录计入总量，其内部技能调用只作
  ``/by-skill`` 维度下钻，**不可与 ``/summary`` 相加**（避免同一份工时被计两次）。

与 deepagent_plc 的差异
-----------------------
* **删除全部鉴权**：``_require_user`` / ``_is_admin`` / ``_resolve_target_user_id``
  一并移除；``/by-user`` 的 403 管理员闸门也移除——本项目无用户体系，
  ``user_id`` 仅作可选过滤条件。
* 删除 ``sys.path`` 注入（本项目从项目根目录启动，包天然可导入）。
* ``/config`` 全量透出核算配置（源项目对非 admin 隐藏系数，本项目无此顾虑）。

依赖
----
* ``ai_efficiency.repo`` —— 统计查询（pymysql 同步，经 ``asyncio.to_thread`` 包装）
* ``core.ai_efficiency`` —— 系数/单价加载与配置描述
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query

from ai_efficiency.repo import (
    ANONYMOUS_USER_ID,
    query_by_dimension,
    query_by_user,
    query_conversation_efficiency,
    query_records,
    query_summary,
    query_timeline,
)
from core.ai_efficiency import (
    describe_config,
    get_aggregation_dedupe,
    is_enabled,
)

logger = logging.getLogger("changcheng_agent")

router = APIRouter(prefix="/api/ai-efficiency", tags=["AI 人效价值分析"])

_MAX_SPAN_DAYS = 366 * 3


# ============================================================
# 参数与结果处理
# ============================================================

def _parse_date(value: str, field: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{field} 格式应为 YYYY-MM-DD")


def _resolve_range(
    start_date: Optional[str],
    end_date: Optional[str],
    default_days: int = 30,
) -> tuple[date, date]:
    """解析区间；未给任一值时回落到「含今日的近 N 天」。"""
    start = _parse_date(start_date, "start_date") if start_date else None
    end = _parse_date(end_date, "end_date") if end_date else None
    if not (start or end):
        today = date.today()
        return today - timedelta(days=default_days - 1), today
    start = start or (end - timedelta(days=default_days - 1))
    end = end or date.today()
    if start > end:
        raise HTTPException(status_code=400, detail="start_date 不能晚于 end_date")
    if (end - start).days > _MAX_SPAN_DAYS:
        raise HTTPException(status_code=400, detail=f"时间跨度不能超过 {_MAX_SPAN_DAYS} 天")
    return start, end


def _normalize_user(row: dict[str, Any]) -> dict[str, Any]:
    """匿名哨兵 user_id=0 展示为「匿名用户」。"""
    if row.get("user_id") == ANONYMOUS_USER_ID:
        row["username"] = "匿名用户"
        row["is_anonymous"] = True
    else:
        row.setdefault("username", None)
        row["is_anonymous"] = False
    return row


async def _run(func, /, *args, **kwargs):
    """pymysql 同步查询 → 线程池，避免阻塞事件循环。"""
    try:
        return await asyncio.to_thread(func, *args, **kwargs)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("[efficiency] 查询失败 | func=%s error=%s",
                         getattr(func, "__name__", func), e)
        raise HTTPException(status_code=500, detail=f"人效数据查询失败: {e}")


def _response_payload(start: date, end: date) -> dict[str, Any]:
    """所有统计响应的公共头部（透出口径，便于前端展示免责说明）。"""
    return {
        "start_date": str(start),
        "end_date": str(end),
        "currency": (describe_config().get("currency") or "CNY"),
        "dedupe_tool_under_conversation": get_aggregation_dedupe(),
    }


# ============================================================
# 统计查询端点
# ============================================================

@router.get("/summary", summary="人效总量汇总（等效节省工时与价值）")
async def get_summary(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
):
    start, end = _resolve_range(start_date, end_date)
    summary = await _run(query_summary, start, end, user_id)
    return {"success": True, "data": summary, **_response_payload(start, end)}


@router.get("/overview", summary="人效总览（summary + 按分析类型 + 按技能，一次取全）")
async def get_overview(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
    top: int = Query(10, ge=1, le=100, description="各维度返回条数"),
):
    start, end = _resolve_range(start_date, end_date)
    summary = await _run(query_summary, start, end, user_id)
    by_intent = await _run(query_by_dimension, "intent", start, end, user_id, top)
    by_skill = await _run(query_by_dimension, "skill", start, end, user_id, top)
    return {
        "success": True,
        "data": {"summary": summary, "by_intent": by_intent, "by_skill": by_skill},
        **_response_payload(start, end),
    }


@router.get("/timeline", summary="人效趋势（day/week/month）")
async def get_timeline(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    granularity: str = Query("day", pattern="^(day|week|month)$", description="聚合粒度"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
):
    start, end = _resolve_range(start_date, end_date)
    rows = await _run(query_timeline, start, end, user_id, granularity)
    return {"success": True, "data": rows, "total": len(rows),
            "granularity": granularity, **_response_payload(start, end)}


@router.get("/by-intent", summary="按分析类型（intent）下钻")
async def get_by_intent(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
    limit: int = Query(50, ge=1, le=500, description="返回条数上限"),
):
    start, end = _resolve_range(start_date, end_date)
    rows = await _run(query_by_dimension, "intent", start, end, user_id, limit)
    return {"success": True, "data": rows, "total": len(rows),
            **_response_payload(start, end)}


@router.get("/by-skill", summary="按技能下钻（技能人效排行）")
async def get_by_skill(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
    limit: int = Query(50, ge=1, le=500, description="返回条数上限"),
):
    start, end = _resolve_range(start_date, end_date)
    rows = await _run(query_by_dimension, "skill", start, end, user_id, limit)
    return {
        "success": True, "data": rows, "total": len(rows),
        "note": "skill 维度为全部技能调用明细，独立于总量口径；当去重开启时不可与 /summary 相加",
        **_response_payload(start, end),
    }


@router.get("/by-source", summary="按来源下钻（conversation/tool/skill/report）")
async def get_by_source(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
    limit: int = Query(50, ge=1, le=500, description="返回条数上限"),
):
    start, end = _resolve_range(start_date, end_date)
    rows = await _run(query_by_dimension, "source", start, end, user_id, limit)
    return {"success": True, "data": rows, "total": len(rows),
            **_response_payload(start, end)}


@router.get("/by-user", summary="Top 用户人效排行")
async def get_by_user(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    limit: int = Query(50, ge=1, le=500, description="返回条数上限"),
):
    start, end = _resolve_range(start_date, end_date)
    rows = await _run(query_by_user, start, end, limit)
    for r in rows:
        _normalize_user(r)
    return {"success": True, "data": rows, "total": len(rows),
            **_response_payload(start, end)}


# ============================================================
# 明细与溯源
# ============================================================

@router.get("/records", summary="人效明细分页审计")
async def get_records(
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD（含当天）"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD（含当天）"),
    user_id: Optional[int] = Query(None, description="按用户过滤（不传=全部）"),
    source_type: Optional[str] = Query(None, pattern="^(conversation|tool|skill|report)$",
                                       description="按来源过滤"),
    skill_name: Optional[str] = Query(None, description="按技能过滤"),
    intent: Optional[str] = Query(None, description="按分析类型过滤"),
    thread_id: Optional[str] = Query(None, description="按会话线程过滤"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=200, description="每页条数"),
    order_by: str = Query("created_at",
                          pattern="^(created_at|saved_hours|saved_value|ai_elapsed_ms|id)$"),
    order_desc: bool = Query(True, description="是否倒序"),
):
    start = _parse_date(start_date, "start_date") if start_date else None
    end = _parse_date(end_date, "end_date") if end_date else None
    if start and end and start > end:
        raise HTTPException(status_code=400, detail="start_date 不能晚于 end_date")

    items, total = await _run(
        query_records,
        start=start, end=end, user_id=user_id,
        source_type=source_type, skill_name=skill_name, intent=intent,
        thread_id=thread_id, page=page, page_size=page_size,
        order_by=order_by, order_desc=order_desc,
    )
    return {"success": True, "items": items, "data": items, "total": total,
            "page": page, "page_size": page_size,
            "pages": (total + page_size - 1) // page_size}


@router.get("/conversation/{thread_id}", summary="按会话线程汇总人效（供历史记录关联）")
async def get_conversation_efficiency(thread_id: str):
    if not thread_id or not thread_id.strip():
        raise HTTPException(status_code=400, detail="thread_id 不能为空")
    data = await _run(query_conversation_efficiency, thread_id.strip(), None)
    return {"success": True, "data": data}


# ============================================================
# 元信息
# ============================================================

@router.get("/config", summary="当前人效核算配置（系数/单价/公式）")
async def get_config():
    """透出当前生效的人效核算配置，供前端展示口径说明。

    未启用时只返回 ``enabled=false`` 与提示，不返回具体系数。
    """
    if not is_enabled():
        return {"success": True, "enabled": False,
                "data": {"enabled": False, "message": "人效价值分析当前未启用"}}
    return {"success": True, "enabled": True, "data": describe_config()}
