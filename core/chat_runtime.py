# -*- coding: utf-8 -*-
"""core.chat_runtime —— Agent 运行期原语（对话链路的单一真相源）。

原先这些函数散落在 ``routes/chat_routes.py``（模块私有）。``/api/v1/qa/*``
同样需要「取 agent / 造 thread_id / 组消息 / 装配 graph config / 收事件」，
如果复制一份就会出现两套 ``RECURSION_LIMIT``、两套 SSE 帧格式、两套
「旁白 vs 正文」取舍规则 —— 前端必须在两种口径间做兼容，是纯负担。

因此本模块上收为**公共原语**，``chat_routes`` 与 ``qa_routes`` 都从这里取。

## 分层

    本模块（core.chat_runtime）      纯运行期：不碰路由、不碰请求模型
      ├── routes/chat_routes.py      旧接口（无前缀，保持向后兼容）
      └── routes/api_v1/qa_routes.py 新接口（/api/v1/qa/ask, /stream）

``ChatRequest`` / ``QaAskRequest`` 各自的 pydantic 模型留在各自路由里，
本模块只接受 ``history: list[dict]`` + ``query: str`` 这类无框架耦合的入参。

## 关键常量

``RECURSION_LIMIT = 60``：单轮最多 60 个 LangGraph 步（含子 Agent 内部步数）。
够跑 3 个子 Agent + 10 次工具调用；再高只会让失控循环烧更多钱。
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Iterable, Sequence

from fastapi import HTTPException
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.errors import GraphRecursionError

from core import app_runtime
from core.locale import language_instruction
from core.text_sanitize import strip_dsml
from prompts.tools import subagent_label, tool_label

logger = logging.getLogger("jac_s800.chat_runtime")

__all__ = [
    "RECURSION_LIMIT",
    "PREVIEW_CHARS",
    "SUBAGENT_EMIT_CHARS",
    "TABLE_KEEP_ROWS",
    "EventType",
    "AgentRun",
    "detect_intent",
    "resolve_agent",
    "agent_or_raise",
    "resolve_thread_id",
    "build_messages",
    "graph_config",
    "preview",
    "clip_result_rows",
    "tool_failed",
    "model_name",
    "reasoning_of",
    "tool_desc",
    "subagent_desc",
    "pick_final",
    "sse",
    "last_ai_text",
    "collect_run",
    "iter_events",
]

# 单轮最多允许多少个 LangGraph 步（含子 Agent 内部步数）
RECURSION_LIMIT = 60

#: 推给前端的工具输出预览上限
PREVIEW_CHARS = 600
#: 子 Agent 输出下发上限（超出截断，避免单帧 SSE 过大）
SUBAGENT_EMIT_CHARS = 2000
#: markdown 表格预览保留的数据行数（表头 + 分隔行之外）
TABLE_KEEP_ROWS = 3


class EventType:
    """``/api/v1/qa/stream`` 的 SSE 事件类型（单一真相源）。

    帧格式 ``data: {json}\\n\\n``，**不写 ``event:`` 行** —— 类型放在 JSON 的
    ``type`` 字段里，浏览器只需一个 ``onmessage`` 处理器。

    顺序硬保证（``tests/test_qa_stream_timeline.py`` 盯着）：

    * ``start`` 是第一帧，``at_ms == 0``
    * ``done`` 是最后一帧
    * ``usage`` → ``message`` → ``done``
    * 每个 ``tool_start`` 都有同 ``step_id`` 的 ``tool_end`` 与收口 ``step``
    """

    START = "start"
    STEP = "step"
    TOKEN = "token"
    TOOL_START = "tool_start"
    TOOL_END = "tool_end"
    SUBAGENT_START = "subagent_start"
    SUBAGENT_END = "subagent_end"
    USAGE = "usage"
    MESSAGE = "message"
    ERROR = "error"
    DONE = "done"
    HEARTBEAT = "heartbeat"
    META = "meta"


#: 工具输出「失败」前缀。命中即 ``tool_end.ok = False``，前端把它标红。
_FAIL_PREFIXES = ("技能执行失败", "SQL 被拒绝", "数据库执行失败", "tool_error")

#: 业务域关键词。只用于日志/用量标签与前端「当前在查什么」的提示，
#: **不参与推理**（真正的域判定由主提示词的派单表决定）。
_INTENT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("spc", ("cpk", "ppk", "cp ", "过程能力", "控制图", "spc", "判异", "规格限", "超差")),
    ("anomaly", ("异常", "偏高", "偏低", "波动", "突变", "nok", "报警", "聚集")),
    ("trace", ("追溯", "影响哪些", "哪批", "批次", "召回", "上游", "供应商链路")),
    ("supplier", ("供应商", "来料", "iqc", "评级", "降级", "画像")),
    ("yield", ("良率", "缺陷", "不良", "返修", "报废", "缺陷码")),
    ("maintenance", ("预测维护", "健康分", "退化", "漂移", "什么时候坏", "保养", "维护")),
    ("oee", ("oee", "就绪度", "可用率", "性能", "产能损失", "设备综合效率")),
)


# ============================================================
# 意图预判
# ============================================================
def detect_intent(query: str) -> str:
    """按关键词预判业务域（仅用于日志与用量标签，不参与推理）。"""
    q = (query or "").lower()
    for label, words in _INTENT_KEYWORDS:
        if any(w in q for w in words):
            return label
    return "unknown"


# ============================================================
# Agent 获取
# ============================================================
def resolve_agent() -> Any | None:
    """取装配好的 deep agent；未就绪返回 ``None``（不抛异常）。"""
    try:
        return app_runtime.resolve("agent")
    except Exception:  # noqa: BLE001 - app_runtime 未初始化也不该炸
        return None


def agent_or_raise() -> Any:
    """取 deep agent；未就绪时抛 HTTP 503。

    用 ``HTTPException`` 而不是 ``ApiError``：``/chat`` 这条旧链路没有
    ``/api/v1`` 的错误包络处理器，且前端对 503 + ``detail`` 已有兼容。
    ``/api/v1/qa/*`` 会在自己那层把 503 再包一层 ``AGENT_UNAVAILABLE`` 包络。
    """
    agent = resolve_agent()
    if agent is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "Agent 尚未初始化（create_deep_agent 装配失败或 LLM 密钥缺失）。"
                "请查看服务启动日志，或先访问 /health 确认 llm_key 检查项。"
            ),
        )
    return agent


# ============================================================
# 请求编排
# ============================================================
def resolve_thread_id(*candidates: str | None) -> str:
    """取第一个非空候选作为 thread_id，全空则生成 UUID。"""
    for item in candidates:
        text = (item or "").strip()
        if text:
            return text
    return str(uuid.uuid4())


def build_messages(history: Sequence[dict[str, Any]] | None, query: str) -> list[BaseMessage]:
    """组装本轮输入消息（``history`` 存在时先铺历史，最后追加当前问题）。

    英文界面下把语言指令**追加到本轮问题末尾**：``create_deep_agent`` 的系统提示词
    在进程启动时就固化了，逐请求改它得重建 agent（很贵且会丢 checkpointer 前缀）；
    追加在尾部同样生效，且不影响提示词前缀缓存。
    """
    messages: list[BaseMessage] = []
    for item in history or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role", "")).lower()
        content = str(item.get("content", "") or "")
        if not content:
            continue
        if role in ("user", "human"):
            messages.append(HumanMessage(content=content))
        elif role in ("assistant", "ai"):
            messages.append(AIMessage(content=content))
    text = str(query or "")
    instruction = language_instruction()
    if instruction:
        text = f"{text}\n\n{instruction}" if text else instruction
    messages.append(HumanMessage(content=text))
    return messages


def graph_config(thread_id: str, *, recursion_limit: int = RECURSION_LIMIT) -> dict[str, Any]:
    """LangGraph 运行配置（checkpointer 按 ``thread_id`` 续接历史）。"""
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": int(recursion_limit),
    }


# ============================================================
# 事件 / 文本工具
# ============================================================
def preview(value: Any, limit: int = PREVIEW_CHARS) -> str:
    """把任意工具输出压成单行短预览（供 ``tool_end`` 事件与 debug_events）。

    两个降噪处理，否则前端「返回」里全是一层转义噪声：

    * ``ToolMessage`` 先拆出 ``content``——直接 ``json.dumps(message)`` 会得到
      ``"content='{\\"ok\\": true...'"`` 这种东西；
    * 内容是 JSON 文本时重新压成紧凑 JSON（原始串往往带换行和缩进）。
    """
    content = getattr(value, "content", None)
    if content is not None:
        value = content
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in ("{", "["):
            try:
                text = json.dumps(json.loads(text), ensure_ascii=False, separators=(",", ":"))
            except (ValueError, TypeError):
                pass
    else:
        text = json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")


def reasoning_of(chunk: Any) -> str:
    """取 chunk 的推理内容（DeepSeek ``reasoning_content``，本项目默认关闭）。"""
    extra = getattr(chunk, "additional_kwargs", None)
    if isinstance(extra, dict):
        text = extra.get("reasoning_content")
        if text:
            return str(text)
    return str(getattr(chunk, "reasoning_content", "") or "")


def clip_result_rows(value: Any, limit: int = 400) -> str:
    """工具返回预览：**保留表格结构**，表格只留表头 + 分隔行 + 3 行明细。

    与 :func:`preview` 的区别：``preview`` 把换行压成一空格，用于日志与
    ``tool_end.output`` 的单行场景；本函数保留换行，供前端「执行过程 → 返回」
    渲染成可读的 markdown 表格。非表格内容仍压成单行并截断到 ``limit``。
    """
    content = getattr(value, "content", None)
    if content is not None:
        value = content
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    lines = (text or "").strip().splitlines()
    rows = [i for i, line in enumerate(lines) if line.strip().startswith("|")]
    if len(rows) >= 2:
        data_rows = len(rows) - 2  # 去掉表头与 ``| --- |`` 分隔行
        keep = rows[: 2 + TABLE_KEEP_ROWS]
        body = lines[rows[0] : keep[-1] + 1]
        hidden = data_rows - TABLE_KEEP_ROWS
        if hidden > 0:
            body.append(f"… 另有 {hidden} 行明细已省略")
        return "\n".join(body)
    # 非表格：压成单行再截断（``" ".join(text)`` 会把字符逐个拆开，绝不能用）
    flat = " ".join((text or "").split())
    return flat[:limit] + ("…" if len(flat) > limit else "")


def tool_failed(output: Any) -> bool:
    """工具输出是否代表失败（``tool_end.ok`` 的判定）。

    只看前缀，不做关键词全文匹配 —— 否则「该表没有执行失败记录」这种正常
    结论会被误判成失败。工具返回 JSON 时优先读 ``ok`` 字段。
    """
    content = getattr(output, "content", None)
    if content is not None:
        output = content
    if isinstance(output, dict):
        return output.get("ok") is False
    text = str(output or "").strip()
    if text[:1] == "{":
        try:
            payload = json.loads(text)
        except (ValueError, TypeError):
            payload = None
        if isinstance(payload, dict) and payload.get("ok") is False:
            return True
    return text.startswith(_FAIL_PREFIXES)


def model_name() -> str:
    """当前主模型名（``llm_config.json`` 的 ``model``）；取不到给占位。"""
    try:
        from core import llm_runtime

        return str(getattr(llm_runtime, "LLM_MODEL", "") or "unknown")
    except Exception:  # noqa: BLE001 - 只为 start 帧的展示字段，失败不该影响提问
        return "unknown"


def tool_desc(name: str) -> str:
    """工具调用的描述（``prompts.tools.tool_label``，按请求语言切换）。"""
    return tool_label(name)


def subagent_desc(name: str) -> str:
    """子 Agent 派发的描述（``prompts.tools.subagent_label``，按请求语言切换）。"""
    return subagent_label(name)


def pick_final(current: str, segments: Iterable[str]) -> str:
    """从「最后一段正文」与「历次旁白」中选出真正的答案。

    取舍规则：最后一段足够长（≥40 字）就是答案；否则取最长的一段 —— 覆盖
    「先输出旁白 → 调工具 → 末尾只补一句确认」这种尾巴很短的情形。
    """
    cur = (current or "").strip()
    if len(cur) >= 40:
        return strip_dsml(cur)
    cands = [s.strip() for s in segments if s and s.strip()]
    if not cands:
        return strip_dsml(cur)
    return strip_dsml(max(cands, key=len))


def sse(payload: dict[str, Any]) -> str:
    """SSE 单帧（``data: {json}\\n\\n``）。所有流式接口共用此格式。"""
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def sse_headers() -> dict[str, str]:
    """流式接口统一响应头。**所有** ``text/event-stream`` 端点都必须用它。

    ``Content-Encoding: identity`` 是必须的，不是可选优化：
    ``server.py`` 全局挂了 ``GZipMiddleware``，而 Starlette 的 gzip 是在 zlib 层
    压缩的——它只在内部缓冲攒够若干 KB 时才吐一次。SSE 的单帧只有几十字节，
    于是浏览器会在"正在连接…"上干等十几秒，然后**一次性刷出整段回答**，流式
    完全失效（实测：不带此头时 0 帧增量、带此头时 200 ms 一帧连续增长）。
    Starlette 的 GZipResponder 见到响应已带 ``content-encoding`` 就原样透传，
    所以显式声明 identity 即可绕过压缩。
    """
    return {
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        # 关掉 nginx / 反代的缓冲，否则 token 一样会被攒成一坨
        "X-Accel-Buffering": "no",
        # 绕过 GZipMiddleware（见上方说明），保住逐帧到达
        "Content-Encoding": "identity",
    }


async def last_ai_text(agent: Any, config: dict[str, Any]) -> str:
    """从最终 state 里取最后一条 AI 正文（``astream_events`` 不直接返回 messages）。"""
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


async def iter_events(agent: Any, messages: list[BaseMessage], config: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
    """``astream_events(v2)`` 的薄包装（统一 version，便于以后换 v3）。"""
    async for event in agent.astream_events({"messages": messages}, config=config, version="v2"):
        yield event


# ============================================================
# 一次性收集（非流式调用方使用）
# ============================================================
@dataclass
class AgentRun:
    """一次完整 Agent 运行的产物。字段名与 ``ChatResponse`` / ``QaAskResponse`` 对齐。"""

    answer: str = ""
    thread_id: str = ""
    intent: str = "unknown"
    elapsed_ms: float = 0.0
    tool_calls: list[str] = field(default_factory=list)
    subagents: dict[str, str] = field(default_factory=dict)
    debug_events: list[dict[str, Any]] = field(default_factory=list)
    charts: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    truncated: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "thread_id": self.thread_id,
            "intent": self.intent,
            "elapsed_ms": self.elapsed_ms,
            "tool_calls": list(self.tool_calls),
            "subagents": dict(self.subagents),
            "charts": list(self.charts),
            "error": self.error,
            "truncated": self.truncated,
        }


async def collect_run(
    agent: Any,
    messages: list[BaseMessage],
    config: dict[str, Any],
    *,
    thread_id: str,
    intent: str = "unknown",
) -> AgentRun:
    """跑完一轮对话并收集元数据（不落库、不推流）。

    异常一律转成 ``AgentRun.error``，**不向上抛** —— 调用方（``/qa/ask``）
    需要在失败时依然返回 ``thread_id`` 与已产生的工具轨迹。
    """
    t0 = time.monotonic()
    run = AgentRun(thread_id=thread_id, intent=intent)
    active_sub: str | None = None
    sub_buf: list[str] = []
    llm_rounds = 0
    logger.info(
        "[collect_run] 开始 | thread_id=%s intent=%s messages=%d",
        thread_id, intent, len(messages),
    )

    try:
        async for event in iter_events(agent, messages, config):
            kind = event.get("event", "")
            name = event.get("name", "")
            data = event.get("data", {}) or {}
            if kind == "on_chat_model_start":
                if not active_sub:
                    llm_rounds += 1
                run.debug_events.append({"event": kind, "subagent": active_sub})
            elif kind == "on_tool_start":
                payload = data.get("input") or {}
                run.debug_events.append({"event": kind, "name": name, "input": preview(payload, 200)})
                run.tool_calls.append(name)
                logger.debug(
                    "[collect_run] tool_start | thread_id=%s tool=%s input=%s",
                    thread_id, name, preview(payload, 200),
                )
                if name == "task" and isinstance(payload, dict):
                    active_sub = str(payload.get("subagent_type") or "") or None
                    sub_buf = []
                    logger.info(
                        "[collect_run] 子 Agent 开始 | thread_id=%s subagent=%s",
                        thread_id, active_sub,
                    )
            elif kind == "on_tool_end":
                out = data.get("output")
                run.debug_events.append({"event": kind, "name": name, "output": preview(out, 200)})
                logger.debug(
                    "[collect_run] tool_end | thread_id=%s tool=%s output=%s",
                    thread_id, name, preview(out, 200),
                )
                if name == "render_ts_chart":
                    try:
                        from services import ts_chart  # noqa: PLC0415

                        chart = ts_chart.chart_artifact(name, out)
                    except Exception:  # noqa: BLE001 - 同步链路图表失败不拖垮答复
                        chart = None
                    if chart and all(c.get("id") != chart.get("id") for c in run.charts):
                        run.charts.append(chart)
                if name == "task" and active_sub:
                    text = strip_dsml("".join(sub_buf).strip())
                    if text:
                        run.subagents[active_sub] = text
                    run.debug_events.append({"event": "subagent_end", "name": active_sub, "output_len": len(text)})
                    logger.info(
                        "[collect_run] 子 Agent 完成 | thread_id=%s subagent=%s answer_len=%d",
                        thread_id, active_sub, len(text),
                    )
                    active_sub, sub_buf = None, []
            elif kind == "on_chat_model_stream":
                chunk = data.get("chunk")
                if chunk is None or not active_sub:
                    continue
                text = reasoning_of(chunk) + str(getattr(chunk, "content", "") or "")
                if text:
                    sub_buf.append(text)
    except GraphRecursionError:
        logger.warning("[collect_run] 步数耗尽，降级返回已生成内容 | thread_id=%s", thread_id)
        run.truncated = True
        run.error = "truncated: recursion_limit"
        run.answer = strip_dsml(await last_ai_text(agent, config)) or "（分析未完成：本轮步数耗尽，请把问题拆小后重试。）"
        run.elapsed_ms = round((time.monotonic() - t0) * 1000, 2)
        run.tool_calls = list(dict.fromkeys(run.tool_calls))
        return run
    except Exception as e:  # noqa: BLE001
        logger.exception("[collect_run] Agent 执行失败 | thread_id=%s", thread_id)
        run.error = f"{type(e).__name__}: {e}"
        run.elapsed_ms = round((time.monotonic() - t0) * 1000, 2)
        return run

    answer = strip_dsml(await last_ai_text(agent, config))
    if not answer:
        answer = "（未生成有效回复。请检查服务日志或缩短问题后重试。）"
        logger.warning("[collect_run] 未取到有效回复 | thread_id=%s", thread_id)
    run.answer = answer
    run.elapsed_ms = round((time.monotonic() - t0) * 1000, 2)
    run.tool_calls = list(dict.fromkeys(run.tool_calls))
    logger.info(
        "[collect_run] 完成 | thread_id=%s intent=%s elapsed=%.0fms tools=%d "
        "subagents=%s llm_rounds=%d answer_len=%d",
        thread_id, intent, run.elapsed_ms, len(run.tool_calls),
        list(run.subagents), llm_rounds, len(answer),
    )
    return run
