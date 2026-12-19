#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 人效价值分析 — REST API 路由
===============================
把「AI 协作实际耗时」折算为「等效节省的人工工时与价值」，按
用户 / 分析类型（intent）/ 技能（skill）/ 来源（source）/ 日期 提供查询。

端点前缀: /api/ai-efficiency

  统计查询:
    GET /api/ai-efficiency/summary                  区间人效总量（含有效平均折算系数）
    GET /api/ai-efficiency/overview                 一次性返回 summary + by_intent + by_skill
    GET /api/ai-efficiency/timeline                 人效趋势（granularity=day|week|month）
    GET /api/ai-efficiency/by-intent                按分析类型下钻
    GET /api/ai-efficiency/by-skill                 按技能下钻
    GET /api/ai-efficiency/by-source                按来源下钻（conversation/tool/skill/report）
    GET /api/ai-efficiency/by-user                  Top 用户排行（仅 admin）

  明细与溯源:
    GET /api/ai-efficiency/records                  人效明细分页审计
    GET /api/ai-efficiency/conversation/{thread_id} 按会话线程汇总（供历史分析记录关联人效数据）

  元信息:
    GET /api/ai-efficiency/config                   当前人效核算配置（系数/单价/公式，热更新）

鉴权: 需 Bearer JWT；admin 可查全部用户（可传 user_id 过滤），非 admin 强制只查自己。
      未认证返回 401。

口径说明（重要）:
  - 等效节省工时 = AI 实际耗时(小时) × 折算系数；节省价值 = 等效节省工时 × 工时单价。
  - 折算系数与单价来自 config/ai_efficiency_config.json，改后热生效，历史数据不回溯。
  - 去重: aggregation.dedupe_tool_under_conversation 为 true 时，
    conversation/report 记为主记录计入总量，其内部技能调用只作为
    /by-skill 维度下钻，不与总量相加（避免同一份工时被计两次）。

依赖:
  - ai_efficiency/repo.py      统计查询（pymysql 同步，路由内以 asyncio.to_thread 包装）
  - core/ai_efficiency.py      系数/单价加载与配置描述
  - auth/jwt_handler.py        JWT 解析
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

router = APIRouter(prefix="/api/ai-efficiency", tags=["AI 人效价值分析"])

# ── 依赖路径注入（与其他 routes 模块保持一致） ──
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from auth.jwt_handler import get_user_from_token  # noqa: E402
from core.ai_efficiency import (  # noqa: E402
    describe_config,
    get_aggregation_dedupe,
    is_enabled,
)
from ai_efficiency.repo import (  # noqa: E402
    ANONYMOUS_USER_ID,
    query_by_dimension,
    query_by_user,
    query_conversation_efficiency,
    query_records,
    query_summary,
    query_timeline,
)


# ============================================================
# 鉴权 / 工具辅助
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
    return int(user_info.get("user_id") or 0)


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
    if (end - start).days > 366 * 3:
        raise HTTPException(status_code=400, detail="时间跨度不能超过 1098 天")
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
        logger.exception("[ai_efficiency_routes] 查询失败 | func=%s error=%s",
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
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用；非 admin 自动限定为自己）"),
):
    user_info = _require_user(request)
    start, end = _resolve_range(start_date, end_date)
    summary = await _run(query_summary, start, end, _resolve_target_user_id(user_info, user_id))
    return {"success": True, "data": summary, **_response_payload(start, end)}


@router.get("/overview", summary="人效总览（summary + 按分析类型 + 按技能，一次取全）")
async def get_overview(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用）"),
    top: int = Query(10, ge=1, le=100, description="各维度返回条数"),
):
    user_info = _require_user(request)
    start, end = _resolve_range(start_date, end_date)
    uid = _resolve_target_user_id(user_info, user_id)
    summary = await _run(query_summary, start, end, uid)
    by_intent = await _run(query_by_dimension, "intent", start, end, uid, top)
    by_skill = await _run(query_by_dimension, "skill", start, end, uid, top)
    return {
        "success": True,
        "data": {"summary": summary, "by_intent": by_intent, "by_skill": by_skill},
        **_response_payload(start, end),
    }


@router.get("/timeline", summary="人效趋势（day/week/month）")
async def get_timeline(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    granularity: str = Query("day", pattern="^(day|week|month)$", description="聚合粒度"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用）"),
):
    user_info = _require_user(request)
    start, end = _resolve_range(start_date, end_date)
    rows = await _run(query_timeline, start, end,
                      _resolve_target_user_id(user_info, user_id), granularity)
    return {"success": True, "data": rows, "total": len(rows),
            "granularity": granularity, **_response_payload(start, end)}


@router.get("/by-intent", summary="按分析类型（intent）下钻")
async def get_by_intent(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用）"),
    limit: int = Query(50, ge=1, le=500, description="返回条数上限"),
):
    user_info = _require_user(request)
    start, end = _resolve_range(start_date, end_date)
    rows = await _run(query_by_dimension, "intent", start, end,
                      _resolve_target_user_id(user_info, user_id), limit)
    return {"success": True, "data": rows, "total": len(rows), **_response_payload(start, end)}


@router.get("/by-skill", summary="按技能下钻（办公 Agent 技能人效排行）")
async def get_by_skill(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用）"),
    limit: int = Query(50, ge=1, le=500, description="返回条数上限"),
):
    user_info = _require_user(request)
    start, end = _resolve_range(start_date, end_date)
    rows = await _run(query_by_dimension, "skill", start, end,
                      _resolve_target_user_id(user_info, user_id), limit)
    return {
        "success": True, "data": rows, "total": len(rows),
        "note": "skill 维度为全部技能调用明细，独立于总量口径；当去重开启时不可与 /summary 相加",
        **_response_payload(start, end),
    }


@router.get("/by-source", summary="按来源下钻（conversation/tool/skill/report）")
async def get_by_source(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用）"),
    limit: int = Query(50, ge=1, le=500, description="返回条数上限"),
):
    user_info = _require_user(request)
    start, end = _resolve_range(start_date, end_date)
    rows = await _run(query_by_dimension, "source", start, end,
                      _resolve_target_user_id(user_info, user_id), limit)
    return {"success": True, "data": rows, "total": len(rows), **_response_payload(start, end)}


@router.get("/by-user", summary="Top 用户人效排行（仅 admin）")
async def get_by_user(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD，默认近 30 天"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD，默认今天"),
    limit: int = Query(50, ge=1, le=500, description="返回条数上限"),
):
    user_info = _require_user(request)
    if not _is_admin(user_info):
        raise HTTPException(status_code=403, detail="仅管理员可查看跨用户人效排行")
    start, end = _resolve_range(start_date, end_date)
    rows = await _run(query_by_user, start, end, limit)
    for r in rows:
        _normalize_user(r)
    return {"success": True, "data": rows, "total": len(rows), **_response_payload(start, end)}


# ============================================================
# 明细与溯源
# ============================================================

@router.get("/records", summary="人效明细分页审计")
async def get_records(
    request: Request,
    start_date: str = Query(None, description="开始日期 YYYY-MM-DD（含当天）"),
    end_date: str = Query(None, description="结束日期 YYYY-MM-DD（含当天）"),
    user_id: Optional[int] = Query(None, description="按用户过滤（admin 可用）"),
    source_type: Optional[str] = Query(None, pattern="^(conversation|tool|skill|report)$",
                                       description="按来源过滤"),
    skill_name: Optional[str] = Query(None, description="按技能过滤"),
    intent: Optional[str] = Query(None, description="按分析类型过滤"),
    thread_id: Optional[str] = Query(None, description="按会话线程过滤"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=200, description="每页条数"),
    order_by: str = Query("created_at", pattern="^(created_at|saved_hours|saved_value|ai_elapsed_ms|id)$"),
    order_desc: bool = Query(True, description="是否倒序"),
):
    user_info = _require_user(request)
    start = _parse_date(start_date, "start_date") if start_date else None
    end = _parse_date(end_date, "end_date") if end_date else None
    if start and end and start > end:
        raise HTTPException(status_code=400, detail="start_date 不能晚于 end_date")

    items, total = await _run(
        query_records,
        start=start, end=end,
        user_id=_resolve_target_user_id(user_info, user_id),
        source_type=source_type, skill_name=skill_name, intent=intent, thread_id=thread_id,
        page=page, page_size=page_size, order_by=order_by, order_desc=order_desc,
    )
    return {"success": True, "items": items, "data": items, "total": total,
            "page": page, "page_size": page_size,
            "pages": (total + page_size - 1) // page_size}


@router.get("/conversation/{thread_id}", summary="按会话线程汇总人效（供历史记录关联）")
async def get_conversation_efficiency(request: Request, thread_id: str):
    user_info = _require_user(request)
    if not thread_id or not thread_id.strip():
        raise HTTPException(status_code=400, detail="thread_id 不能为空")
    data = await _run(query_conversation_efficiency, thread_id.strip(),
                      _resolve_target_user_id(user_info, None))
    return {"success": True, "data": data}


# ============================================================
# 元信息
# ============================================================

@router.get("/config", summary="当前人效核算配置（系数/单价/公式）")
async def get_config(request: Request):
    """透出当前生效的人效核算配置，供前端展示口径说明。

    非 admin 仅返回是否启用与币种/公式等非敏感信息，避免暴露内部系数体系。
    """
    _require_user(request)
    cfg = describe_config()
    if not is_enabled():
        return {"success": True, "enabled": False,
                "data": {"enabled": False, "message": "人效价值分析当前未启用"}}
    return {"success": True, "enabled": True, "data": cfg}
