# -*- coding: utf-8 -*-
"""services.conversation —— 会话归档的业务编排（落库 / 列表 / 导出）。

本模块夹在两处之间：

    routes/api_v1/qa_routes.py            提问后调 ``record_turn`` / ``record_user``
    routes/api_v1/conversation_routes.py  纯查询与导出，数据整形在这里完成

## 设计约束

1. **落库永不阻断问答**：所有写入口内部 ``try/except`` + ``logger.warning``，
   归档库不可用时问答照常返回；``record_turn`` 返回 ``False`` 让调用方把
   ``persisted`` 标成 false（前端据此提示「本次会话未归档」）。
2. **不 import services.qa**：``qa`` 会 import 本模块，反向 import 会成环。
3. **时间统一成 ``YYYY-MM-DD HH:mm:ss``**：与 ``envelope.fmt_time`` 同口径，
   前端 ``slice(5, 16)`` 取 ``MM-DD HH:mm``。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Iterable

from dao import archive_dao

logger = logging.getLogger("jac_s800.services.conversation")

__all__ = [
    "title_for",
    "record_user",
    "record_assistant",
    "record_turn",
    "list_conversations",
    "get_conversation",
    "thread_trace",
    "thread_stats",
    "set_feedback",
    "rename",
    "delete",
    "batch_delete",
    "export",
]


# ============================================================
# 工具
# ============================================================
def _fmt(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def title_for(question: Any) -> str:
    """默认会话标题 = 首问截断（空问题给占位）。"""
    text = archive_dao.truncate_title(question, limit=60)
    return text or "(未命名会话)"


def _header(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "threadId": row.get("thread_id", ""),
        "title": row.get("title") or "(未命名会话)",
        "messageCount": int(row.get("message_count") or 0),
        "turnCount": int(row.get("turn_count") or 0),
        "lastStatus": row.get("last_status") or "ok",
        "deleted": bool(int(row.get("is_deleted") or 0)),
        "createdAt": _fmt(row.get("created_at")),
        "updatedAt": _fmt(row.get("updated_at")),
    }


def _message(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row.get("id") or 0),
        "role": row.get("role") or "system",
        "content": row.get("content") or "",
        "toolCalls": row.get("tool_calls") or [],
        "subagents": row.get("subagents") or {},
        "attachments": row.get("attachments") or [],
        "artifacts": row.get("artifacts") or [],
        "trace": row.get("trace") or [],
        "usage": row.get("usage") or None,
        "elapsedMs": row.get("elapsed_ms"),
        "feedback": None if row.get("feedback") is None else bool(int(row.get("feedback"))),
        "feedbackNote": row.get("feedback_note") or "",
        "createdAt": _fmt(row.get("created_at")),
    }


# ============================================================
# 写入
# ============================================================
def record_user(
    thread_id: str,
    question: Any,
    *,
    attachments: Iterable[Any] | None = None,
) -> bool:
    """落一条用户消息（流式开始前调用）。标题只用首问生成，后续不覆盖。

    ``attachments`` 存 DTO 快照（附件本身 7 天 TTL，快照不随文件删除而消失）。
    """
    text = str(question or "").strip()
    if not text or not str(thread_id or "").strip():
        return False
    try:
        archive_dao.ensure_conversation(thread_id, title=title_for(text), status="running")
        archive_dao.append_message(
            thread_id, "user", text, dedup=False,
            attachments=list(attachments or []),
        )
        archive_dao.bump(thread_id, add_messages=1, status="running")
        logger.debug(
            "[conversation.record_user] 已落库 | tid=%s chars=%d attachments=%d",
            thread_id, len(text), len(list(attachments or [])),
        )
        return True
    except Exception as e:  # noqa: BLE001 - 归档失败不得影响问答
        logger.warning("[conversation.record_user] 落库失败 | tid=%s | %s: %s",
                       thread_id, type(e).__name__, e)
        return False


def record_assistant(
    thread_id: str,
    answer: Any,
    *,
    engine: str = "",
    tool_calls: Iterable[Any] | None = None,
    subagents: Any = None,
    status: str = "ok",
    trace: Iterable[Any] | None = None,
    usage: dict[str, Any] | None = None,
    elapsed_ms: int | float | None = None,
    artifacts: Iterable[Any] | None = None,
) -> int:
    """落一条助手消息 + 累加一轮；返回消息 id（0 = 未落库）。

    ``tool_calls``/``subagents`` 供旧前端还原「执行过程」；``trace`` 是新契约的
    逐步快照（步骤 id / 耗时 / 入参 / 返回），``usage`` + ``elapsed_ms`` 用于气泡
    底部的「本次消耗 N tokens · 12.3s」。

    返回 id 而不是 bool：``/qa/stream`` 的 ``done`` 帧要回传 ``message_id``，
    前端点踩/复制都靠它定位到具体那一行。
    """
    text = str(answer or "").strip()
    if not text or not str(thread_id or "").strip():
        return 0
    artifact_list = list(artifacts or [])
    meta = {
        "engine": engine or "fallback",
        "tool_calls": list(tool_calls or []),
        "subagents": subagents if isinstance(subagents, dict) else {},
        "status": status,
    }
    if artifact_list:
        meta["artifacts"] = artifact_list
    usage_payload = usage if isinstance(usage, dict) and usage else None
    try:
        archive_dao.ensure_conversation(thread_id, status=status)
        message_id = archive_dao.append_message(
            thread_id,
            "assistant",
            text,
            tool_calls=meta["tool_calls"],
            subagents=meta["subagents"],
            artifacts=artifact_list,
            trace=list(trace or []),
            usage=usage_payload,
            elapsed_ms=elapsed_ms,
        )
        archive_dao.bump(thread_id, add_messages=1, add_turns=1, status=status)
        logger.info(
            "[conversation.record_assistant] 已落库 | tid=%s message_id=%s engine=%s "
            "chars=%d tools=%d trace_steps=%d status=%s",
            thread_id, message_id, engine or "fallback", len(text),
            len(meta["tool_calls"]), len(list(trace or [])), status,
        )
        return int(message_id or 0)
    except Exception as e:  # noqa: BLE001
        logger.warning("[conversation.record_assistant] 落库失败 | tid=%s | %s: %s",
                       thread_id, type(e).__name__, e)
        return 0


def record_turn(
    thread_id: str,
    question: Any,
    answer: Any,
    *,
    engine: str = "",
    tool_calls: Iterable[Any] | None = None,
    subagents: Any = None,
    attachments: Iterable[Any] | None = None,
    status: str = "ok",
    trace: Iterable[Any] | None = None,
    usage: dict[str, Any] | None = None,
    elapsed_ms: int | float | None = None,
    artifacts: Iterable[Any] | None = None,
) -> bool:
    """同步链路一次落完整一轮（``/qa/ask``）。"""
    ok_user = record_user(thread_id, question, attachments=attachments)
    ok_bot = record_assistant(
        thread_id, answer, engine=engine, tool_calls=tool_calls,
        subagents=subagents, status=status, trace=trace, usage=usage,
        elapsed_ms=elapsed_ms, artifacts=artifacts,
    )
    logger.info(
        "[conversation.record_turn] 完成 | tid=%s user_ok=%s assistant_ok=%s engine=%s",
        thread_id, ok_user, ok_bot, engine or "fallback",
    )
    return bool(ok_user and ok_bot)


# ============================================================
# 查询
# ============================================================
def list_conversations(
    *,
    keyword: str | None = None,
    start: str | None = None,
    end: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """会话列表（``updatedAt`` 倒序）。"""
    rows, total = archive_dao.list_conversations(
        keyword=keyword, start=start, end=end, page=page, page_size=page_size,
    )
    return {
        "items": [_header(r) for r in rows],
        "total": total,
        "page": max(1, int(page or 1)),
        "pageSize": max(1, int(page_size or 20)),
    }


def get_conversation(
    thread_id: str,
    *,
    include_messages: bool = True,
    limit: int = 200,
) -> dict[str, Any] | None:
    """会话详情：``{conversation, messages}``；不存在返回 ``None``。"""
    row = archive_dao.get_conversation(thread_id, include_messages=include_messages, limit=limit)
    if not row:
        return None
    messages = [_message(m) for m in (row.pop("messages", None) or [])]
    return {"conversation": _header(row), "messages": messages}


def thread_trace(thread_id: str, *, limit: int = 200) -> dict[str, Any] | None:
    """``GET /conversations/{id}/trace`` —— 按轮次回放「执行过程」。

    一轮 = 一条 assistant 消息。``trace`` 快照里每一步都带 ``step_id`` /
    ``kind`` / ``label`` / ``start_ms`` / ``duration_ms`` / ``args`` / ``preview``，
    前端可直接渲染成与实时流一致的时间线。

    为什么不在 ``get_conversation`` 里一并返回：会话详情被侧栏和气泡同时拉，
    带上 ``trace`` 会多出几十 KB；时间线只在用户点开「执行过程」时才要。
    """
    row = archive_dao.get_conversation(thread_id, include_messages=False)
    if not row:
        return None
    messages = archive_dao.list_messages(thread_id, limit=limit)
    turns: list[dict[str, Any]] = []
    for msg in messages:
        if (msg.get("role") or "") != "assistant":
            continue
        trace = msg.get("trace") or []
        if not trace:
            continue
        turns.append({
            "messageId": int(msg.get("id") or 0),
            "elapsedMs": msg.get("elapsed_ms"),
            "usage": msg.get("usage") or None,
            "createdAt": _fmt(msg.get("created_at")),
            "steps": trace,
        })
    return {
        "threadId": row.get("thread_id") or "",
        "title": row.get("title") or "",
        "turns": turns,
    }


def thread_stats(thread_id: str) -> dict[str, Any] | None:
    """``GET /conversations/{id}/stats`` —— 会话用量摘要（气泡底部那行字）。"""
    row = archive_dao.get_conversation(thread_id, include_messages=False)
    if not row:
        return None
    messages = archive_dao.list_messages(thread_id, limit=2000)
    assistant = [m for m in messages if (m.get("role") or "") == "assistant"]
    tool_total = 0
    subagents: list[str] = []
    elapsed_total = 0.0
    tokens = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    for msg in assistant:
        tool_total += len(msg.get("tool_calls") or [])
        for name in (msg.get("subagents") or {}):
            if name not in subagents:
                subagents.append(name)
        if msg.get("elapsed_ms"):
            elapsed_total += float(msg.get("elapsed_ms") or 0)
        usage = msg.get("usage") or {}
        if isinstance(usage, dict):
            for key in tokens:
                value = usage.get(key)
                if isinstance(value, (int, float)):
                    tokens[key] += int(value)
    chars = sum(len(str(m.get("content") or "")) for m in messages)
    return {
        "threadId": row.get("thread_id") or "",
        "title": row.get("title") or "",
        "messageCount": int(row.get("message_count") or 0),
        "turnCount": int(row.get("turn_count") or 0),
        "userTurns": sum(1 for m in messages if (m.get("role") or "") == "user"),
        "assistantTurns": len(assistant),
        "toolCalls": tool_total,
        "subagents": subagents,
        "elapsedMs": round(elapsed_total, 2),
        "chars": chars,
        "usage": tokens if tokens["total_tokens"] else None,
        "createdAt": _fmt(row.get("created_at")),
        "updatedAt": _fmt(row.get("updated_at")),
    }


def set_feedback(
    thread_id: str,
    message_id: int,
    *,
    helpful: int = 1,
    reason: Any = None,
) -> dict[str, Any]:
    """``POST /qa/feedback`` —— 把点赞/点踩写到 ``jac_message`` 那一行。

    ``message_id`` 缺失时退回「本会话最后一条助手消息」：前端旧版本不带 id，
    但用户那次点踩总得落到一条具体答复上。
    """
    tid = str(thread_id or "").strip()
    if not tid:
        raise ValueError("thread_id 不能为空")
    mid = int(message_id or 0)
    if mid <= 0:
        rows = archive_dao.list_messages(tid, limit=200)
        for msg in reversed(rows):
            if (msg.get("role") or "") == "assistant":
                mid = int(msg.get("id") or 0)
                break
    if mid <= 0:
        return {"persisted": False, "messageId": None, "helpful": bool(int(helpful or 0))}
    changed = archive_dao.update_feedback(mid, helpful=helpful, note=reason)
    return {
        "persisted": changed > 0,
        "messageId": mid,
        "helpful": bool(int(helpful or 0)),
        "reason": str(reason or "") or None,
    }


def rename(thread_id: str, title: Any) -> bool:
    """改标题；返回 ``False`` 表示会话不存在或入库失败。"""
    text = archive_dao.truncate_title(title, limit=120)
    if not text:
        return False
    try:
        return archive_dao.rename_conversation(thread_id, text) > 0
    except Exception as e:  # noqa: BLE001
        logger.warning("[conversation.rename] 失败 | tid=%s | %s: %s", thread_id, type(e).__name__, e)
        return False


def delete(thread_id: str, *, hard: bool = True) -> dict[str, int]:
    """删除单个会话（硬删默认）。"""
    return archive_dao.delete_conversation(thread_id, hard=hard)


def batch_delete(thread_ids: Iterable[str], *, hard: bool = True) -> dict[str, int]:
    """批量删除。"""
    return archive_dao.batch_delete(thread_ids, hard=hard)


# ============================================================
# 导出
# ============================================================
_ROLE_LABEL = {"user": "用户", "assistant": "AI 助手", "system": "系统", "tool": "工具"}


def _safe_name(text: str) -> str:
    """去掉文件系统不友好字符（保留中文；路径分隔符与引号一律换掉）。"""
    bad = '\\/:*?"<>|\r\n\t'
    cleaned = "".join("_" if ch in bad else ch for ch in str(text or "")).strip(" .")
    return cleaned[:60] or "conversation"


def export_filename(thread_id: str, fmt: str = "md") -> str:
    """导出文件名（前端从 ``Content-Disposition`` 读取；中文名由 RFC 5987 传递）。"""
    row = None
    try:
        row = archive_dao.get_conversation(thread_id, include_messages=False)
    except Exception:  # noqa: BLE001 - 文件名不该因查询失败而 500
        row = None
    title = _safe_name((row or {}).get("title") or thread_id)
    stamp = datetime.now().strftime("%Y%m%d")
    return f"{title}-{stamp}.{'json' if fmt == 'json' else 'md'}"


def export(thread_id: str, *, fmt: str = "md") -> dict[str, Any] | None:
    """导出数据：``{filename, content_type, content}``；会话不存在返回 ``None``。"""
    data = get_conversation(thread_id, include_messages=True, limit=1000)
    if not data:
        return None
    fmt = "json" if str(fmt or "").lower() == "json" else "md"
    header = data["conversation"]
    filename = export_filename(thread_id, fmt)
    if fmt == "json":
        content = json.dumps(
            {"conversation": header, "messages": data["messages"]},
            ensure_ascii=False, indent=2,
        )
        return {"filename": filename, "contentType": "application/json; charset=utf-8", "content": content}

    lines = [
        f"# {header['title']}",
        "",
        f"- 会话 ID：`{header['threadId']}`",
        f"- 轮次：{header['turnCount']}（消息 {header['messageCount']} 条）",
        f"- 创建：{header['createdAt'] or '—'}　最后活跃：{header['updatedAt'] or '—'}",
        "",
    ]
    for m in data["messages"]:
        label = _ROLE_LABEL.get(m["role"], m["role"])
        lines.append(f"## {label}　`{m['createdAt'] or ''}`")
        lines.append("")
        lines.append(m["content"].strip())
        engines = m.get("toolCalls") or []
        if engines:
            lines.append("")
            lines.append(f"> 工具调用：{', '.join(str(x) for x in engines)}")
        lines.append("")
    return {
        "filename": filename,
        "contentType": "text/markdown; charset=utf-8",
        "content": "\n".join(lines).strip() + "\n",
    }
