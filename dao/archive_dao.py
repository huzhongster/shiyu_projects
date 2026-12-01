# -*- coding: utf-8 -*-
"""dao.archive_dao —— 会话归档（``jac_conversation`` / ``jac_message``）。

对应 ``db_schema/sql/archive.sql`` 的前两张表：

* ``jac_conversation`` —— 会话头（一个 ``thread_id`` 一行）
* ``jac_message``      —— 消息流水（user / assistant / system / tool）

## 分层边界

DAO 只做单表 CRUD 与幂等写入，**不含**标题截断策略、导出格式、HTTP 语义：
那是 ``services/conversation.py`` 与 ``routes/api_v1/conversation_routes.py`` 的事。

## 为什么 ``ensure_conversation`` 用 upsert 而不是先查后插

``/qa/stream`` 的第一帧就会落 user 消息，而同一 ``thread_id`` 可能被前端并发重放
（用户连点发送、或流式失败后走 ``/qa/ask`` 兜底）。先查后插在并发下会撞
``uk_thread_id``，upsert 一次往返解决，且保留用户改过的标题（``IF(title='', …)``）。

## 时间

``updated_at`` 由 MySQL 的 ``ON UPDATE CURRENT_TIMESTAMP(3)`` 维护；``bump()``
每次显式写 ``NOW(3)``，保证「只改计数」也能刷新排序。反过来，``rename()``
显式赋 ``updated_at = updated_at`` 抑制自动更新 —— 改名不该把会话顶到列表最前。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Iterable, Sequence

from dao import base

logger = logging.getLogger("jac_s800.dao.archive")

__all__ = [
    "CONVERSATION_TABLE",
    "MESSAGE_TABLE",
    "TITLE_MAX",
    "ensure_conversation",
    "append_message",
    "bump",
    "list_conversations",
    "get_conversation",
    "list_messages",
    "rename_conversation",
    "delete_conversation",
    "batch_delete",
    "truncate_title",
]

CONVERSATION_TABLE = "jac_conversation"
MESSAGE_TABLE = "jac_message"

#: 标题列是 ``VARCHAR(255)``，但列表侧只展示一行；截到 120 字足够且不会超长。
TITLE_MAX = 120

#: 同一 ``role``+``content`` 在这么多秒内重复写入视为重放（流式失败后走兜底）。
DEDUP_WINDOW_SECONDS = 120

_VALID_ROLES = frozenset({"user", "assistant", "system", "tool"})


# ============================================================
# 内部工具
# ============================================================
def truncate_title(text: Any, *, limit: int = TITLE_MAX) -> str:
    """把首问压成单行标题（去换行、压空白、超长截断加省略号）。"""
    raw = " ".join(str(text or "").split())
    if len(raw) <= limit:
        return raw
    return raw[: max(0, limit - 1)] + "…"


def _json_text(value: Any) -> str | None:
    """把 list/dict 序列化成 MySQL JSON 列可接受的文本；已是字符串则原样。"""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):  # pragma: no cover - 不可序列化的入参属调用方 bug
        return None


def _normalize_role(role: Any) -> str:
    text = str(role or "").strip().lower()
    if text in ("human", "ai"):
        text = {"human": "user", "ai": "assistant"}[text]
    return text if text in _VALID_ROLES else "system"


# ============================================================
# 会话头
# ============================================================
def ensure_conversation(
    thread_id: str,
    *,
    title: Any = None,
    status: str | None = None,
    cur: Any = None,
) -> None:
    """幂等创建会话头；已存在时不覆盖非空标题。"""
    tid = str(thread_id or "").strip()
    if not tid:
        raise ValueError("thread_id 不能为空")
    sql = (
        f"INSERT INTO `{CONVERSATION_TABLE}` (thread_id, title, last_status) "
        "VALUES (%s, %s, %s) ON DUPLICATE KEY UPDATE "
        "title = IF(title = '', VALUES(title), title), "
        "last_status = COALESCE(VALUES(last_status), last_status)"
    )
    params = (tid, truncate_title(title), status)
    if cur is not None:
        cur.execute(sql, params)
    else:
        base.execute(sql, params)


def bump(
    thread_id: str,
    *,
    add_messages: int = 0,
    add_turns: int = 0,
    status: str | None = None,
    cur: Any = None,
) -> int:
    """累加计数并刷新 ``updated_at``；返回受影响行数（会话不存在时为 0）。"""
    tid = str(thread_id or "").strip()
    if not tid:
        return 0
    sql = (
        f"UPDATE `{CONVERSATION_TABLE}` SET "
        "message_count = message_count + %s, "
        "turn_count = turn_count + %s, "
        "last_status = COALESCE(%s, last_status), "
        "updated_at = NOW(3) "
        "WHERE thread_id = %s"
    )
    params = (int(add_messages), int(add_turns), status, tid)
    if cur is not None:
        return int(cur.execute(sql, params) or 0)
    return base.execute(sql, params)


def rename_conversation(thread_id: str, title: Any) -> int:
    """改标题。显式 ``updated_at = updated_at`` 抑制自动更新时间戳（改名不动排序）。"""
    sql = (
        f"UPDATE `{CONVERSATION_TABLE}` SET title = %s, updated_at = updated_at "
        "WHERE thread_id = %s"
    )
    return base.execute(sql, (truncate_title(title) or "(未命名会话)", str(thread_id or "").strip()))


def delete_conversation(thread_id: str, *, hard: bool = True, cur: Any = None) -> dict[str, int]:
    """删除会话。

    Args:
        hard: ``True`` 物理删除（连同消息）；``False`` 仅置 ``is_deleted=1``。

    Returns:
        ``{"conversations": n, "messages": n}``
    """
    tid = str(thread_id or "").strip()
    if not tid:
        return {"conversations": 0, "messages": 0}
    if not hard:
        sql = f"UPDATE `{CONVERSATION_TABLE}` SET is_deleted = 1 WHERE thread_id = %s"
        if cur is not None:
            return {"conversations": int(cur.execute(sql, (tid,)) or 0), "messages": 0}
        return {"conversations": base.execute(sql, (tid,)), "messages": 0}
    result = {"conversations": 0, "messages": 0}
    if cur is not None:
        result["messages"] = int(cur.execute(f"DELETE FROM `{MESSAGE_TABLE}` WHERE thread_id = %s", (tid,)) or 0)
        result["conversations"] = int(
            cur.execute(f"DELETE FROM `{CONVERSATION_TABLE}` WHERE thread_id = %s", (tid,)) or 0
        )
        return result
    with base.transaction() as tx:
        result["messages"] = int(tx.execute(f"DELETE FROM `{MESSAGE_TABLE}` WHERE thread_id = %s", (tid,)) or 0)
        result["conversations"] = int(
            tx.execute(f"DELETE FROM `{CONVERSATION_TABLE}` WHERE thread_id = %s", (tid,)) or 0
        )
    return result


def batch_delete(thread_ids: Iterable[str], *, hard: bool = True) -> dict[str, int]:
    """批量删除（单事务）。空列表直接返回 0。"""
    ids = [str(t or "").strip() for t in (thread_ids or [])]
    ids = [t for t in ids if t]
    result = {"conversations": 0, "messages": 0, "requested": len(ids)}
    if not ids:
        return result
    with base.transaction() as tx:
        for tid in ids:
            one = delete_conversation(tid, hard=hard, cur=tx)
            result["conversations"] += one["conversations"]
            result["messages"] += one["messages"]
    return result


# ============================================================
# 消息
# ============================================================
def append_message(
    thread_id: str,
    role: Any,
    content: Any,
    *,
    tool_calls: Any = None,
    subagents: Any = None,
    attachments: Any = None,
    dedup: bool = True,
    cur: Any = None,
) -> int:
    """追加一条消息，返回自增 id（被去重命中时返回既有 id，未插入返回 0）。

    ``attachments`` 是本轮附件的 DTO 快照（JSON 列，见 ``db_schema`` 的
    ``jac_message.attachments`` 迁移）。存快照而不是只存 ID，是因为附件
    有 7 天 TTL —— 过期后被清掉，历史消息还能显示「当时传过什么文件」。
    """
    tid = str(thread_id or "").strip()
    if not tid:
        return 0
    text = "" if content is None else str(content)
    role_text = _normalize_role(role)
    if dedup and text:
        sql = (
            f"SELECT id FROM `{MESSAGE_TABLE}` "
            "WHERE thread_id = %s AND role = %s AND content = %s "
            "AND created_at >= NOW(3) - INTERVAL %s SECOND LIMIT 1"
        )
        params_dedup = (tid, role_text, text, DEDUP_WINDOW_SECONDS)
        if cur is not None:
            cur.execute(sql, params_dedup)
            row = cur.fetchone()
        else:
            row = base.query_one(sql, params_dedup)
        if row:
            return int(row.get("id") or 0)
    sql = (
        f"INSERT INTO `{MESSAGE_TABLE}` (thread_id, role, content, tool_calls, subagents, attachments) "
        "VALUES (%s, %s, %s, %s, %s, %s)"
    )
    params = (tid, role_text, text, _json_text(tool_calls), _json_text(subagents),
              _json_text(attachments))
    if cur is not None:
        cur.execute(sql, params)
        return int(cur.lastrowid or 0)
    return base.insert(sql, params)


def list_messages(thread_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """按时间正序取消息（导出 / 详情用）。"""
    rows = base.query(
        f"SELECT id, thread_id, role, content, tool_calls, subagents, attachments, created_at "
        f"FROM `{MESSAGE_TABLE}` WHERE thread_id = %s ORDER BY id ASC LIMIT %s",
        (str(thread_id or "").strip(), max(1, int(limit or 200))),
    )
    for row in rows:
        row["tool_calls"] = base.payload_of(row.get("tool_calls"), [])
        row["subagents"] = base.payload_of(row.get("subagents"), {})
        row["attachments"] = base.payload_of(row.get("attachments"), [])
    return rows


# ============================================================
# 查询
# ============================================================
_HEADER_COLUMNS = (
    "thread_id, title, message_count, turn_count, last_status, "
    "is_deleted, created_at, updated_at"
)


def list_conversations(
    *,
    keyword: str | None = None,
    start: str | None = None,
    end: str | None = None,
    page: int = 1,
    page_size: int = 20,
    include_deleted: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """会话列表（``updated_at`` 倒序），返回 ``(rows, total)``。"""
    where = ["1 = 1"]
    params: list[Any] = []
    if not include_deleted:
        where.append("is_deleted = 0")
    text = str(keyword or "").strip()
    if text:
        where.append("(title LIKE %s OR thread_id LIKE %s)")
        like = f"%{text}%"
        params.extend([like, like])
    if start:
        where.append("updated_at >= %s")
        params.append(f"{str(start)[:10]} 00:00:00")
    if end:
        where.append("updated_at < DATE_ADD(%s, INTERVAL 1 DAY)")
        params.append(f"{str(end)[:10]} 00:00:00")
    clause = " WHERE " + " AND ".join(where)
    sql = f"SELECT {_HEADER_COLUMNS} FROM `{CONVERSATION_TABLE}`{clause} ORDER BY updated_at DESC, id DESC"
    count_sql = f"SELECT COUNT(*) AS n FROM `{CONVERSATION_TABLE}`{clause}"
    return base.paginate(
        sql,
        params,
        page=page,
        page_size=page_size,
        count_sql=count_sql,
    )


def get_conversation(
    thread_id: str,
    *,
    include_messages: bool = True,
    limit: int = 200,
) -> dict[str, Any] | None:
    """会话头 + 消息（不存在返回 ``None``，软删的也会返回 —— 便于恢复/导出）。"""
    tid = str(thread_id or "").strip()
    if not tid:
        return None
    header = base.query_one(
        f"SELECT {_HEADER_COLUMNS} FROM `{CONVERSATION_TABLE}` WHERE thread_id = %s",
        (tid,),
    )
    if not header:
        return None
    if include_messages:
        header["messages"] = list_messages(tid, limit=limit)
    return header
