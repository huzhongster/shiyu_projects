"""Agent 执行器：把图跑起来，产出事件流，并把结果整理成可落库的结构。

关注点分离：

* **执行器**负责超时、事件流、结果抽取、中断检测；
* **服务层**（``app.services.agent_service``）负责配额、落库、降级；
* **API 层**负责权限与 SSE 传输。

所以执行器不认识数据库表，只认识 ``RunOutcome``。
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Sequence

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from app.agents.registry import AgentSpec
from app.agents.runtime import events
from app.agents.tools.context import ToolContext, reset_tool_ctx, set_tool_ctx
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.services.llm_client import parse_json_object, strip_code_fence

logger = get_logger(__name__)


@dataclass(slots=True)
class RunOutcome:
    """一次运行的最终结果。"""

    status: str = "SUCCESS"
    answer: str = ""
    payload: Any = None
    model: str = ""
    steps: int = 0
    token_in: int = 0
    token_out: int = 0
    elapsed_ms: int = 0
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    interrupts: list[dict[str, Any]] = field(default_factory=list)
    error_code: int | None = None
    error_message: str = ""


#: 可以边跑边推给浏览器的帧（过程可见性是「AI 原生」的关键，
#: 只回一个最终结论会让用户以为页面卡住）。
FORWARD_EVENTS = frozenset({
    events.STATUS, events.TOOL_START, events.TOOL_END,
    events.THINKING, events.TOKEN,
})


def absorb(outcome: RunOutcome, item: dict[str, Any]) -> None:
    """把一帧累积进 ``RunOutcome``。

    流式（``stream_run`` 转发过程帧）与非流式（``arun``）两个入口共用同一
    套「终态帧 → 结果对象」的规则，避免两条链路对同一帧的解释不一致。
    """
    event = item.get("event")
    data = item.get("data") or {}
    if event in (events.RESULT, events.INTERRUPT):
        outcome.payload = data.get("payload")
    if event == events.RESULT:
        answer = str(data.get("answer") or "")
        if answer:
            outcome.answer = answer
    elif event == events.DONE:
        outcome.status = str(data.get("status") or outcome.status)
        outcome.elapsed_ms = int(data.get("elapsedMs") or 0)
        outcome.steps = int(data.get("steps") or 0)
        outcome.token_in = int(data.get("tokenIn") or 0)
        outcome.token_out = int(data.get("tokenOut") or 0)
    elif event == events.ERROR:
        outcome.status = "FAILED"
        outcome.error_code = data.get("code")
        outcome.error_message = str(data.get("message") or "")
    elif event == events.INTERRUPT:
        outcome.interrupts = list(data.get("items") or [])
        outcome.status = "WAITING"


class AgentExecutor:
    """一次运行一个实例（持有图与工具上下文）。"""

    def __init__(self, spec: AgentSpec, tool_ctx: ToolContext, *,
                 checkpointer: Any = None, with_subagents: bool = True) -> None:
        self.spec = spec
        self.tool_ctx = tool_ctx
        self.checkpointer = checkpointer
        self.with_subagents = with_subagents
        self._graph: Any = None

    # ---------------------------------------------------------- 图
    async def graph(self) -> Any:
        if self._graph is None:
            from app.agents.runtime.builder import build_agent

            self._graph = await asyncio.to_thread(
                build_agent, self.spec, checkpointer=self.checkpointer,
                with_subagents=self.with_subagents,
            )
        return self._graph

    def _config(self) -> dict[str, Any]:
        settings = get_settings()
        return {
            "configurable": {"thread_id": self.tool_ctx.thread_id or f"run-{id(self)}"},
            "recursion_limit": int(settings.agent_recursion_limit),
        }

    # ---------------------------------------------------------- 主循环
    async def astream(self, text: str, *, timeout: float | None = None) -> AsyncIterator[dict[str, Any]]:
        """产出 SSE 帧；最后一个业务帧一定是 ``result`` 或 ``interrupt``，
        之后跟一个 ``done``。异常统一转成 ``error`` 帧，不向上抛。"""
        settings = get_settings()
        budget = float(timeout or settings.agent_run_timeout)
        started = time.monotonic()
        token = set_tool_ctx(self.tool_ctx)
        outcome = RunOutcome()
        tool_started: dict[str, float] = {}
        agen: Any = None
        try:
            graph = await self.graph()
            config = self._config()
            inputs = {"messages": [HumanMessage(content=text)]}
            yield events.status("正在取数并分析…")

            agen = graph.astream_events(inputs, config=config, version="v2")
            while True:
                remaining = budget - (time.monotonic() - started)
                if remaining <= 0:
                    raise TimeoutError
                try:
                    ev = await asyncio.wait_for(agen.__anext__(), timeout=remaining)
                except StopAsyncIteration:
                    break
                kind = ev.get("event")
                if kind == "on_tool_start":
                    name = str(ev.get("name") or "")
                    tool_started[name] = time.monotonic()
                    yield events.tool_start(name, ev.get("data", {}).get("input"))
                elif kind == "on_tool_end":
                    name = str(ev.get("name") or "")
                    elapsed = int((time.monotonic() - tool_started.pop(name, time.monotonic())) * 1000)
                    self.tool_ctx.note("TOOL", "tool", name, elapsed)
                    outcome.steps += 1
                    yield events.tool_end(name, ok=True,
                                          preview=ev.get("data", {}).get("output"),
                                          elapsed_ms=elapsed)
                elif kind == "on_tool_error":
                    name = str(ev.get("name") or "")
                    outcome.steps += 1
                    yield events.tool_end(name, ok=False,
                                          preview=str(ev.get("data", {}).get("error")),
                                          elapsed_ms=0)
                elif kind == "on_chat_model_end":
                    self._absorb_usage(ev, outcome)

            await self._finalize(graph, config, outcome, started)
        except TimeoutError:
            outcome.status = "FAILED"
            outcome.error_code = int(ErrorCode.EXTERNAL_ERROR)
            outcome.error_message = f"Agent 运行超时（{int(budget)}s）"
        except AppError as exc:
            outcome.status = "FAILED"
            outcome.error_code = int(exc.code)
            outcome.error_message = exc.message
        except asyncio.CancelledError:  # 前端断开
            outcome.status = "CANCELLED"
            outcome.error_message = "用户中断"
        except Exception as exc:  # noqa: BLE001
            logger.exception("agent 运行失败：code=%s", self.spec.code)
            outcome.status = "FAILED"
            outcome.error_code = int(ErrorCode.INTERNAL)
            outcome.error_message = f"Agent 运行失败：{type(exc).__name__}"
        finally:
            if agen is not None and hasattr(agen, "aclose"):
                try:
                    await agen.aclose()
                except Exception:  # noqa: BLE001
                    pass
            reset_tool_ctx(token)
            outcome.elapsed_ms = int((time.monotonic() - started) * 1000)

        if outcome.interrupts:
            yield events.interrupt(outcome.interrupts)
        elif outcome.status == "FAILED":
            yield events.error(outcome.error_message, code=outcome.error_code)
        else:
            yield events.result(outcome.payload, answer=outcome.answer)
        yield events.done(self.tool_ctx.run_id, status_text=outcome.status,
                          elapsed_ms=outcome.elapsed_ms, steps=outcome.steps,
                          tokenIn=outcome.token_in, tokenOut=outcome.token_out)

    async def arun(self, text: str, *, timeout: float | None = None) -> RunOutcome:
        """非流式入口：把帧流跑完，返回结构化结果。"""
        outcome = RunOutcome()
        async for item in self.astream(text, timeout=timeout):
            absorb(outcome, item)
        return outcome

    # ---------------------------------------------------------- 落定
    async def _finalize(self, graph: Any, config: dict[str, Any],
                        outcome: RunOutcome, started: float) -> None:
        state = None
        try:
            state = await graph.aget_state(config)
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent 读取终态失败：%s", exc)

        messages: Sequence[BaseMessage] = []
        interrupts: list[dict[str, Any]] = []
        if state is not None:
            values = getattr(state, "values", None) or {}
            messages = values.get("messages") or []
            outcome.steps = max(outcome.steps, len(values.get("todos") or []))
            for task in (getattr(state, "tasks", ()) or ()):
                for item in (getattr(task, "interrupts", ()) or ()):
                    interrupts.append({"value": _safe(getattr(item, "value", None))})
        outcome.interrupts = interrupts

        answer = ""
        truncated = False
        for message in reversed(list(messages)):
            if isinstance(message, AIMessage):
                answer = _text(message.content)
                if answer:
                    break
                meta = getattr(message, "response_metadata", None) or {}
                if isinstance(meta, dict) and meta.get("finish_reason") == "length":
                    truncated = True
        outcome.answer = answer
        if interrupts:
            outcome.status = "WAITING"
            return
        if not answer:
            outcome.status = "DEGRADED"
            outcome.payload = None
            # 空回答最常见的两种原因：模型把预算烧在思考/工具参数上（length
            # 截断），或者它停在「还要再查一次」但没给出结论。给出可执行的
            # 排查方向，比一句「未产出结果」有用。
            outcome.error_message = (
                "模型输出被 max_tokens 截断（finish_reason=length），"
                "请调大 APP_AGENT_MAX_TOKENS 后重试"
                if truncated else "Agent 未产出最终结论（模型停在工具调用上），可重试或换更具体的问法"
            )
            return
        if self.spec.chat:
            outcome.payload = {"answer": answer}
            return
        try:
            payload = parse_json_object(strip_code_fence(answer))
        except Exception:  # noqa: BLE001 - 模型输出可能被截断成非法 JSON
            payload = None
            truncated = True
        if payload is None:
            outcome.status = "DEGRADED"
            outcome.payload = {"raw": answer, "parseError": True}
            # 原文照样落到 answer 里，前端还能把模型写的半截内容展示出来。
            outcome.error_message = (
                "模型输出的 JSON 不完整（多因 max_tokens 截断），已保留原文；"
                "可调大 APP_AGENT_MAX_TOKENS 后重试"
                if truncated else "模型输出不是合法 JSON，已保留原文，可重试"
            )
        else:
            outcome.payload = payload

    @staticmethod
    def _absorb_usage(ev: dict[str, Any], outcome: RunOutcome) -> None:
        output = (ev.get("data") or {}).get("output")
        usage = getattr(output, "usage_metadata", None) or {}
        if isinstance(usage, dict):
            outcome.token_in += int(usage.get("input_tokens") or 0)
            outcome.token_out += int(usage.get("output_tokens") or 0)
        meta = getattr(output, "response_metadata", None) or {}
        if isinstance(meta, dict) and meta.get("model") and not outcome.model:
            outcome.model = str(meta["model"])[:128]


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(block.get("text") or "") if isinstance(block, dict) else str(block)
            for block in content
        )
    return str(content or "")


def _safe(value: Any) -> Any:
    try:
        json.dumps(value, default=str)
    except (TypeError, ValueError):
        return str(value)
    return value


__all__ = ["AgentExecutor", "FORWARD_EVENTS", "RunOutcome", "absorb"]
