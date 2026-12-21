# -*- coding: utf-8 -*-
"""core.tool_guard —— 工具调用预算与重复调用熔断中间件。

## 为什么必须有这一层

Agent 最常见的两种失控都不是"报错"，而是**不报错地空转**：

1. **重复调用**：模型忘了自己刚查过，用完全相同的参数再调一次。每次都有返回值，
   LLM 每次都觉得"这次也许不一样"，于是无限循环。
2. **探数漫游**：用户问的东西数据库里根本没有（典型：「现在的 OEE 是多少」——本项目
   没有停机时长/节拍数据，OEE 的可用率与性能因子**无法计算**），模型不会说"查不到"，
   而是一张表一张表地试，每次 SQL 都不重复，所以"同参去重"抓不住。

第一次实测「这条线现在的 OEE 是多少？」就撞上了第二种：23 次 `mes_sql` + 3 次
`ts_query`，33 秒后 `GraphRecursionError`。所以这里做两道闸，都是**结构性**的，
不依赖提示词自觉：

- **同参熔断**：同一 ``(工具名, 参数 JSON)`` 出现第 ``max_repeats+1`` 次时，直接返回一条
  错误 ToolMessage，不真正执行——省一次 DB 往返，也明确告诉模型"再调也不会变"。
- **总量预算**：单轮（最后一条 HumanMessage 之后）工具结果数达到 ``max_calls`` 后，
  后续调用一律返回错误 ToolMessage，**同时**在模型调用前给系统提示词追加一段
  "立即作答"的硬指令。两者叠加后模型通常在下一次调用被拒后就会收尾。

## 为什么用"数消息"而不是"计数器"

中间件实例是进程级单例、被所有会话共享；用 ``self._counter`` 会被并发线程串味。
而 ``state["messages"]`` 天然按会话（thread）隔离、天然包含本轮全部历史，**只读不改**，
既无锁也无泄漏。代价是每次 O(n) 扫一遍消息列表——n 是单轮消息数（几十条），可忽略。

## 注意

- 中间件**不会被子 Agent 继承**（deepagents 只传播 ``permissions`` / ``interrupt_on`` /
  ``state_schema``）。所以需要预算的子 Agent 必须自己挂一份**独立实例**，
  否则它的预算是零约束。当前 ``general-purpose`` 挂的是
  ``ToolBudgetMiddleware(max_calls=10)``（比主 Agent 的 20 更紧），
  三个文本子 Agent 没有自定义取数工具，不需要预算。
- 预算耗尽后**不摘工具**，所以计数逻辑在下一轮用户提问时靠"最后一条 HumanMessage"
  重新切分自然归零，不依赖任何显式 reset。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable

from langchain.agents.middleware.types import (
    AgentMiddleware,
    ModelRequest,
    ModelResponse,
    ToolCallRequest,
)
from langchain_core.messages import HumanMessage, ToolMessage

logger = logging.getLogger("jac_s800.guard")

# 单轮工具调用总量上限。实测正常问题 1–4 次；跨三库的「完整分析报告」类问题见过 16 次。
# 20 给足余量，同时把「探数漫游」截断在 20 次 DB 往返（约 20–30 秒）以内。
MAX_CALLS_PER_TURN = 20
# 同一 (工具, 参数) 允许的重复次数（第 3 次起熔断）。
MAX_REPEATS = 2

_SAME_SIG_MSG = (
    "【熔断】你在本轮已经用完全相同的参数调用过 `{tool}` {n} 次，结果不会改变，"
    "本次调用已跳过。请立刻停止重复调用该工具，基于已有返回值作答；"
    "如果已有返回值不足以回答，就在结论中明确写出「该口径所需数据不可得」并说明缺什么。"
)

_BUDGET_MSG = (
    "【预算耗尽】本轮工具调用已达上限（{n} 次），本次调用已跳过。"
    "立即基于已获得的全部信息作答，不要再尝试任何工具。"
    "凡是因数据缺失无法结论的部分，必须显式写成「数据不可得：<缺什么>」，不要用推测填空。"
)

_BUDGET_SYSTEM_HINT = (
    "\n\n【本轮工具调用预算已耗尽】你已用完本轮的取数次数，接下来任何工具调用都会被服务端拒绝。"
    "请立即用中文给出最终答案：能结论的给结论，不能结论的写明「数据不可得：<缺字段/缺表>」，"
    "并指出需要补采什么数据才能算出来。不要再描述你打算调用什么工具。"
)


def _sig(name: str, args: Any) -> str:
    try:
        body = json.dumps(args or {}, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        body = repr(args)
    return f"{name}|{body}"


def _messages_of(state: Any) -> list[Any]:
    if isinstance(state, dict):
        return list(state.get("messages") or [])
    return list(getattr(state, "messages", None) or [])


def _turn_slice(messages: list[Any]) -> list[Any]:
    """截取最后一条 HumanMessage 之后的消息（= 本轮）。"""
    for i in range(len(messages) - 1, -1, -1):
        if getattr(messages[i], "type", "") == "human":
            return messages[i + 1:]
    return messages


def _tool_results_in_turn(messages: list[Any]) -> int:
    return sum(1 for m in _turn_slice(messages) if getattr(m, "type", "") == "tool")


def _prior_same_calls(messages: list[Any], name: str, args: Any) -> int:
    """本轮内已经"提问并收到回答"的同参调用次数。"""
    sig = _sig(name, args)
    wanted_ids: set[str] = set()
    for m in _turn_slice(messages):
        for tc in (getattr(m, "tool_calls", None) or []):
            if isinstance(tc, dict) and _sig(tc.get("name", ""), tc.get("args")) == sig:
                cid = tc.get("id")
                if cid:
                    wanted_ids.add(cid)
    if not wanted_ids:
        return 0
    return sum(
        1 for m in _turn_slice(messages)
        if getattr(m, "type", "") == "tool" and getattr(m, "tool_call_id", None) in wanted_ids
    )


class ToolBudgetMiddleware(AgentMiddleware):
    """单轮工具调用预算 + 同参重复熔断（同步/异步双实现）。"""

    name = "ToolBudgetMiddleware"

    def __init__(self, *, max_calls: int = MAX_CALLS_PER_TURN, max_repeats: int = MAX_REPEATS) -> None:
        super().__init__()
        self.max_calls = max_calls
        self.max_repeats = max_repeats

    # ---------- 内部判定 ----------
    def _check(self, state: Any, tool_name: str, args: Any, call_id: str) -> ToolMessage | None:
        """返回 None 表示放行；返回 ToolMessage 表示短路。"""
        messages = _messages_of(state)
        used = _tool_results_in_turn(messages)
        if used >= self.max_calls:
            logger.warning("[guard] 预算耗尽，拦截 %s | used=%d", tool_name, used)
            return ToolMessage(
                content=_BUDGET_MSG.format(n=self.max_calls),
                tool_call_id=call_id, name=tool_name, status="error",
            )
        prior = _prior_same_calls(messages, tool_name, args)
        if prior >= self.max_repeats:
            logger.warning("[guard] 同参重复熔断 %s | prior=%d", tool_name, prior)
            return ToolMessage(
                content=_SAME_SIG_MSG.format(tool=tool_name, n=prior),
                tool_call_id=call_id, name=tool_name, status="error",
            )
        return None

    # ---------- 工具拦截 ----------
    def wrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Any]
    ) -> Any:
        tc = request.tool_call or {}
        blocked = self._check(request.state, str(tc.get("name", "")), tc.get("args"), str(tc.get("id", "")))
        return blocked if blocked is not None else handler(request)

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Awaitable[Any]]
    ) -> Any:
        tc = request.tool_call or {}
        blocked = self._check(request.state, str(tc.get("name", "")), tc.get("args"), str(tc.get("id", "")))
        return blocked if blocked is not None else await handler(request)

    # ---------- 预算耗尽后施加"立即作答"压力 ----------
    # 注意：**不摘除工具**。实测把 tools 置空后 DeepSeek 会返回空 content，
    # 结果是整轮只拿到一句开场的旁白（tokens=15），比不干预更糟。保留工具、
    # 只加系统提示，模型会先被工具层拦截一次，然后自然收尾给出答案。
    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse:
        return handler(self._maybe_hint(request))

    async def awrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]
    ) -> ModelResponse:
        return await handler(self._maybe_hint(request))

    def _maybe_hint(self, request: ModelRequest) -> ModelRequest:
        used = _tool_results_in_turn(_messages_of(request.state))
        if used < self.max_calls:
            return request
        logger.warning("[guard] 预算耗尽（%d 次），向模型施加作答压力", used)
        sys_msg = request.system_message
        try:
            if sys_msg is not None:
                merged = sys_msg.model_copy(update={"content": str(sys_msg.content) + _BUDGET_SYSTEM_HINT})
                return request.override(system_message=merged)
            # 没有独立系统消息时，把提示作为一条额外消息追加
            return request.override(messages=list(request.messages) + [HumanMessage(content=_BUDGET_SYSTEM_HINT.strip())])
        except Exception:  # noqa: BLE001
            logger.exception("[guard] 施加作答压力失败，仅依赖工具层拦截")
            return request


# 单例：挂在 create_deep_agent 的 middleware 链上
tool_budget_middleware = ToolBudgetMiddleware()

__all__ = [
    "MAX_CALLS_PER_TURN",
    "MAX_REPEATS",
    "ToolBudgetMiddleware",
    "tool_budget_middleware",
]
