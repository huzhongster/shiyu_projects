# -*- coding: utf-8 -*-
"""routes.chat_routes —— 对话接口（一次性 / SSE 流式）。

两个端点共用同一条 Agent 事件流，只是投递方式不同：

    POST /chat        等 Agent 跑完，一次性返回 JSON（含 debug_events）
    POST /chat/stream SSE，边跑边推 token / 工具事件 / 子 Agent 事件

## SSE 事件协议

每帧形如 ``data: {json}\\n\\n``，``type`` 字段区分语义：

| type | 何时 | 关键字段 |
|---|---|---|
| `status` | 阶段切换 | `phase`（thinking / tooling / generating / done）、`message` |
| `log` | 过程留痕 | `message` |
| `token` | 正文增量 | `content` |
| `reasoning` | 推理增量（本项目默认关闭 thinking） | `content` |
| `segment_break` | 正文分段（旁白结束、开始调工具） | `segment_index` |
| `tool_start` / `tool_end` | 工具调用 | `tool_name`、`output`、`elapsed_ms` |
| `subagent_start` / `subagent_end` | 子 Agent 派发 | `subagent_name`、`output` |
| `full_text` | 结束前 | `text`（完整正文，便于前端整段替换增量拼接结果） |
| `done` | 结束 | `thread_id`、`elapsed_ms`、`tool_calls`、`subagent_outputs` |
| `error` | 失败 | `kind`、`error`、`hint` |

**`reasoning` 与 `token` 分开下发**：DeepSeek 的推理内容是思考过程，不能算进
最终答案；混进正文会让 `full_text` 变成一堆自言自语。

**`segment_break` 是“旁白 vs 正文”的分界点**：模型在调工具前常先写一句计划
（“我先确认数据边界……”），这句不是答案。每遇一次工具调用切一段并下发
`segment_break`，前端可把已渲染的旁白折叠进“思考过程”，`full_text` 只给真正的
答案段（取舍规则见 ``_pick_final``）。

## 多轮与上下文

两种模式二选一：

- **有状态**：只传 `conversation_id`（= checkpointer 的 thread_id），历史由
  InMemorySaver 自动续接；
- **无状态**：传 `history` 数组，每轮自带完整上下文（适合多实例部署）。

两者同时传时以 `history` 为准（显式优于隐式）。

## 已知缺口（P4 处理）

对话内容目前**只落日志，不落库**。``jac_conversation`` / ``jac_message`` 两张归档
表已由 ``core.app_lifecycle.init_databases()`` 建好，但 DAO 层尚未实现。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel, Field

from core import app_runtime
from core.chat_runtime import sse_headers
from core.text_sanitize import StreamSanitizer, strip_dsml
from prompts.tools import subagent_label, tool_label

logger = logging.getLogger("jac_s800.chat")
router = APIRouter(tags=["chat"])

# 单轮最多允许多少个 LangGraph 步（含子 Agent 内部步数）。60 步足够跑
# 3 个子 Agent + 10 次工具调用；再高只会让失控循环烧更多钱。
RECURSION_LIMIT = 60
# 推给前端的工具输出/子 Agent 输出预览上限
_PREVIEW_CHARS = 600
_SUBAGENT_EMIT_CHARS = 2000

_INTENT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("spc", ("cpk", "ppk", "cp ", "过程能力", "控制图", "spc", "判异", "规格限", "超差")),
    ("anomaly", ("异常", "偏高", "偏低", "波动", "突变", "nok", "报警", "聚集")),
    ("trace", ("追溯", "追溯", "影响哪些", "哪批", "批次", "召回", "上游", "供应商链路")),
    ("supplier", ("供应商", "来料", "iqc", "评级", "降级", "画像")),
    ("yield", ("良率", "缺陷", "不良", "返修", "报废", "缺陷码")),
    ("maintenance", ("预测维护", "健康分", "退化", "漂移", "什么时候坏", "保养", "维护")),
    ("oee", ("oee", "就绪度", "可用率", "性能", "产能损失", "设备综合效率")),
)


def detect_intent(query: str) -> str:
    """按关键词预判业务域（仅用于日志与用量标签，不参与推理）。"""
    q = (query or "").lower()
    for label, words in _INTENT_KEYWORDS:
        if any(w in q for w in words):
            return label
    return "unknown"


# ============================================================
# 请求/响应模型
# ============================================================
class ChatRequest(BaseModel):
    query: str = Field(..., description="用户问题")
    conversation_id: str | None = Field(None, description="会话 ID（= checkpointer thread_id）")
    thread_id: str | None = Field(None, description="conversation_id 的别名")
    history: list[dict[str, str]] | None = Field(
        None, description="无状态模式：历史消息 [{'role':'user'|'assistant','content':...}]"
    )


class ChatResponse(BaseModel):
    success: bool
    answer: str
    thread_id: str
    intent: str
    elapsed_ms: float
    tool_calls: list[str] = Field(default_factory=list)
    subagent_outputs: dict[str, str] = Field(default_factory=dict)
    debug_events: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None


# ============================================================
# 公共工具
# ============================================================
def _agent() -> Any:
    agent = app_runtime.resolve("agent")
    if agent is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "Agent 尚未初始化（create_deep_agent 装配失败或 LLM 密钥缺失）。"
                "请查看服务启动日志，或先访问 /health 确认 llm_key 检查项。"
            ),
        )
    return agent


def _thread_id(req: ChatRequest) -> str:
    return (req.conversation_id or req.thread_id or "").strip() or str(uuid.uuid4())


def _build_messages(req: ChatRequest) -> list[BaseMessage]:
    """组装本轮输入消息（history 存在时先铺历史）。"""
    messages: list[BaseMessage] = []
    for item in req.history or []:
        role = str(item.get("role", "")).lower()
        content = str(item.get("content", "") or "")
        if not content:
            continue
        if role in ("user", "human"):
            messages.append(HumanMessage(content=content))
        elif role in ("assistant", "ai"):
            messages.append(AIMessage(content=content))
    messages.append(HumanMessage(content=req.query))
    return messages


def _graph_config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}


def _preview(value: Any, limit: int = _PREVIEW_CHARS) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = text.replace("\n", " ").strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def _reasoning_of(chunk: Any) -> str:
    extra = getattr(chunk, "additional_kwargs", None)
    if isinstance(extra, dict):
        text = extra.get("reasoning_content")
        if text:
            return str(text)
    return str(getattr(chunk, "reasoning_content", "") or "")


def _tool_desc(name: str) -> str:
    return tool_label(name)


def _pick_final(current: str, segments: list[str]) -> str:
    """从"最后一段正文"与"历次旁白"中选出真正的答案。

    取舍规则：最后一段足够长（≥40 字）就是答案；否则取最长的一段——覆盖
    "先输出旁白 → 调工具 → 末尾只补一句确认"这种尾巴很短的情形。
    """
    cur = (current or "").strip()
    if len(cur) >= 40:
        return strip_dsml(cur)
    cands = [s.strip() for s in [*segments] if s and s.strip()]
    if not cands:
        return strip_dsml(cur)
    return strip_dsml(max(cands, key=len))


def _subagent_desc(name: str) -> str:
    return subagent_label(name)


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


async def _last_ai_text(agent: Any, config: dict[str, Any]) -> str:
    """从最终状态里取最后一条 AI 正文（astream_events 不直接返回 messages）。"""
    try:
        state = await agent.aget_state(config)
        messages = (state.values or {}).get("messages", []) if state else []
    except Exception as e:  # noqa: BLE001
        logger.warning("[chat] 读取最终状态失败 | %s: %s", type(e).__name__, e)
        return ""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage) and isinstance(msg.content, str) and msg.content.strip():
            return msg.content
    return ""


# ============================================================
# POST /chat —— 一次性返回
# ============================================================
@router.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    """非流式对话：等 Agent 跑完一次性返回。

    适合脚本/批处理调用；需要实时进度请用 ``POST /chat/stream``。
    """
    t0 = time.monotonic()
    thread_id = _thread_id(req)
    intent = detect_intent(req.query)
    logger.info("[chat] 收到请求 | thread_id=%s intent=%s query_len=%d", thread_id, intent, len(req.query or ""))

    agent = _agent()
    messages = _build_messages(req)
    config = _graph_config(thread_id)

    tool_calls: list[str] = []
    subagents: dict[str, str] = {}
    debug: list[dict[str, Any]] = []
    active_sub: str | None = None
    sub_buf: list[str] = []

    try:
        async for event in agent.astream_events({"messages": messages}, config=config, version="v2"):
            kind = event.get("event", "")
            name = event.get("name", "")
            data = event.get("data", {}) or {}
            if kind == "on_chat_model_start":
                debug.append({"event": kind, "subagent": active_sub})
            elif kind == "on_tool_start":
                payload = data.get("input") or {}
                debug.append({"event": kind, "name": name, "input": _preview(payload, 200)})
                tool_calls.append(name)
                if name == "task" and isinstance(payload, dict):
                    active_sub = str(payload.get("subagent_type") or "") or None
                    sub_buf = []
            elif kind == "on_tool_end":
                out = data.get("output")
                debug.append({"event": kind, "name": name, "output": _preview(out, 200)})
                if name == "task" and active_sub:
                    text = strip_dsml("".join(sub_buf).strip())
                    if text:
                        subagents[active_sub] = text
                    debug.append({"event": "subagent_end", "name": active_sub, "output_len": len(text)})
                    active_sub, sub_buf = None, []
            elif kind == "on_chat_model_stream":
                chunk = data.get("chunk")
                if chunk is None:
                    continue
                if active_sub:
                    text = _reasoning_of(chunk) + str(getattr(chunk, "content", "") or "")
                    if text:
                        sub_buf.append(text)
    except asyncio.CancelledError:
        raise
    except GraphRecursionError:
        logger.warning("[chat] 步数耗尽，降级返回已生成内容 | thread_id=%s", thread_id)
        answer = strip_dsml(await _last_ai_text(agent, config)) or "（分析未完成：本轮步数耗尽，请把问题拆小后重试。）"
        elapsed = (time.monotonic() - t0) * 1000
        return ChatResponse(
            success=True, answer=answer, thread_id=thread_id, intent=intent,
            elapsed_ms=round(elapsed, 2), debug_events=debug,
            tool_calls=list(dict.fromkeys(tool_calls)), subagent_outputs=subagents,
            error="truncated: recursion_limit",
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("[chat] Agent 执行失败 | thread_id=%s", thread_id)
        elapsed = (time.monotonic() - t0) * 1000
        return ChatResponse(
            success=False, answer="", thread_id=thread_id, intent=intent,
            elapsed_ms=round(elapsed, 2), error=f"{type(e).__name__}: {e}",
            debug_events=debug,
        )

    answer = await _last_ai_text(agent, config)
    answer = strip_dsml(answer)
    if not answer:
        answer = "（未生成有效回复。请检查服务日志或缩短问题后重试。）"
        logger.warning("[chat] 未取到有效回复 | thread_id=%s", thread_id)

    elapsed = (time.monotonic() - t0) * 1000
    logger.info(
        "[chat] 完成 | thread_id=%s intent=%s elapsed=%.0fms tools=%d subagents=%s answer_len=%d",
        thread_id, intent, elapsed, len(tool_calls), list(subagents), len(answer),
    )
    return ChatResponse(
        success=True,
        answer=answer,
        thread_id=thread_id,
        intent=intent,
        elapsed_ms=round(elapsed, 2),
        tool_calls=list(dict.fromkeys(tool_calls)),
        subagent_outputs=subagents,
        debug_events=debug,
    )


# ============================================================
# POST /chat/stream —— SSE 流式
# ============================================================
@router.post("/chat/stream")
async def chat_stream(req: ChatRequest, request: Request):
    """SSE 流式对话。事件协议见模块 docstring。"""
    agent = _agent()  # 提前 503，避免 SSE 已经开始才报错
    thread_id = _thread_id(req)
    intent = detect_intent(req.query)
    logger.info("[chat/stream] 收到请求 | thread_id=%s intent=%s query_len=%d",
                thread_id, intent, len(req.query or ""))

    async def _gen() -> AsyncIterator[str]:
        t0 = time.monotonic()
        tool_calls: list[str] = []
        subagents: dict[str, str] = {}
        active_sub: str | None = None
        sub_buf: list[str] = []
        assembled: list[str] = []
        # 工具调用之前的正文是"旁白"（模型的计划说明），不是最终答案。每遇到一次工具
        # 调用就切一段，结束时只把最后一段（或最长一段）作为答案，避免
        # "我先确认数据边界……# 完整报告" 这种旁白粘到正文开头的糊状输出。
        segments: list[str] = []
        # 逐 token 清洗 DeepSeek 原生工具调用标记；必须是有状态的对象，
        # 因为标记会被切成跨 token 的碎片（详见 core/text_sanitize.py）。
        san = StreamSanitizer()
        token_count = 0
        tool_count = 0
        llm_calls = 0
        tool_started_at: dict[str, float] = {}

        def _elapsed_ms() -> float:
            return round((time.monotonic() - t0) * 1000, 2)

        try:
            yield _sse({"type": "status", "phase": "thinking",
                        "message": f"已接收问题，正在规划分析路径（业务域预判：{intent}）...",
                        "thread_id": thread_id, "timestamp": time.time()})

            async for event in agent.astream_events(
                {"messages": _build_messages(req)}, config=_graph_config(thread_id), version="v2"
            ):
                if await request.is_disconnected():
                    logger.info("[chat/stream] 客户端断开 | thread_id=%s", thread_id)
                    return

                kind = event.get("event", "")
                name = event.get("name", "")
                data = event.get("data", {}) or {}

                if kind == "on_chat_model_start":
                    llm_calls += 1
                    if not active_sub:
                        yield _sse({"type": "log",
                                    "message": f"LLM 第 {llm_calls} 次推理开始",
                                    "elapsed_ms": _elapsed_ms()})

                elif kind == "on_tool_start":
                    if assembled:
                        segments.append("".join(assembled))
                        assembled = []
                        yield _sse({"type": "segment_break", "reason": "tool_call",
                                    "segment_index": len(segments),
                                    "elapsed_ms": _elapsed_ms()})
                    tool_count += 1
                    payload = data.get("input") or {}
                    tool_calls.append(name)
                    tool_started_at[name] = time.monotonic()

                    if name == "task" and isinstance(payload, dict):
                        active_sub = str(payload.get("subagent_type") or "") or None
                        sub_buf = []
                        if active_sub:
                            logger.info("[chat/stream] subagent_start | thread_id=%s subagent=%s",
                                        thread_id, active_sub)
                            yield _sse({"type": "subagent_start", "subagent_name": active_sub,
                                        "description": _subagent_desc(active_sub),
                                        "elapsed_ms": _elapsed_ms()})
                            yield _sse({"type": "status", "phase": "subagent",
                                        "message": _subagent_desc(active_sub),
                                        "subagent_name": active_sub})
                    else:
                        yield _sse({"type": "tool_start", "tool_name": name,
                                    "description": _tool_desc(name),
                                    "input": _preview(payload, 300),
                                    "elapsed_ms": _elapsed_ms()})
                        yield _sse({"type": "status", "phase": "tooling",
                                    "message": _tool_desc(name), "tool_name": name})

                elif kind == "on_tool_end":
                    out = data.get("output")
                    started = tool_started_at.pop(name, None)
                    lasted = round((time.monotonic() - started) * 1000, 2) if started else None

                    if name == "task" and active_sub:
                        text = "".join(sub_buf).strip()
                        if text:
                            subagents[active_sub] = strip_dsml(text)
                        logger.info("[chat/stream] subagent_end | thread_id=%s subagent=%s len=%d",
                                    thread_id, active_sub, len(text))
                        yield _sse({"type": "subagent_end", "subagent_name": active_sub,
                                    "output": text[:_SUBAGENT_EMIT_CHARS],
                                    "output_length": len(text),
                                    "elapsed_ms": _elapsed_ms()})
                        yield _sse({"type": "status", "phase": "subagent_done",
                                    "message": f"子 Agent「{active_sub}」分析完成",
                                    "subagent_name": active_sub})
                        active_sub, sub_buf = None, []
                    else:
                        logger.info("[chat/stream] tool_end | thread_id=%s tool=%s", thread_id, name)
                        yield _sse({"type": "tool_end", "tool_name": name,
                                    "output": _preview(out),
                                    "elapsed_ms": lasted,
                                    "timestamp": time.time()})

                elif kind == "on_chat_model_stream":
                    chunk = data.get("chunk")
                    if chunk is None:
                        continue
                    reasoning = _reasoning_of(chunk)
                    if reasoning:
                        if active_sub:
                            sub_buf.append(reasoning)
                        else:
                            yield _sse({"type": "reasoning", "content": reasoning,
                                        "elapsed_ms": _elapsed_ms()})
                    content = getattr(chunk, "content", None)
                    if not content:
                        continue
                    text = str(content)
                    if active_sub:
                        sub_buf.append(text)
                        continue
                    clean = san.feed(text)
                    if not clean:
                        continue
                    if token_count == 0:
                        yield _sse({"type": "status", "phase": "generating",
                                    "message": "正在生成分析结论..."})
                    token_count += 1
                    assembled.append(clean)
                    yield _sse({"type": "token", "content": clean, "elapsed_ms": _elapsed_ms()})

            elapsed = _elapsed_ms()
            tail = san.flush()
            if tail:
                assembled.append(tail)
                yield _sse({"type": "token", "content": tail, "elapsed_ms": _elapsed_ms()})
            full_text = _pick_final("".join(assembled), segments)
            if not full_text:
                full_text = strip_dsml(await _last_ai_text(agent, _graph_config(thread_id)))
            if not full_text:
                full_text = "（未生成有效回复。请检查服务日志或缩短问题后重试。）"

            logger.info(
                "[chat/stream] 完成 | thread_id=%s elapsed=%.0fms tokens=%d llm_calls=%d "
                "tools=%d subagents=%s",
                thread_id, elapsed, token_count, llm_calls, tool_count, list(subagents),
            )
            yield _sse({"type": "log",
                        "message": f"完成 | 耗时 {elapsed:.0f}ms · LLM {llm_calls} 次 · "
                                   f"工具 {tool_count} 次 · 子Agent {len(subagents)} 个"})
            yield _sse({"type": "full_text", "text": full_text})
            counts: dict[str, int] = {}
            for name in tool_calls:
                counts[name] = counts.get(name, 0) + 1
            yield _sse({
                "type": "done", "thread_id": thread_id, "intent": intent,
                "elapsed_ms": elapsed, "token_count": token_count,
                "llm_calls": llm_calls, "tool_calls": list(counts),
                "tool_call_counts": counts, "segments": len(segments),
                "subagent_outputs": subagents, "timestamp": time.time(),
            })

        except asyncio.CancelledError:
            logger.info("[chat/stream] 请求被取消 | thread_id=%s", thread_id)
            raise
        except GraphRecursionError:
            # 步数耗尽（通常是模型在预算用尽后还在反复调工具）。**不能丢已生成的内容**：
            # 把已经拼好的正文作为最终答案下发，并标记 truncated，前端可以提示"未完成"。
            logger.warning("[chat/stream] 步数耗尽，降级返回已生成内容 | thread_id=%s", thread_id)
            elapsed = _elapsed_ms()
            partial = _pick_final(strip_dsml("".join(assembled) + san.flush()), segments)
            if not partial:
                partial = "（分析未完成：本轮步数耗尽。请把问题拆小后重试，例如先只问某一个点位或某一批次。）"
            yield _sse({"type": "full_text", "text": partial})
            yield _sse({"type": "done", "thread_id": thread_id, "intent": intent,
                        "elapsed_ms": elapsed, "truncated": True,
                        "tool_calls": list(dict.fromkeys(tool_calls)),
                        "subagent_outputs": subagents})
        except Exception as e:  # noqa: BLE001
            logger.exception("[chat/stream] 执行失败 | thread_id=%s", thread_id)
            yield _sse({
                "type": "error", "kind": "agent_error",
                "error": f"{type(e).__name__}: {e}",
                "hint": "如为鉴权错误请检查 .env 的 LLM_API_KEY；如为超时请缩小问题范围。",
                "elapsed_ms": _elapsed_ms(), "thread_id": thread_id,
            })
            yield _sse({"type": "done", "thread_id": thread_id, "intent": intent,
                        "elapsed_ms": _elapsed_ms(), "tool_calls": list(dict.fromkeys(tool_calls)),
                        "subagent_outputs": subagents, "error": True})

    headers = sse_headers()
    return StreamingResponse(_gen(), media_type="text/event-stream", headers=headers)


# ============================================================
# 辅助端点
# ============================================================
@router.get("/chat/health")
def chat_health():
    """对话子系统就绪状态（比 /health 更聚焦：只看 agent 能不能跑）。"""
    agent = app_runtime.resolve("agent")
    return JSONResponse(
        {
            "ok": agent is not None,
            "agent_ready": agent is not None,
            "agent_type": type(agent).__name__ if agent is not None else None,
            "model": app_runtime.resolve("LLM_MODEL", None),
        }
    )
