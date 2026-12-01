"""SSE 帧构造。

帧结构统一为 ``{"event": str, "data": {...}}``，前端 ``agentApi.ts`` 按
``event`` 分发。之所以不用 LangGraph 原生事件格式：它会把内部节点名、
渠道信息一起吐到浏览器，既泄露实现也难维护。
"""

from __future__ import annotations

import json
from typing import Any

#: 帧类型
STATUS = "status"
TOOL_START = "tool_start"
TOOL_END = "tool_end"
THINKING = "thinking"
TOKEN = "token"
RESULT = "result"
INTERRUPT = "interrupt"
DONE = "done"
ERROR = "error"


def frame(event: str, **data: Any) -> dict[str, Any]:
    return {"event": event, "data": data}


def status(text: str, **extra: Any) -> dict[str, Any]:
    return frame(STATUS, text=text, **extra)


def tool_start(name: str, args: Any = None) -> dict[str, Any]:
    return frame(TOOL_START, name=name, args=_truncate(args))


def tool_end(name: str, *, ok: bool = True, preview: Any = None,
             elapsed_ms: int = 0) -> dict[str, Any]:
    return frame(TOOL_END, name=name, ok=ok, preview=_truncate(preview),
                 elapsedMs=elapsed_ms)


def thinking(text: str) -> dict[str, Any]:
    return frame(THINKING, text=text)


def token(text: str) -> dict[str, Any]:
    return frame(TOKEN, text=text)


def result(payload: Any, **extra: Any) -> dict[str, Any]:
    return frame(RESULT, payload=payload, **extra)


def interrupt(items: list[dict[str, Any]]) -> dict[str, Any]:
    """HITL：等用户确认的写操作。"""
    return frame(INTERRUPT, items=items)


def done(run_id: int | None = None, *, status_text: str = "SUCCESS",
         elapsed_ms: int = 0, steps: int = 0, **extra: Any) -> dict[str, Any]:
    return frame(DONE, runId=run_id, status=status_text, elapsedMs=elapsed_ms,
                 steps=steps, **extra)


def error(message: str, *, code: int | None = None, **extra: Any) -> dict[str, Any]:
    return frame(ERROR, message=message, code=code, **extra)


def to_sse(item: dict[str, Any]) -> str:
    """序列化成 SSE 文本块（``event:`` + ``data:`` 两行 + 空行）。"""
    body = json.dumps(item.get("data") or {}, ensure_ascii=False)
    return f"event: {item.get('event')}\ndata: {body}\n\n"


def _truncate(value: Any, limit: int = 600) -> Any:
    """预览裁剪：工具入参与结果都可能很长，帧里只放摘要。"""
    if value is None:
        return None
    if isinstance(value, (int, float, bool)):
        return value
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    if len(text) <= limit:
        return value if isinstance(value, (dict, list)) else text
    return text[:limit] + "…"


__all__ = [
    "DONE",
    "ERROR",
    "INTERRUPT",
    "RESULT",
    "STATUS",
    "THINKING",
    "TOKEN",
    "TOOL_END",
    "TOOL_START",
    "done",
    "error",
    "frame",
    "interrupt",
    "result",
    "status",
    "thinking",
    "to_sse",
    "token",
    "tool_end",
    "tool_start",
]
