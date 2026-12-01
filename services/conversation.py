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
) -> bool:
    """落一条助手消息 + 累加一轮。``tool_calls``/``subagents`` 用于前端还原「执行过程」。"""
    text = str(answer or "").strip()
    if not text or not str(thread_id or "").strip():
        return False
    meta = {
        "engine": engine or "fallback",
        "tool_calls": list(tool_calls or []),
        "subagents": subagents if isinstance(subagents, dict) else {},
        "status": status,
    }
    try:
        archive_dao.ensure_conversation(thread_id, status=status)
        archive_dao.append_message(
            thread_id,
            "assistant",
            text,
            tool_calls=meta["tool_calls"],
            subagents=meta["subagents"],
        )
        archive_dao.bump(thread_id, add_messages=1, add_turns=1, status=status)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("[conversation.record_assistant] 落库失败 | tid=%s | %s: %s",
                       thread_id, type(e).__name__, e)
        return False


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
) -> bool:
    """同步链路一次落完整一轮（``/qa/ask``）。"""
    ok_user = record_user(thread_id, question, attachments=attachments)
    ok_bot = record_assistant(
        thread_id, answer, engine=engine, tool_calls=tool_calls,
        subagents=subagents, status=status,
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
