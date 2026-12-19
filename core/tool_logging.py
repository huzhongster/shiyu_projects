# -*- coding: utf-8 -*-
"""core.tool_logging —— 工具调用统一日志中间件。

挂在 ``create_deep_agent`` 的 middleware 链上，包裹 **所有** 工具调用
（13 个自定义工具 + 内置 execute/task 等），避免逐个修改工具函数。

记录内容：
  * 工具名、call_id、参数摘要（SQL 截断、run_skill 的 skill/argv、
    finalize_report 的标题与正文长度；绝不记录完整报表/结果）；
  * 开始/结束、耗时、结果长度、ToolMessage 状态；
  * 异常完整堆栈（原样抛出，不改变工具语义）。
"""
from __future__ import annotations

import json
import time
from typing import Any, Awaitable, Callable

from langchain.agents.middleware.types import AgentMiddleware, ToolCallRequest

from core.logging_setup import get_logger, mask_text, truncate

logger = get_logger("jac_s800.tools.exec")

__all__ = ["ToolLoggingMiddleware", "tool_logging_middleware"]

#: 这些参数名不记录值（只记录是否出现）
_SENSITIVE_KEYS = {
    "password", "passwd", "pwd", "secret", "token", "api_key", "apikey",
    "authorization", "auth", "cookie",
}

#: 每个工具只挑这些参数记录（其余只记 key）
_TOOL_ARG_KEYS: dict[str, tuple[str, ...]] = {
    "mes_sql": ("sql", "max_rows"),
    "list_points": ("process",),
    "describe_point": ("point_id",),
    "point_capability": ("point_id", "days", "shift", "start", "end"),
    "ts_query": ("metric", "entity", "device", "area", "start", "end", "limit", "every"),
    "ts_profile": ("metric", "entity", "device", "area", "days"),
    "render_ts_chart": ("entity", "param", "start", "end", "title"),
    "graph_trace": ("vin", "lot", "point_id", "equipment"),
    "graph_overview": (),
    "run_skill": ("skill", "argv"),
    "attachment_read": ("attachment_id", "thread_id", "path"),
    "supplier_t1_profile": ("supplier_code", "days"),
    "finalize_report": ("title",),
}


def _safe_value(value: Any, max_chars: int = 200) -> Any:
    if isinstance(value, str):
        return truncate(mask_text(value), max_chars)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_safe_value(item, max_chars) for item in list(value)[:10]]
    if isinstance(value, dict):
        return {
            str(key): ("***" if str(key).lower() in _SENSITIVE_KEYS else _safe_value(item, max_chars))
            for key, item in list(value.items())[:12]
        }
    return truncate(mask_text(str(value)), max_chars)


def summarize_tool_args(name: str, args: Any) -> str:
    """只返回参数键名，不记录 SQL/VIN/argv 等参数值。"""
    if not isinstance(args, dict):
        return f"type={type(args).__name__}"
    keys = [str(k)[:48] for k in list(args.keys())[:20]]
    return "keys=" + ",".join(keys)

def _result_info(result: Any) -> tuple[str, int]:
    """返回 (状态, 结果字符数)，不记录结果正文。"""
    status = ""
    if isinstance(result, dict):
        status = str(result.get("status") or "")
    else:
        status = str(getattr(result, "status", "") or "")
    try:
        size = len(str(result))
    except Exception:  # noqa: BLE001
        size = 0
    return status, size


class ToolLoggingMiddleware(AgentMiddleware):
    """记录每一次工具调用的开始/结束/异常。"""

    name = "ToolLoggingMiddleware"

    def wrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Any]
    ) -> Any:
        tc = request.tool_call or {}
        tool_name = str(tc.get("name", "") or "?")
        call_id = str(tc.get("id", "") or "-")
        args_text = summarize_tool_args(tool_name, tc.get("args"))
        started = time.perf_counter()
        logger.info("[tool] 开始 | tool=%s call_id=%s args=%s", tool_name, call_id, args_text)
        try:
            result = handler(request)
        except Exception:
            logger.exception(
                "[tool] 执行失败 | tool=%s call_id=%s elapsed_ms=%.1f args=%s",
                tool_name, call_id, (time.perf_counter() - started) * 1000, args_text,
            )
            raise
        status, size = _result_info(result)
        logger.info(
            "[tool] 完成 | tool=%s call_id=%s status=%s result_chars=%d elapsed_ms=%.1f",
            tool_name, call_id, status or "-", size, (time.perf_counter() - started) * 1000,
        )
        return result

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Awaitable[Any]]
    ) -> Any:
        tc = request.tool_call or {}
        tool_name = str(tc.get("name", "") or "?")
        call_id = str(tc.get("id", "") or "-")
        args_text = summarize_tool_args(tool_name, tc.get("args"))
        started = time.perf_counter()
        logger.info("[tool] 开始 | tool=%s call_id=%s args=%s", tool_name, call_id, args_text)
        try:
            result = await handler(request)
        except Exception:
            logger.exception(
                "[tool] 执行失败 | tool=%s call_id=%s elapsed_ms=%.1f args=%s",
                tool_name, call_id, (time.perf_counter() - started) * 1000, args_text,
            )
            raise
        status, size = _result_info(result)
        logger.info(
            "[tool] 完成 | tool=%s call_id=%s status=%s result_chars=%d elapsed_ms=%.1f",
            tool_name, call_id, status or "-", size, (time.perf_counter() - started) * 1000,
        )
        return result


tool_logging_middleware = ToolLoggingMiddleware()
