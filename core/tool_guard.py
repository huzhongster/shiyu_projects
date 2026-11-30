# -*- coding: utf-8 -*-
"""工具预算中间件 —— 防止模型陷入「无限调工具」死循环。

三重限制（任一触发都给模型一条可读的 ``ToolMessage``，而不是抛异常）：

* **单轮上限**：一次用户提问（一次 ``invoke``）最多 ``max_calls`` 次工具调用；
* **重复上限**：完全相同入参的工具调用最多 ``max_repeats`` 次；
* **超长输出**：单条工具结果超过 ``max_output_chars`` 截断，避免撑爆上下文。

轮次边界由 ``before_model`` 之外的方式识别：``ToolCallRequest.state`` 里的
``messages`` 中最后一条 ``HumanMessage`` 就是本轮起点，所有计数都从这条消息
之后的消息重算 —— 这样中间件天然无状态、可被多次 invoke 复用，也不会因为
subagent 复用同一个 middleware 实例而串号。
"""
from __future__ import annotations

import json
import threading
from collections import Counter
from typing import Any, Callable

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import HumanMessage, ToolMessage

__all__ = ["ToolBudgetMiddleware", "budget_snapshot", "MAIN_AGENT_MAX_CALLS"]

_DENY_REPEAT = "重复调用被拒绝：入参与此前某次调用完全相同，请换一种方式或直接回答。"
_DENY_BUDGET = "工具调用预算已用尽（本轮上限 {limit} 次），请基于已获取的信息直接作答。"
_TRUNCATED = "\n…（输出过长，已截断，共 {total} 字符）"

# 主代理（一次用户提问）的工具调用上限。子代理的预算由
# ``subagents.registry.tool_budget`` 按工具数量动态计算，两者不要互相抄数字。
MAIN_AGENT_MAX_CALLS = 20


def _messages_of(state: Any) -> list[Any]:
    if state is None:
        return []
    if isinstance(state, dict):
        messages = state.get("messages")
    else:
        messages = getattr(state, "messages", None)
    return list(messages or [])


def _turn_messages(messages: list[Any]) -> list[Any]:
    """返回最后一条人类消息之后的所有消息。"""
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return messages[index + 1:]
    return messages


def _signature(request: ToolCallRequest) -> str:
    call = request.tool_call or {}
    args = call.get("args") or {}
    try:
        args_repr = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        args_repr = repr(args)
    return f"{call.get('name')}:{args_repr}"


def budget_snapshot(state: Any, max_calls: int = MAIN_AGENT_MAX_CALLS) -> dict[str, Any]:
    """给前端/测试用的本轮消耗快照。"""
    calls = [m for m in _turn_messages(_messages_of(state)) if isinstance(m, ToolMessage)]
    return {"used": len(calls), "limit": max_calls, "remaining": max(0, max_calls - len(calls))}


class ToolBudgetMiddleware(AgentMiddleware):
    """见模块 docstring。"""

    def __init__(
        self,
        max_calls: int = MAIN_AGENT_MAX_CALLS,
        max_repeats: int = 2,
        max_output_chars: int = 60_000,
    ) -> None:
        self.max_calls = max_calls
        self.max_repeats = max_repeats
        self.max_output_chars = max_output_chars
        # 重复调用的计数状态（见 _count_repeat）。用 Lock 保护，因为同一个
        # middleware 实例可能被多个线程共用。
        self._lock = threading.Lock()
        self._marker: Any = None
        self._seen: Counter[str] = Counter()

    # -- 同步 ---------------------------------------------------------------
    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Any],
    ) -> Any:
        denial = self._check(request)
        if denial is not None:
            return denial
        return self._shrink(handler(request))

    # -- 异步 ---------------------------------------------------------------
    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Any],
    ) -> Any:
        denial = self._check(request)
        if denial is not None:
            return denial
        return self._shrink(await handler(request))

    # -- 内部 ---------------------------------------------------------------
    def _check(self, request: ToolCallRequest) -> ToolMessage | None:
        turn = _turn_messages(_messages_of(request.state))
        executed = [m for m in turn if isinstance(m, ToolMessage)]
        if len(executed) >= self.max_calls:
            return self._deny(request, _DENY_BUDGET.format(limit=self.max_calls))
        signature = _signature(request)
        if self._count_repeat(request, signature) > self.max_repeats:
            return self._deny(request, _DENY_REPEAT)
        return None

    def _count_repeat(self, request: ToolCallRequest, signature: str) -> int:
        """统计同一轮内本签名已出现的次数（含本次）。

        中间件拿不到历史工具入参，只能自己记：以**最后一条 HumanMessage 的
        id** 作为轮次标记，换轮即清空，避免长会话把计数撑爆。
        """
        messages = _messages_of(request.state)
        marker = next(
            (m.id or id(m) for m in reversed(messages) if isinstance(m, HumanMessage)),
            None,
        )
        with self._lock:
            if self._marker != marker:
                self._marker = marker
                self._seen.clear()
            self._seen[signature] += 1
            return self._seen[signature]

    @staticmethod
    def _deny(request: ToolCallRequest, text: str) -> ToolMessage:
        call = request.tool_call or {}
        return ToolMessage(
            content=text,
            name=call.get("name"),
            tool_call_id=call.get("id") or "",
            status="error",
        )

    def _shrink(self, result: Any) -> Any:
        if not isinstance(result, ToolMessage):
            return result
        content = result.content
        if not isinstance(content, str):
            try:
                content = json.dumps(content, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                content = str(content)
        if len(content) <= self.max_output_chars:
            return result
        clipped = content[: self.max_output_chars] + _TRUNCATED.format(total=len(content))
        return ToolMessage(
            content=clipped,
            name=result.name,
            tool_call_id=result.tool_call_id,
            status=result.status,
        )
