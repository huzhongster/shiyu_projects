# -*- coding: utf-8 -*-
"""dao.archive_dao —— 会话归档（``jac_conversation`` / ``jac_message``）。

对应 ``db_schema/sql/archive.sql`` 的前两张表：

* ``jac_conversation`` —— 会话头（一个 ``thread_id`` 一行）
* ``jac_message``      —— 消息流水（user / assistant / system / tool）

## 分层边界

DAO 只做单表 CRUD 与幂等写入，**不含**标题截断策略、导出格式、HTTP 语义：
那是 ``services/conversation.py`` 与 ``routes/api_v1/conversation_routes.py`` 的事。

## ``ensure_conversation`` 与软删复活

``/qa/stream`` 的第一帧就会落 user 消息，而同一 ``thread_id`` 可能被前端并发重放
（用户连点发送、或流式失败后走 ``/qa/ask`` 兜底）；同时用户软删会话后再次用同一
``thread_id`` 提问时需要复活原行（旧消息保留、继续累加）。实现上先查活跃行，
没有则复活最新软删行，仍没有才插入；并发插入撞唯一键时回退更新已有活跃行。
因此不依赖数据库是否支持「部分唯一索引上的 upsert 冲突推断」。

## 时间

``updated_at`` 默认值由建表时的 ``CURRENT_TIMESTAMP(3)`` 提供；MySQL 侧还带
``ON UPDATE CURRENT_TIMESTAMP(3)``（GaussDB 不支持，DDL 清洗时会去掉）。因此
**不能依赖数据库自动刷新时间戳**：``bump()`` 每次显式写当前时间（方言相关，
走 ``db_driver.sql_now``），保证「只改计数」也能刷新排序。反过来，``rename()``
显式赋 ``updated_at = updated_at`` 抑制自动更新 —— 改名不该把会话顶到列表最前。
"""
from __future__ import annotations

import itertools
import json
import logging
from typing import Any, Iterable, Sequence

from core import db_driver
from dao import base

logger = logging.getLogger("jac_s800.dao.archive")

__all__ = [
    "CONVERSATION_TABLE",
    "MESSAGE_TABLE",
    "TITLE_MAX",
    "ensure_conversation",
    "append_message",
    "update_feedback",
    "bump",
    "list_conversations",
    "get_conversation",
    "list_messages",
    "rename_conversation",
    "delete_conversation",
    "batch_delete",
    "truncate_title",
    "record_report",
    "list_reports",
    "get_report",
]

CONVERSATION_TABLE = "jac_conversation"
MESSAGE_TABLE = "jac_message"
REPORT_TABLE = "jac_report"

#: 标题列是 ``VARCHAR(255)``，但列表侧只展示一行；截到 120 字足够且不会超长。
TITLE_MAX = 120

#: 同一 ``role``+``content`` 在这么多秒内重复写入视为重放（流式失败后走兜底）。
DEDUP_WINDOW_SECONDS = 120

_VALID_ROLES = frozenset({"user", "assistant", "system", "tool"})

_DIALECT_CACHE: list[str] = []
_SAVEPOINT_SEQ = itertools.count(1)


def _dialect() -> str:
    """归档库方言（``mysql`` / ``gaussdb``），只解析一次。"""
    if not _DIALECT_CACHE:
        _DIALECT_CACHE.append(base.dialect())
    return _DIALECT_CACHE[0]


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
def _row_id(row: Any) -> int:
    """从查询行（dict / tuple）取 ``id`` 列；无结果返回 0。"""
    if not row:
        return 0
    if isinstance(row, dict):
        return int(row.get("id") or 0)
    try:
        return int(row[0] or 0)
    except (TypeError, IndexError, ValueError):
        return 0


def _ensure_conversation_cur(cur: Any, tid: str, title_text: str, status: str | None) -> None:
    """在给定游标上完成「查活跃 → 复活软删 → 插入」；并发冲突时回退更新。"""
    active_sql = (
        f"SELECT id FROM `{CONVERSATION_TABLE}` "
        "WHERE thread_id = %s AND is_deleted = 0 ORDER BY id DESC LIMIT 1"
    )
    deleted_sql = (
        f"SELECT id FROM `{CONVERSATION_TABLE}` "
        "WHERE thread_id = %s AND is_deleted = 1 ORDER BY id DESC LIMIT 1"
    )
    update_sql = (
        f"UPDATE `{CONVERSATION_TABLE}` SET "
        # 不能写 MySQL 的 IF(cond, a, b)：GaussDB 的 M 兼容层没有 IF()
        "title = CASE WHEN title = '' THEN %s ELSE title END, "
        "last_status = COALESCE(%s, last_status) "
        "WHERE id = %s"
    )
    revive_sql = (
        f"UPDATE `{CONVERSATION_TABLE}` SET "
        "is_deleted = 0, "
        "title = CASE WHEN title = '' THEN %s ELSE title END, "
        "last_status = COALESCE(%s, last_status) "
        "WHERE id = %s AND is_deleted = 1"
    )
    insert_sql = (
        f"INSERT INTO `{CONVERSATION_TABLE}` (thread_id, title, last_status) "
        "VALUES (%s, %s, %s)"
    )

    for attempt in range(2):
        cur.execute(active_sql, (tid,))
        active_id = _row_id(cur.fetchone())
        if active_id:
            cur.execute(update_sql, (title_text, status, active_id))
            return
        cur.execute(deleted_sql, (tid,))
        deleted_id = _row_id(cur.fetchone())
        if deleted_id:
            cur.execute(revive_sql, (title_text, status, deleted_id))
            return
        # 没有任何行：插入；并发下可能撞唯一键（MySQL 1062 / Gauss 23505）
        sp = f"jac_conv_guard_{next(_SAVEPOINT_SEQ)}"
        use_sp = False
        try:
            cur.execute(f"SAVEPOINT {sp}")
            use_sp = True
        except Exception:  # noqa: BLE001 - autocommit / 假游标不支持 SAVEPOINT
            use_sp = False
        try:
            cur.execute(insert_sql, (tid, title_text, status))
            if use_sp:
                cur.execute(f"RELEASE SAVEPOINT {sp}")
            return
        except Exception as exc:  # noqa: BLE001
            if not db_driver.is_duplicate_key(exc):
                raise
            if use_sp:
                try:
                    cur.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                    cur.execute(f"RELEASE SAVEPOINT {sp}")
                except Exception:  # noqa: BLE001
                    pass
            if attempt == 1:
                raise
        # 并发插入失败：下一轮重新查活跃行并更新
    cur.execute(active_sql, (tid,))
    active_id = _row_id(cur.fetchone())
    if active_id:
        cur.execute(update_sql, (title_text, status, active_id))
        return
    raise RuntimeError("会话头创建失败：并发冲突后未找到活跃行")


def ensure_conversation(
    thread_id: str,
    *,
    title: Any = None,
    status: str | None = None,
    cur: Any = None,
) -> None:
    """幂等创建会话头；已存在时不覆盖非空标题；软删后再次使用同 ``thread_id``
    时复活原行（旧消息保留）。
    """
    tid = str(thread_id or "").strip()
    if not tid:
        raise ValueError("thread_id 不能为空")
    title_text = truncate_title(title)
    if cur is not None:
        _ensure_conversation_cur(cur, tid, title_text, status)
    else:
        with base.transaction() as tx:
            _ensure_conversation_cur(tx, tid, title_text, status)
    logger.debug(
        "会话头 ensure | thread_id=%s title=%s status=%s",
        tid, title_text, status,
    )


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
        f"updated_at = {db_driver.sql_now(3, _dialect())} "
        "WHERE thread_id = %s AND is_deleted = 0"
    )
    params = (int(add_messages), int(add_turns), status, tid)
    if cur is not None:
        affected = int(cur.execute(sql, params) or 0)
    else:
        affected = base.execute(sql, params)
    logger.debug(
        "会话计数更新 | thread_id=%s add_messages=%d add_turns=%d affected=%d",
        tid, int(add_messages), int(add_turns), affected,
    )
    return affected


def rename_conversation(thread_id: str, title: Any) -> int:
    """改标题。显式 ``updated_at = updated_at`` 抑制自动更新时间戳（改名不动排序）。"""
    sql = (
        f"UPDATE `{CONVERSATION_TABLE}` SET title = %s, updated_at = updated_at "
        "WHERE thread_id = %s AND is_deleted = 0"
    )
    affected = base.execute(
        sql, (truncate_title(title) or "(未命名会话)", str(thread_id or "").strip())
    )
    logger.info(
        "会话改名 | thread_id=%s title=%s affected=%d",
        thread_id, truncate_title(title), affected,
    )
    return affected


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
        sql = (
            f"UPDATE `{CONVERSATION_TABLE}` SET is_deleted = 1 "
            "WHERE thread_id = %s AND is_deleted = 0"
        )
        if cur is not None:
            return {"conversations": int(cur.execute(sql, (tid,)) or 0), "messages": 0}
        return {"conversations": base.execute(sql, (tid,)), "messages": 0}
    result = {"conversations": 0, "messages": 0}
    if cur is not None:
        result["messages"] = int(cur.execute(f"DELETE FROM `{MESSAGE_TABLE}` WHERE thread_id = %s", (tid,)) or 0)
        result["conversations"] = int(
            cur.execute(f"DELETE FROM `{CONVERSATION_TABLE}` WHERE thread_id = %s", (tid,)) or 0
        )
        logger.info("会话删除 | thread_id=%s hard=%s result=%s", tid, hard, result)
        return result
    with base.transaction() as tx:
        result["messages"] = int(tx.execute(f"DELETE FROM `{MESSAGE_TABLE}` WHERE thread_id = %s", (tid,)) or 0)
        result["conversations"] = int(
            tx.execute(f"DELETE FROM `{CONVERSATION_TABLE}` WHERE thread_id = %s", (tid,)) or 0
        )
    logger.info("会话删除 | thread_id=%s hard=%s result=%s", tid, hard, result)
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
    logger.info("会话批量删除 | requested=%d hard=%s result=%s", len(ids), hard, result)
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
    artifacts: Any = None,
    trace: Any = None,
    usage: Any = None,
    elapsed_ms: int | float | None = None,
    dedup: bool = True,
    cur: Any = None,
) -> int:
    """追加一条消息，返回自增 id（被去重命中时返回既有 id，未插入返回 0）。

    ``attachments`` 是本轮附件的 DTO 快照（JSON 列，见 ``db_schema`` 的
    ``jac_message.attachments`` 迁移）。存快照而不是只存 ID，是因为附件
    有 7 天 TTL —— 过期后被清掉，历史消息还能显示「当时传过什么文件」。

    ``trace`` 是「执行过程」快照（每条工具/推理步骤的 ``step_id`` / 耗时 /
    入参 / 返回预览），``usage`` 是本轮 token 用量 ÷ ``elapsed_ms`` 是总耗时。
    三者都落在助手消息行上，历史回放才有时间线可看。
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
            f"AND created_at >= {db_driver.sql_seconds_ago('%s', 3, _dialect())} LIMIT 1"
        )
        params_dedup = (tid, role_text, text, DEDUP_WINDOW_SECONDS)
        if cur is not None:
            cur.execute(sql, params_dedup)
            row = cur.fetchone()
        else:
            row = base.query_one(sql, params_dedup)
        if row:
            logger.debug(
                "消息去重命中 | thread_id=%s role=%s chars=%d existing_id=%s",
                tid, role_text, len(text), row.get("id"),
            )
            return int(row.get("id") or 0)
    sql = (
        f"INSERT INTO `{MESSAGE_TABLE}` "
        "(thread_id, role, content, tool_calls, subagents, attachments, artifacts, trace, "
        "`usage`, elapsed_ms) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    params = (tid, role_text, text, _json_text(tool_calls), _json_text(subagents),
              _json_text(attachments), _json_text(artifacts), _json_text(trace),
              _json_text(usage), None if elapsed_ms is None else int(elapsed_ms))
    if cur is not None:
        # cur 分支是给「调用方自己的事务」用的，不能走 base.insert（它会单独
        # 开连接并 commit）。这里统一交给 db_driver.insert_id：
        # MySQL 取 lastrowid，GaussDB 追加 RETURNING id —— 手写 cur.lastrowid
        # 在 Gauss 上恒为 0，消息 id 会静默变成 0。
        new_id = db_driver.insert_id(cur, sql, params, dialect=_dialect())
    else:
        new_id = base.insert(sql, params)
    logger.debug(
        "消息追加 | thread_id=%s role=%s chars=%d id=%s elapsed_ms=%s",
        tid, role_text, len(text), new_id, elapsed_ms,
    )
    return new_id


def list_messages(thread_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """按时间正序取消息（导出 / 详情 / 执行过程回放用）。"""
    rows = base.query(
        f"SELECT id, thread_id, role, content, tool_calls, subagents, attachments, "
        f"artifacts, trace, `usage`, elapsed_ms, feedback, feedback_note, created_at "
        f"FROM `{MESSAGE_TABLE}` WHERE thread_id = %s ORDER BY id ASC LIMIT %s",
        (str(thread_id or "").strip(), max(1, int(limit or 200))),
    )
    for row in rows:
        row["tool_calls"] = base.payload_of(row.get("tool_calls"), [])
        row["subagents"] = base.payload_of(row.get("subagents"), {})
        row["attachments"] = base.payload_of(row.get("attachments"), [])
        row["artifacts"] = base.payload_of(row.get("artifacts"), [])
        row["trace"] = base.payload_of(row.get("trace"), [])
        row["usage"] = base.payload_of(row.get("usage"), None)
    return rows


def update_feedback(message_id: int, *, helpful: int, note: Any = None) -> int:
    """写一次点赞/点踩（``jac_message.feedback`` + ``feedback_note``）。

    返回受影响行数；消息不存在时为 0，由调用方决定是否报 404。
    """
    mid = int(message_id or 0)
    if mid <= 0:
        return 0
    sql = (
        f"UPDATE `{MESSAGE_TABLE}` SET feedback = %s, feedback_note = %s WHERE id = %s"
    )
    affected = base.execute(
        sql, (1 if int(helpful or 0) else 0, truncate_title(note, limit=255) or None, mid)
    )
    logger.info(
        "消息反馈写入 | message_id=%s helpful=%s affected=%d",
        mid, bool(int(helpful or 0)), affected,
    )
    return affected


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
        where.append(f"updated_at < {db_driver.sql_add_days('%s', 1, _dialect())}")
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
        f"SELECT {_HEADER_COLUMNS} FROM `{CONVERSATION_TABLE}` "
        "WHERE thread_id = %s ORDER BY is_deleted ASC, id DESC LIMIT 1",
        (tid,),
    )
    if not header:
        return None
    if include_messages:
        header["messages"] = list_messages(tid, limit=limit)
    return header


# ============================================================
# 报告（jac_report）
# ============================================================
_REPORT_COLUMNS = "id, thread_id, title, file_id, md_path, html_path, bytes, created_at"


def record_report(
    thread_id: str,
    title: Any,
    file_id: Any,
    *,
    size: int = 0,
) -> int:
    """登记一份数据库文件报告；返回自增 id（0 = 参数不全）。"""
    tid = str(thread_id or "").strip()
    fid = str(file_id or "").strip()
    if not fid:
        return 0
    sql = (
        f"INSERT INTO `{REPORT_TABLE}` (thread_id, title, file_id, md_path, bytes) "
        "VALUES (%s, %s, %s, '', %s)"
    )
    params = (
        tid,
        truncate_title(title, limit=255) or "未命名报告",
        fid,
        int(size or 0),
    )
    new_id = base.insert(sql, params)
    logger.info(
        "报告登记 | thread_id=%s report_id=%s title=%s file_id=%s size=%d",
        tid, new_id, truncate_title(title, limit=255) or "未命名报告", fid, int(size or 0),
    )
    return new_id


def list_reports(
    *,
    keyword: str | None = None,
    thread_id: str | None = None,
    start: str | None = None,
    end: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    """报告列表（``created_at`` 倒序），返回 ``(rows, total)``。"""
    where = ["1 = 1"]
    params: list[Any] = []
    text = str(keyword or "").strip()
    if text:
        where.append("title LIKE %s")
        params.append(f"%{text}%")
    tid = str(thread_id or "").strip()
    if tid:
        where.append("thread_id = %s")
        params.append(tid)
    if start:
        where.append("created_at >= %s")
        params.append(f"{str(start)[:10]} 00:00:00")
    if end:
        where.append(f"created_at < {db_driver.sql_add_days('%s', 1, _dialect())}")
        params.append(f"{str(end)[:10]} 00:00:00")
    clause = " WHERE " + " AND ".join(where)
    sql = f"SELECT {_REPORT_COLUMNS} FROM `{REPORT_TABLE}`{clause} ORDER BY created_at DESC, id DESC"
    count_sql = f"SELECT COUNT(*) AS n FROM `{REPORT_TABLE}`{clause}"
    return base.paginate(sql, params, page=page, page_size=page_size, count_sql=count_sql)


def get_report(report_id: Any) -> dict[str, Any] | None:
    """按 id 取一行报告元数据。"""
    try:
        rid = int(report_id or 0)
    except (TypeError, ValueError):
        return None
    if rid <= 0:
        return None
    return base.query_one(
        f"SELECT {_REPORT_COLUMNS} FROM `{REPORT_TABLE}` WHERE id = %s",
        (rid,),
    )
