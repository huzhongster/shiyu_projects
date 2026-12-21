# -*- coding: utf-8 -*-
"""routes.api_v1.usage_routes —— LLM 用量与请求效率（``jac_paint_agent.jac_llm_usage``）。

数据来源 ``db_schema/sql/usage.sql``：
  * ``jac_llm_usage`` —— 每次模型调用的 tokens / 耗时 / 成本
  * ``jac_request_log`` —— 每次 HTTP 请求的路径 / 状态码 / 耗时

Phase A 现状：两张表已建但**无写入方**（``core.llm_runtime`` 尚未挂钩），
所以本组端点在 Phase D 之前只能返回空集合，不要拿去对账。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import nyi

router = APIRouter(prefix="/usage", tags=["v1 · usage"])


@router.get("/summary", summary="用量总览（调用次数 / tokens / 估算成本 / 按模型与按日聚合）")
def usage_summary(
    start: str | None = Query(None, description="起始日期 YYYY-MM-DD"),
    end: str | None = Query(None, description="结束日期 YYYY-MM-DD"),
    days: int = Query(7, ge=1, le=365),
    group_by: str = Query("day", description="day / model / thread"),
):
    return nyi("GET /api/v1/usage/summary", phase="D")


@router.get("/requests", summary="HTTP 请求日志（路径/方法/状态码/耗时/P95 分位）")
def usage_requests(
    path: str | None = Query(None, description="路径前缀过滤，如 /api/v1/spc"),
    status: int | None = Query(None, description="只取某状态码"),
    min_ms: int | None = Query(None, ge=0, description="只取耗时 ≥ 该值（找慢请求）"),
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(1, ge=1, le=90),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
):
    return nyi("GET /api/v1/usage/requests", phase="D")


@router.get("/efficiency", summary="效能指标（每次答复的平均工具调用数 / 子 Agent 派单率 / 缓存命中率）")
def usage_efficiency(
    days: int = Query(7, ge=1, le=90),
    domain: str | None = Query(None, description="按业务域过滤"),
):
    return nyi("GET /api/v1/usage/efficiency", phase="D")


@router.get("/pricing", summary="模型价目表（用于成本估算，可配置覆盖）")
def usage_pricing(refresh: int = Query(0, ge=0, le=1)):
    return nyi("GET /api/v1/usage/pricing", phase="D")
