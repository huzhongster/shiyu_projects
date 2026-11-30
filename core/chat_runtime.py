# -*- coding: utf-8 -*-
"""对话运行时：SSE 事件流、时间线装配、非流式兜底。

事件模型（**13 种**，前端只依赖这 13 种）
----------------------------------------
===============  ==========================================================
``start``        流开始：thread_id / model / at_ms
``step``         执行过程条目（``state=running|done``），用于「执行过程」面板
``token``        增量文本（``reset=true`` 表示撤回上一轮已推送的旁白）
``tool_start``   工具开始（``step_id`` / ``name`` / ``args`` 摘要）
``tool_end``     工具结束（``ok`` / ``preview`` / ``duration_ms``）
``subagent_start`` 子代理开始（``name`` / ``description``）
``subagent_end``   子代理结束（``ok`` / ``duration_ms``）
``usage``        token 用量
``message``      最终整段答复（前端用它纠正累积误差）
``error``        错误（``code`` / ``message`` / ``hint``）
``done``         流正常结束
``heartbeat``    空闲心跳（防代理超时断流）
``meta``         附加元信息（技能命中、线程恢复等）
===============  ==========================================================

两个实现约束（踩过坑，别改回去）：

1. ``run_id`` 在 ``astream_events`` 里是**节点级**的，同一个节点内启动的多个
   工具共用一个 ``run_id``，不能用来配对 start/end。这里按 **工具名 + 到达
   顺序** 做 FIFO 配对（``_Pending``）。
2. ``on_chat_model_start`` 发生在**真正发请求之前**，所以该事件的时间差是
   「上一事件到本次请求发起」的间隔，不代表模型耗时。于是把 step 先以
   ``running`` 推出，等下一个事件到达时再结算，中间不插入空 step。
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections import defaultdict
from typing import Any, AsyncIterator, Iterable

__all__ = [
    "EventType",
    "RECURSION_LIMIT",
    "sse_headers",
    "sse_pack",
    "stream_answer",
    "collect_answer",
    "summarize_args",
    "clip_result_rows",
]

SSE_MEDIA_TYPE = "text/event-stream"

#: 单轮最多多少个 LangGraph 步。
#:
#: 60 太紧：一次请求可能并行派 2~4 个子代理，每个子代理自己是 ReAct 循环
#: （最长的排查工作流 7 步），再加上主代理的多轮调度，很容易撞上限被截断，
#: 前端看到的是一条被砍断的答复。这个值只是防跑飞的护栏，放宽到 120。
RECURSION_LIMIT = 120


class EventType:
    """事件名常量（与前端契约一一对应）。"""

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

    #: 全部事件名，测试用它断言前端契约没有漏项。
    ALL = (
        "start", "step", "token", "tool_start", "tool_end",
        "subagent_start", "subagent_end", "usage", "message", "error",
        "done", "heartbeat", "meta",
    )


def sse_headers() -> dict[str, str]:
    """SSE 必须关掉反向代理缓冲，否则前端要等整段结束才收到内容。"""
    return {
        "Content-Type": f"{SSE_MEDIA_TYPE}; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }


def sse_pack(event: dict[str, Any]) -> str:
    """``data: {json}\\n\\n``。不写 ``event:`` 行 —— 类型放在 JSON 的 ``type``
    字段里，前端只需一个 ``onmessage``，避免 EventSource 的命名事件坑。"""
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


def summarize_args(args: Any, limit: int = 160) -> str:
    if args is None:
        return ""
    if isinstance(args, str):
        text = args
    else:
        try:
            text = json.dumps(args, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(args)
    return text if len(text) <= limit else text[:limit] + "…"


#: 工具返回里最多保留几行表格数据（表头 + 分隔行之外的数据行）
PREVIEW_MAX_ROWS = 3
#: 非表格返回的字符上限
PREVIEW_MAX_CHARS = 400

_TABLE_SEP_CELL = re.compile(r"^:?-{2,}:?$")


def _is_table_separator(line: str) -> bool:
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    cells = [cell for cell in cells if cell]
    return bool(cells) and all(_TABLE_SEP_CELL.match(cell) for cell in cells)


def clip_result_rows(text: Any, *, max_rows: int = PREVIEW_MAX_ROWS,
                     max_chars: int = PREVIEW_MAX_CHARS) -> str:
    """工具返回预览脱敏：**不把结果集明细整段塞给前端**。

    `run_readonly_sql` / `run_sql_to_csv` 的返回是 Markdown 表格，一张明细表动辄
    几十行。原样截断会得到半张表（前端渲染出来像坏数据），用户真正需要的却是
    「跑通了没有、命中多少行、长什么样」。所以这里保留 表头 + 分隔行 + 前
    ``max_rows`` 行，其余折成一行「另有 N 行明细已省略」。

    不是表格的文本走原来的字符截断。
    """
    raw = "" if text is None else str(text)
    if not raw:
        return ""

    lines = raw.splitlines()
    header_at = -1
    for index in range(len(lines) - 1):
        if "|" in lines[index] and _is_table_separator(lines[index + 1]):
            header_at = index
            break

    if header_at < 0:
        return raw if len(raw) <= max_chars else raw[:max_chars] + "…"

    head = lines[: header_at + 2]                 # 表头 + 分隔行
    body_start = header_at + 2
    body_end = body_start
    while body_end < len(lines) and lines[body_end].strip() and "|" in lines[body_end]:
        body_end += 1

    rows = lines[body_start:body_end]
    tail = lines[body_end:]
    kept = rows[:max_rows]
    folded = [f"| … 另有 {len(rows) - len(kept)} 行明细已省略 |"] if len(rows) > len(kept) else []

    out = "\n".join([*head, *kept, *folded, *tail]).strip()
    return out if len(out) <= max_chars else out[:max_chars] + "…"


class _Pending:
    """按工具名做 FIFO 配对的栈。"""

    def __init__(self) -> None:
        self._bags: dict[str, list[dict[str, Any]]] = defaultdict(list)

    def push(self, name: str, item: dict[str, Any]) -> None:
        self._bags[name].append(item)

    def pop(self, name: str) -> dict[str, Any] | None:
        bag = self._bags.get(name)
        if not bag:
            return None
        return bag.pop(0)


def _node_of(event: dict[str, Any]) -> str:
    return str((event.get("metadata") or {}).get("langgraph_node") or "")


def _namespace_of(event: dict[str, Any]) -> str:
    """LangGraph 子图命名空间。顶层图为空串，子代理内部为 ``tools:<id>`` 之类。"""
    return str((event.get("metadata") or {}).get("checkpoint_ns") or "")


def _is_top_level(event: dict[str, Any]) -> bool:
    """顶层图的节点命名空间只有一层（``model:<task-id>``）。

    LangGraph 用 ``|`` 拼接嵌套子图的命名空间，出现 ``|`` 即子代理内部。
    """
    return "|" not in _namespace_of(event)


def _run_key(event: dict[str, Any]) -> str:
    """模型回合的唯一键。

    并行子代理会让多个模型回合的 token **交错**到达同一个事件流，共用一个
    缓冲区会把两段答案揉成乱码，所以必须按回合分开累积。

    不能用 ``event["run_id"]``：它在这里是**节点级**的，同一节点的多次模型
    调用（旁白轮 + 答案轮）共用一个 ``run_id``。``checkpoint_ns`` 里带 task
    id，每次调用都不同，才是真正的回合键。
    """
    return _namespace_of(event) or str(event.get("run_id") or "?")


def _message_text(payload: Any) -> str:
    """从 chunk / message 里抽纯文本（兼容 list-of-blocks）。"""
    content = getattr(payload, "content", payload)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") in {"text", "text_delta"}:
                    parts.append(str(block.get("text", "")))
            elif isinstance(block, str):
                parts.append(block)
        return "".join(parts)
    return ""


def _usage_of(message: Any) -> dict[str, Any] | None:
    usage = getattr(message, "usage_metadata", None)
    if isinstance(usage, dict) and usage:
        return {
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "total_tokens": usage.get("total_tokens"),
        }
    meta = getattr(message, "response_metadata", None) or {}
    token_usage = meta.get("token_usage") or meta.get("usage") or {}
    if token_usage:
        return {
            "input_tokens": token_usage.get("prompt_tokens"),
            "output_tokens": token_usage.get("completion_tokens"),
            "total_tokens": token_usage.get("total_tokens"),
        }
    return None


async def stream_answer(
    agent: Any,
    user_text: str,
    *,
    thread_id: str = "default",
    history: Iterable[dict[str, str]] | None = None,
    model_name: str = "",
    heartbeat_s: float = 15.0,
) -> AsyncIterator[dict[str, Any]]:
    """驱动 agent 并把事件规范化成 13 种之一。"""
    started = time.monotonic()

    try:  # 每轮重置技能调用预算，避免模型在同一问题上反复刷技能
        from subagents.tools.skill_tools import reset_skill_budget

        reset_skill_budget()
    except Exception:  # noqa: BLE001 - 预算只是护栏，失败不影响主流程
        pass

    try:  # 元技能（兜底链路）有独立预算，一起重置
        from subagents.tools.meta_tools import reset_meta_budget

        reset_meta_budget()
    except Exception:  # noqa: BLE001
        pass

    def elapsed_ms() -> int:
        return int((time.monotonic() - started) * 1000)

    yield {
        "type": EventType.START,
        "thread_id": thread_id,
        "model": model_name,
        "at_ms": 0,
    }

    messages: list[dict[str, str]] = list(history or [])
    messages.append({"role": "user", "content": user_text})
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}

    pending = _Pending()
    step_seq = 0
    answer_parts: list[str] = []
    usage: dict[str, Any] = {}
    open_steps: dict[str, int] = {}

    # 模型在“带工具调用的回合”里写下的文字几乎都是调度旁白（“我先查一下…”）。
    # 因此按**回合**缓存文本：回合结束发现有工具调用就丢弃，只在最后一轮（无工具
    # 调用）把文本作为答案流出去。
    #
    # 关键约束（踩过的坑）：主代理可能**并行**派发多个子代理，多个模型回合的
    # token 会交错到达同一个事件流。缓冲区必须按 ``run_id`` 分开，否则两段答案
    # 会被字符级交叉拼接成乱码。
    #
    # 展示通道（lane）：前端只有一条答案气泡，所以同一时刻**只允许一个回合**
    # 往里面写。规则：
    #   1. 顶层回合（主代理）随时可以占用通道，它是权威答案；
    #   2. 子代理回合只能在通道空着时占用，占用后别的回合不得抢占；
    #   3. 换源时先发一条 ``reset`` 帧让前端撤回上一条通道 --- 否则两段文字
    #      会接在同一个气泡里。
    # 这样既能让“答案由子代理产出”的场景也逐 token 出字（以前要等 MESSAGE），
    # 又不会退回拼接乱码。
    buffers: dict[str, dict[str, Any]] = {}
    last_round_text = ""
    last_inner_text = ""
    lane = ""           # 当前占用展示通道的 run_key
    lane_text = ""      # 已推给前端、但还没被 reset 掉的文本

    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def pump() -> None:
        try:
            async for event in agent.astream_events(
                {"messages": messages}, config=config, version="v2"
            ):
                await queue.put(event)
        except Exception as exc:  # noqa: BLE001 - 任何异常都要变成 error 事件
            await queue.put(
                {
                    "event": "__error__",
                    "data": {"message": f"{type(exc).__name__}: {exc}"},
                    "metadata": {},
                }
            )
        finally:
            await queue.put(None)

    task = asyncio.create_task(pump())
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=heartbeat_s)
            except asyncio.TimeoutError:
                yield {"type": EventType.HEARTBEAT, "at_ms": elapsed_ms()}
                continue
            if event is None:
                break
            kind = event.get("event")
            data = event.get("data") or {}
            node = _node_of(event)

            if kind == "__error__":
                yield {
                    "type": EventType.ERROR,
                    "at_ms": elapsed_ms(),
                    "code": 50001,
                    "message": data.get("message", "未知错误"),
                    "hint": "检查模型配置或网络；确定性接口不受影响",
                }
                continue

            if kind == "on_chat_model_start":
                # 先推 running step，等下一个事件结算（见模块 docstring 第 2 条）。
                step_seq += 1
                step_id = f"llm-{step_seq}"
                open_steps[step_id] = elapsed_ms()
                yield {
                    "type": EventType.STEP,
                    "at_ms": elapsed_ms(),
                    "state": "running",
                    "step_id": step_id,
                    "kind": "llm",
                    "label": f"第 {step_seq} 次推理",
                }
                continue

            if kind == "on_chat_model_stream":
                text = _message_text(data.get("chunk"))
                if text:
                    run = _run_key(event)
                    slot = buffers.setdefault(
                        run, {"parts": [], "streamed": 0, "top": _is_top_level(event)}
                    )
                    slot["parts"].append(text)
                    # 顶层随时可用；子代理只在通道空着（或自己已经占着）时可用，
                    # 否则两个并行子代理的 token 会在同一个气泡里来回切。
                    if slot["top"] or lane in ("", run):
                        if lane != run:
                            if lane_text:
                                yield {
                                    "type": EventType.TOKEN,
                                    "at_ms": elapsed_ms(),
                                    "text": "",
                                    "reset": True,
                                }
                            lane = run
                            lane_text = ""
                        slot["streamed"] += len(text)
                        lane_text += text
                        yield {"type": EventType.TOKEN, "at_ms": elapsed_ms(), "text": text}
                continue

            if kind == "on_chat_model_end":
                for step_id, at in list(open_steps.items()):
                    yield {
                        "type": EventType.STEP,
                        "at_ms": elapsed_ms(),
                        "state": "done",
                        "step_id": step_id,
                        "kind": "llm",
                        "duration_ms": elapsed_ms() - at,
                    }
                    open_steps.pop(step_id, None)
                found = _usage_of(data.get("output"))
                if found:
                    for key, value in found.items():
                        if value is not None:
                            usage[key] = usage.get(key, 0) + int(value)
                slot = buffers.pop(
                    _run_key(event), {"parts": [], "streamed": 0, "top": _is_top_level(event)}
                )
                run = _run_key(event)
                output_msg = data.get("output")
                round_text = _message_text(output_msg) or "".join(slot["parts"])
                has_tools = bool(getattr(output_msg, "tool_calls", None))
                if has_tools:
                    # 带工具调用的回合：文字是调度旁白。已经实时推给前端了，
                    # 用一条 reset 帧让前端撤掉，答案气泡里不留旁白；通道随之释放，
                    # 下一个回合（可能是真正的答案）可以立刻占用。
                    if slot["streamed"]:
                        yield {
                            "type": EventType.TOKEN,
                            "at_ms": elapsed_ms(),
                            "text": "",
                            "reset": True,
                        }
                        if lane == run:
                            lane = ""
                            lane_text = ""
                elif round_text:
                    if slot["top"]:
                        last_round_text = round_text
                        if not answer_parts:
                            answer_parts.append(round_text)
                            if not slot["streamed"]:
                                # 某些模型只在结束事件里给文本，补发一次
                                yield {
                                    "type": EventType.TOKEN,
                                    "at_ms": elapsed_ms(),
                                    "text": round_text,
                                }
                    elif len(round_text) > len(last_inner_text):
                        # 子代理的完整答复，仅作顶层无产出时的兜底（取一整段，不拼接）
                        last_inner_text = round_text
                continue

            if kind == "on_tool_start":
                name = str(event.get("name") or "tool")
                step_seq += 1
                step_id = f"{name}-{step_seq}"
                args = summarize_args(data.get("input"))
                pending.push(name, {"step_id": step_id, "at": elapsed_ms(), "args": args})
                yield {
                    "type": EventType.TOOL_START,
                    "at_ms": elapsed_ms(),
                    "step_id": step_id,
                    "name": name,
                    "args": args,
                    "node": node,
                }
                yield {
                    "type": EventType.STEP,
                    "at_ms": elapsed_ms(),
                    "state": "running",
                    "step_id": step_id,
                    "kind": "tool",
                    "label": f"调用 {name}",
                }
                continue

            if kind == "on_tool_end":
                name = str(event.get("name") or "tool")
                record = pending.pop(name) or {"step_id": f"{name}-?", "at": elapsed_ms()}
                output = _message_text(data.get("output")) or summarize_args(data.get("output"), 400)
                ok = not output.startswith(("技能执行失败", "SQL 被拒绝", "数据库执行失败"))
                yield {
                    "type": EventType.TOOL_END,
                    "at_ms": elapsed_ms(),
                    "step_id": record["step_id"],
                    "name": name,
                    "ok": ok,
                    # 结果集明细不进前端（「不需要展示 SQL 的结果」）：
                    # 只留表头 + 前几行 + 「另有 N 行」
                    "preview": clip_result_rows(output),
                    "duration_ms": elapsed_ms() - int(record["at"]),
                }
                yield {
                    "type": EventType.STEP,
                    "at_ms": elapsed_ms(),
                    "state": "done",
                    "step_id": record["step_id"],
                    "kind": "tool",
                    "duration_ms": elapsed_ms() - int(record["at"]),
                }
                continue

            if kind == "on_chain_start" and node and node not in {"model", "tools"}:
                # 子代理以 ``task`` 工具的形式出现，这里的 chain 节点主要用于
                # 展示「哪个子代理在处理」。
                name = str(event.get("name") or "")
                if name.startswith("mes-"):
                    pending.push(f"sub::{name}", {"step_id": name, "at": elapsed_ms(), "args": ""})
                    yield {
                        "type": EventType.SUBAGENT_START,
                        "at_ms": elapsed_ms(),
                        "name": name,
                    }
                continue

            if kind == "on_chain_end":
                name = str(event.get("name") or "")
                if name.startswith("mes-"):
                    record = pending.pop(f"sub::{name}")
                    if record:
                        yield {
                            "type": EventType.SUBAGENT_END,
                            "at_ms": elapsed_ms(),
                            "name": name,
                            "ok": True,
                            "duration_ms": elapsed_ms() - int(record["at"]),
                        }
                continue
    finally:
        if not task.done():
            task.cancel()

    if not answer_parts:
        # 顶层没有任何可用答复时兜底：优先最后一段顶层文本，其次最后一段子代理文本。
        pending = last_round_text or last_inner_text
        if pending:
            answer_parts.append(pending)
            # 这段文字可能已经逐 token 推给前端了（子代理占用过展示通道）：
            #   —— 完全相同：直接复用，再发一遍会在气泡里变成「第一段第一段」；
            #   —— 不同：先撤回未被认领的旧通道文本，再发完整版。
            if pending.strip() != lane_text.strip():
                if lane_text:
                    yield {
                        "type": EventType.TOKEN,
                        "at_ms": elapsed_ms(),
                        "text": "",
                        "reset": True,
                    }
                yield {"type": EventType.TOKEN, "at_ms": elapsed_ms(), "text": pending}

    text = "".join(answer_parts) or last_round_text or last_inner_text
    if usage:
        yield {"type": EventType.USAGE, "at_ms": elapsed_ms(), **usage}
    yield {"type": EventType.MESSAGE, "at_ms": elapsed_ms(), "text": text}
    yield {"type": EventType.DONE, "at_ms": elapsed_ms(), "chars": len(text)}


def collect_answer(
    agent: Any,
    user_text: str,
    *,
    thread_id: str = "default",
    history: Iterable[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """同步非流式调用，返回 ``{text, messages, usage}``。"""
    messages: list[dict[str, str]] = list(history or [])
    messages.append({"role": "user", "content": user_text})
    result = agent.invoke(
        {"messages": messages},
        config={"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT},
    )
    final = result["messages"][-1]
    text = _message_text(final)
    return {
        "text": text,
        "messages": result.get("messages", []),
        "usage": _usage_of(final) or {},
    }
