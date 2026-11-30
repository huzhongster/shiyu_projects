# -*- coding: utf-8 -*-
"""core.usage_runtime — 请求级 token 用量采集与 AI 人效统计收尾。

职责边界
--------
本模块只做「**一次请求结束后**该做的事」，不含任何采集埋点：

1. :data:`_token_usage_middleware` —— 由 ``core.usage_tracker`` 提供的模型侧中间件，
   挂在 ``create_deep_agent(middleware=[...])`` 上，对主 Agent + 全部子 Agent 的
   每一次 LLM 调用生效；配合端点入口的 ``start_request_tracking()``
   （``ContextVar`` 绑定）完成请求级聚合。
2. :func:`_finalize_usage_tracking` —— 快照用量 → 线程池落库（明细 + 日聚合）
   → 计算 AI 人效价值。
3. :func:`_track_ai_efficiency` —— AI 实际耗时 → 等效节省工时 / 价值。

与 deepagent_plc 的差异
-----------------------
* **删除配额体系**：源项目有 ``get_quota_manager`` / ``QuotaExceededError`` /
  ``_check_quota_or_raise`` 与 ``tenant_id`` 分支；本项目是单实例内网部署，
  没有租户概念，配额相关的调用与字段全部移除。
* 落库与工具名解析仍走 ``core.app_runtime.resolve()``，方便测试 monkeypatch。

两条硬性约束
------------
* **绝不抛异常**：统计失败只写 warning 日志，不允许影响主流程响应。
* **绝不阻塞事件循环**：pymysql 是同步驱动，落库一律 ``run_in_executor``。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from core import app_runtime as _rt
from core.usage_tracker import (
    TokenUsageMiddleware,
    calculate_cost,
    record_model_response,
    snapshot_usage,
    start_request_tracking,
)

logger = logging.getLogger("changcheng_agent")

# ── Token 用量采集中间件（主 Agent + 子 Agent 全覆盖）──
_token_usage_middleware = TokenUsageMiddleware()

# ── 用量持久化 ──
from core.usage_store import save_usage_record as _save_usage_record  # noqa: E402

# ── AI 人效价值分析 ──
# 会话级记录（source_type=conversation）计入人效总量；
# 技能级记录（source_type=skill）仅作 /by-skill 维度下钻，
# 在 aggregation.dedupe_tool_under_conversation=true 时不可与总量相加。
from core.ai_efficiency import (  # noqa: E402
    SOURCE_CONVERSATION,
    SOURCE_SKILL,
    compute_savings as _compute_savings,
    is_enabled as _efficiency_enabled,
    is_skill_counted as _efficiency_skill_counted,
)
from ai_efficiency.repo import save_efficiency_record as _save_efficiency_record  # noqa: E402


async def _track_ai_efficiency(
    ctx,
    *,
    status: str = "ok",
    elapsed_ms: float | None = None,
    thread_id: str | None = None,
    intent: str | None = None,
) -> dict[str, Any] | None:
    """计算并落库本次请求的 AI 人效价值。

    Returns:
        会话级人效记录（供响应体 / SSE ``done`` 事件 / 归档 metadata 展示
        「本次节省 X 小时」）；未启用、请求失败或不足最小耗时时返回 ``None``。
        绝不抛异常。
    """
    try:
        if not _efficiency_enabled():
            return None
        if status != "ok":
            return None  # 失败请求不计人效

        eff_intent = intent or ctx.intent
        _elapsed = float(elapsed_ms if elapsed_ms is not None
                         else ctx.elapsed_ms())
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

        # ② 技能级下钻记录（按白名单过滤，只读查询类技能不计）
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
        logger.warning(
            "[efficiency] 人效统计失败（不影响主流程）| endpoint=%s error=%s",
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
    """请求收尾：快照用量 → 线程池落库（明细 + 日聚合）→ AI 人效统计。

    Args:
        ctx: :class:`core.usage_tracker.RequestUsageContext`。
        status: ``"ok"`` 或 ``"error"``；``error`` 不计人效但仍落用量明细。
        error_msg: ``status="error"`` 时的错误摘要。
        elapsed_ms: 本次请求耗时（毫秒）；缺省用 ``ctx.elapsed_ms()``。
        thread_id: 会话 ID；缺省用 ``ctx.thread_id``。
        intent: 意图；缺省用 ``ctx.intent``。

    Returns:
        ``token_usage`` 字典（供响应体 / ``done`` 事件 / 归档 metadata 使用）；
        含 ``efficiency`` 键时表示本次请求的 AI 人效节省数据。
        无任何采集数据时返回 ``None``。绝不抛异常。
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
        "elapsed_ms": int(elapsed_ms if elapsed_ms is not None
                          else ctx.elapsed_ms()),
    }
    # ── 线程池落库（同步 pymysql 不阻塞事件循环）──
    try:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            None, _rt.resolve("_save_usage_record", _save_usage_record), record)
    except Exception as e:  # noqa: BLE001
        logger.warning("[usage] 用量落库失败（不影响主流程）| endpoint=%s error=%s",
                       ctx.endpoint, e)
    # ── AI 人效价值统计（会话级 + 技能级）──
    efficiency = await _track_ai_efficiency(
        ctx, status=status, elapsed_ms=elapsed_ms,
        thread_id=thread_id, intent=intent,
    )
    if efficiency:
        token_usage["efficiency"] = efficiency
    return token_usage


__all__ = [
    "_efficiency_enabled",
    "_finalize_usage_tracking",
    "_save_usage_record",
    "_token_usage_middleware",
    "_track_ai_efficiency",
    "calculate_cost",
    "record_model_response",
    "snapshot_usage",
    "start_request_tracking",
]
