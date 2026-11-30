# -*- coding: utf-8 -*-
"""会话执行轨迹：把一轮 SSE 的 13 类事件压成一份可持久化的「执行过程」快照。

## 为什么要落盘

前端刷新后重开会话，只能拿到 ``conversation_service.get_thread`` 里的
``role/content`` —— 用户当时看到的「第 1 次推理 · 1290ms」「调用 sql_query ·
预览 SELECT …」全部消失。于是「历史消息」比「刚问完的消息」少了一块，用户会
以为功能坏了。

后端本来就把每一轮**逐帧**算好了（``core.chat_runtime.stream_answer``），只是
随流发完就丢。这里在同一处顺手记一份摘要，随 assistant 记录一起写进 jsonl 的
``trace`` 字段，再由 ``GET /api/v1/conversations/{id}/trace`` 读出来。

## 三个不能做的决定

1. **不新建存储**。会话历史的真源是 ``conversation_history/<thread>.jsonl``，
   给轨迹再建一份 sqlite 一定分叉。轨迹挂在同一条记录上，删除会话时一起没。
2. **不存原始事件流**。一轮下来几百个 ``token`` 帧，存下来 jsonl 会膨胀几十倍。
   只存**合并后的步骤**：同一 ``step_id`` 的 ``running`` → ``done`` 合成一行。
3. **不猜**。缺 ``duration_ms`` 就写 ``None``，没收到 ``done`` 就把 ``state``
   原样留在 ``running``（并标 ``interrupted``），绝不用「当前时间减开始时间」
   编一个耗时出来。

## 事件 → 行的合并规则

===============  ========================================================
事件             动作
===============  ========================================================
``start``        记录 model
``step``         upsert 一行（kind / label / state / duration_ms）
``tool_start``   upsert 一行（name / args / node），state=running
``tool_end``     upsert 同一行（ok / preview / duration_ms）
``subagent_*``   独立成行（kind=subagent），按名字 FIFO 配对
``usage``        记录 token 用量
``message``      记录答案字数
``error``        记录错误，整轮标记失败
``done``         记录总耗时
``heartbeat``    只计数（用于判断「是不是模型卡住了」）
===============  ========================================================
"""
from __future__ import annotations

import time
from typing import Any

__all__ = [
    "TRACE_VERSION",
    "MAX_STEPS",
    "ARGS_CHARS",
    "PREVIEW_CHARS",
    "TraceRecorder",
    "empty_trace",
]

#: 快照格式版本。前端看到不认识的版本时降级为「只有正文」，不要炸。
TRACE_VERSION = 1

#: 单轮最多记多少行。一次请求实测 5~30 行；200 是「别把 jsonl 写爆」的护栏，
#: 触发后 ``truncated=True``，前端显示「过程过长，仅保留前 N 步」。
MAX_STEPS = 200

#: 与 SSE 的截断长度保持一致（``chat_runtime.summarize_args`` 用 160，
#: ``tool_end.preview`` 用 400），这里不再二次加工，只兜底防超长。
ARGS_CHARS = 160
PREVIEW_CHARS = 400


def _clip(text: Any, limit: int) -> str:
    value = "" if text is None else str(text)
    return value if len(value) <= limit else value[:limit] + "…"


def empty_trace(
    *,
    model: str = "",
    error: str = "",
    elapsed_ms: int | None = None,
    chars: int = 0,
) -> dict[str, Any]:
    """同步接口（``POST /chat``）用的最小轨迹：它没有流式步骤，只有总耗时。"""
    return {
        "version": TRACE_VERSION,
        "model": model,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "elapsed_ms": elapsed_ms,
        "usage": {},
        "ok": not error,
        "error": {"message": error} if error else None,
        "chars": chars,
        "steps": [],
        "heartbeats": 0,
        "truncated": False,
        "streaming": False,
    }


class TraceRecorder:
    """逐帧喂事件，结束时 ``snapshot()`` 取一份可 JSON 序列化的快照。"""

    def __init__(self, *, model: str = "") -> None:
        self.model = model
        self.started_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        self._steps: list[dict[str, Any]] = []
        self._index: dict[str, dict[str, Any]] = {}
        self._seen_at = 0
        self._usage: dict[str, int] = {}
        self._error: dict[str, Any] | None = None
        self._chars = 0
        self._heartbeats = 0
        self._truncated = False
        self._elapsed_ms: int | None = None

    # ── 内部：一行 = 一个 step_id ────────────────────────────────────
    def _upsert(self, step_id: str, at_ms: int, **fields: Any) -> dict[str, Any] | None:
        if not step_id:
            return None
        entry = self._index.get(step_id)
        if entry is None:
            if len(self._steps) >= MAX_STEPS:
                self._truncated = True
                return None
            entry = {
                "step_id": step_id,
                "kind": "llm",
                "label": "",
                "name": "",
                "node": "",
                "state": "running",
                "start_ms": at_ms,
                "duration_ms": None,
                "args": "",
                "preview": "",
                "ok": None,
            }
            self._steps.append(entry)
            self._index[step_id] = entry
        for key, value in fields.items():
            if value is None:
                continue
            if isinstance(value, str) and not value and entry.get(key):
                continue  # 空串不覆盖已有内容
            entry[key] = value
        return entry

    def _sub_key(self, name: str) -> str:
        """子代理同名并发时给出不冲突的 key（``sub::name`` / ``sub::name#2``）。"""
        base = f"sub::{name}"
        if base not in self._index:
            return base
        seq = 2
        while f"{base}#{seq}" in self._index:
            seq += 1
        return f"{base}#{seq}"

    # ── 主入口 ──────────────────────────────────────────────────────
    def on_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        at_ms = int(event.get("at_ms") or 0)
        if at_ms > self._seen_at:
            self._seen_at = at_ms

        if kind == "start":
            self.model = str(event.get("model") or self.model)

        elif kind == "step":
            self._upsert(
                str(event.get("step_id") or ""),
                at_ms,
                kind=str(event.get("kind") or "llm"),
                label=str(event.get("label") or ""),
                state=str(event.get("state") or "running"),
                duration_ms=event.get("duration_ms"),
            )

        elif kind == "tool_start":
            self._upsert(
                str(event.get("step_id") or ""),
                at_ms,
                kind="tool",
                name=str(event.get("name") or ""),
                label=f"调用 {event.get('name') or 'tool'}",
                node=str(event.get("node") or ""),
                args=_clip(event.get("args"), ARGS_CHARS),
                state="running",
            )

        elif kind == "tool_end":
            self._upsert(
                str(event.get("step_id") or ""),
                at_ms,
                preview=_clip(event.get("preview"), PREVIEW_CHARS),
                ok=bool(event.get("ok", True)),
                duration_ms=event.get("duration_ms"),
            )

        elif kind == "subagent_start":
            name = str(event.get("name") or "subagent")
            self._upsert(
                self._sub_key(name),
                at_ms,
                kind="subagent",
                name=name,
                label=name,
                state="running",
            )

        elif kind == "subagent_end":
            name = str(event.get("name") or "subagent")
            for entry in self._steps:
                if entry["kind"] == "subagent" and entry["name"] == name and entry["state"] != "done":
                    entry["state"] = "done"
                    entry["ok"] = bool(event.get("ok", True))
                    if event.get("duration_ms") is not None:
                        entry["duration_ms"] = int(event["duration_ms"])
                    break

        elif kind == "usage":
            for key in ("input_tokens", "output_tokens", "total_tokens"):
                value = event.get(key)
                if value is not None:
                    self._usage[key] = int(value)

        elif kind == "message":
            self._chars = len(str(event.get("text") or ""))

        elif kind == "done":
            self._elapsed_ms = at_ms
            if event.get("chars") is not None:
                self._chars = int(event["chars"])

        elif kind == "error":
            self._error = {
                "code": event.get("code"),
                "message": _clip(event.get("message"), 400),
                "hint": _clip(event.get("hint"), 400),
            }

        elif kind == "heartbeat":
            self._heartbeats += 1

    # ── 出口 ────────────────────────────────────────────────────────
    def snapshot(self) -> dict[str, Any]:
        # 收尾：仍在 running 的行说明流被打断（客户端断开 / 进程被杀）。
        # **保留 state 原值**，只补一个 interrupted 标记，让前端说实话。
        steps: list[dict[str, Any]] = []
        for entry in self._steps:
            row = dict(entry)
            row["interrupted"] = row["state"] != "done"
            steps.append(row)
        return {
            "version": TRACE_VERSION,
            "model": self.model,
            "started_at": self.started_at,
            "elapsed_ms": self._elapsed_ms if self._elapsed_ms is not None else self._seen_at,
            "usage": dict(self._usage),
            "ok": self._error is None,
            "error": self._error,
            "chars": self._chars,
            "steps": steps,
            "heartbeats": self._heartbeats,
            "truncated": self._truncated,
            "streaming": False,
        }
