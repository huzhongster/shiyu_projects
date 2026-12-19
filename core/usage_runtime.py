# -*- coding: utf-8 -*-
"""core.usage_runtime — 请求级 token 用量采集、配额校验与 AI 人效统计收尾。

原为 server.py 的 _track_ai_efficiency / _finalize_usage_tracking /
_check_quota_or_raise 及其导入区（P1-4 抽取）。落库与配额管理器调用走
core.app_runtime.resolve()，保持既有测试 monkeypatch server 模块的语义。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from typing import Any

from core import app_runtime as _rt

logger = logging.getLogger("deepagent_plc")

# ── Token 用量采集中间件：每次模型调用读取真实 usage 累加到当前请求 ──
# 挂到 create_deep_agent 的 middleware 列表后，对主 Agent + 全部 SubAgent 生效；
# 配合各端点入口的 start_request_tracking()（ContextVar 绑定）完成请求级聚合，
# 采集结果经 core.usage_store 持久化，支撑每日/每周/每月/自定义窗口计费统计。
from core.usage_tracker import (
    TokenUsageMiddleware,
    start_request_tracking,
    snapshot_usage,
    record_model_response,
    calculate_cost,
)

_token_usage_middleware = TokenUsageMiddleware()
logger.info("TokenUsageMiddleware 已创建")

# ── 用量统计与配额：持久化 + 收尾辅助 ──
import asyncio

from core.usage_store import save_usage_record as _save_usage_record
from core import get_quota_manager, QuotaExceededError

# ── AI 人效价值分析：AI 实际耗时 → 等效节省工时/价值 ──
# 会话级记录（source_type=conversation）计入人效总量；
# 技能级记录（source_type=skill）仅作 /by-skill 维度下钻，去重口径下不重复计入总量。
from core.ai_efficiency import (
    SOURCE_CONVERSATION,
    SOURCE_SKILL,
    compute_savings as _compute_savings,
    is_enabled as _efficiency_enabled,
    is_skill_counted as _efficiency_skill_counted,
)
from ai_efficiency.repo import save_efficiency_record as _save_efficiency_record


async def _track_ai_efficiency(
    ctx,
    *,
    status: str = "ok",
    elapsed_ms: float | None = None,
    thread_id: str | None = None,
    intent: str | None = None,
) -> dict[str, Any] | None:
    """计算并落库本次请求的 AI 人效价值。

    返回会话级人效记录（供响应体 / done 事件 / 归档 metadata 展示
    「本次节省 X 小时」），失败或未启用返回 None。绝不抛异常。
    """
    try:
        if not _efficiency_enabled():
            return None
        if status != "ok":
            return None  # 失败事件不计人效

        eff_intent = intent or ctx.intent
        _elapsed = float(elapsed_ms if elapsed_ms is not None else ctx.elapsed_ms())
        _thread = thread_id or ctx.thread_id
        records: list[dict[str, Any]] = []

        # ① 会话级主记录（计入总量）
        savings = _compute_savings(
            _elapsed,
            intent=eff_intent,
            endpoint=ctx.endpoint,
            source_type=SOURCE_CONVERSATION,
        )
        if savings:
            records.append({
                **savings,
                "request_id": ctx.request_id,
                "user_id": ctx.user_id,
                "username": ctx.username,
                "endpoint": ctx.endpoint,
                "intent": eff_intent,
                "thread_id": _thread,
                "status": "ok",
                "metadata": {
                    "model": ctx.model,
                    "llm_call_count": ctx.llm_call_count,
                    "skills": sorted((ctx.skills_seen or {}).keys()),
                },
            })

        # ② 技能级下钻记录（办公 Agent 完成任务后自动计入；按白名单过滤只读查询类）
        for skill_name, skill_ms in (ctx.skills_seen or {}).items():
            if not _efficiency_skill_counted(skill_name):
                continue
            skill_savings = _compute_savings(
                skill_ms,
                intent=eff_intent,
                endpoint=ctx.endpoint,
                skill_name=skill_name,
                source_type=SOURCE_SKILL,
            )
            if not skill_savings:
                continue
            records.append({
                **skill_savings,
                "request_id": ctx.request_id,
                "user_id": ctx.user_id,
                "username": ctx.username,
                "endpoint": ctx.endpoint,
                "intent": eff_intent,
                "skill_name": skill_name,
                "thread_id": _thread,
                "status": "ok",
            })

        if not records:
            return None

        loop = asyncio.get_running_loop()
        for rec in records:
            await loop.run_in_executor(None, _save_efficiency_record, rec)
        return records[0]
    except Exception as e:  # noqa: BLE001
        logger.warning("[efficiency] 人效统计失败（不影响主流程）| endpoint=%s error=%s",
                       getattr(ctx, "endpoint", "?"), e)
        return None


async def _finalize_usage_tracking(
    ctx,
    *,
    status: str = "ok",
    error_msg: str | None = None,
    elapsed_ms: float | None = None,
    thread_id: str | None = None,
    intent: str | None = None,
) -> dict[str, Any] | None:
    """请求结束时：快照用量 → 配额入账 → 线程池落库（明细+日聚合）→ AI 人效统计。

    绝不抛异常（统计失败只记日志，不影响主流程响应）。
    返回 token_usage dict（供响应体 / done 事件 / 归档 metadata 使用）；
    其中 `efficiency` 键为本次请求的 AI 人效节省数据（未启用/无数据时不存在）。
    """
    token_usage = _rt.resolve("snapshot_usage", snapshot_usage)(ctx)
    if not token_usage:
        return None
    record = {
        **token_usage,
        "user_id": ctx.user_id,
        "username": ctx.username,
        "endpoint": ctx.endpoint,
        "model": ctx.model,
        "thread_id": thread_id or ctx.thread_id,
        "intent": intent or ctx.intent,
        "status": status,
        "error_msg": error_msg,
        "elapsed_ms": int(elapsed_ms if elapsed_ms is not None else ctx.elapsed_ms()),
    }
    # ── 配额 token 入账（请求已结束，超限只告警不拦截）──
    if ctx.tenant_id:
        try:
            _rt.resolve("get_quota_manager", get_quota_manager)().check_tokens(ctx.tenant_id, token_usage.get("total_tokens", 0))
        except QuotaExceededError as qe:
            logger.warning("[usage] 租户 token 配额已超限（事后入账）| %s", qe)
        except Exception as e:  # noqa: BLE001
            logger.debug("[usage] 配额入账异常: %s", e)
    # ── 线程池落库（同步 pymysql 不阻塞事件循环）──
    try:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, _rt.resolve("_save_usage_record", _save_usage_record), record)
    except Exception as e:  # noqa: BLE001
        logger.warning("[usage] 用量落库失败（不影响主流程）| endpoint=%s error=%s", ctx.endpoint, e)
    # ── AI 人效价值统计（会话级 + 技能级）──
    efficiency = await _track_ai_efficiency(
        ctx, status=status, elapsed_ms=elapsed_ms, thread_id=thread_id, intent=intent,
    )
    if efficiency:
        token_usage["efficiency"] = efficiency
    return token_usage


def _check_quota_or_raise(tenant_id: str | None) -> None:
    """请求入口的配额前置检查（每日 API 调用次数）。匿名（无租户）跳过。

    Raises:
        QuotaExceededError: 超出配额（由调用方转 HTTP 429 / SSE error）
    """
    if not tenant_id:
        return
    _rt.resolve("get_quota_manager", get_quota_manager)().check_api_call(tenant_id)

