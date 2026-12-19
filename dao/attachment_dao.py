# -*- coding: utf-8 -*-
"""dao.attachment_dao —— ``jac_attachment``（问答附件）单表 CRUD。

表结构见 ``db_schema/sql/attachment.sql``。分层边界与 ``archive_dao`` 一致：
**只做单表读写**，不清洗入参、不拼业务文案、不碰文件系统。

## 幂等

``attachment_id`` 唯一索引兜底：同一 ID 重复插入会抛 ``IntegrityError``，
调用方（``services.attachment``）先查后插即可，无需 upsert。

## 清理

``delete`` 只删行，**不删文件** —— 文件路径在返回给调用方之前先取出来，
由服务层在事务外做 ``unlink``（数据库回滚不该把文件也搞丢，反之亦然）。
"""
from __future__ import annotations

import logging
from typing import Any

from core import db_driver
from dao import base

logger = logging.getLogger("jac_s800.dao.attachment")

__all__ = [
    "TABLE",
    "insert",
    "get",
    "find_by_sha",
    "list_by_thread",
    "delete",
    "purge_older_than",
    "COLUMNS",
]

TABLE = "jac_attachment"

#: 查询列。``rows`` 是 MySQL 8 的保留字（窗口函数 ``ROWS``），不加反引号会报 1064，
#: 所以这里统一加反引号 —— 别「优化」成裸列名。
COLUMNS = (
    "attachment_id, thread_id, kind, filename, ext, mime, bytes, sha256, "
    "file_id, status, parse_format, pages, sheets, `rows`, chars, "
    "summary, mm_text, error, created_at"
)


def insert(row: dict[str, Any]) -> int:
    """插入一条附件记录，返回自增 id。"""
    sql = (
        f"INSERT INTO `{TABLE}` (attachment_id, thread_id, kind, filename, ext, mime, "
        "bytes, sha256, file_id, status, parse_format, pages, sheets, `rows`, chars, "
        "summary, mm_text, error) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    params = (
        row.get("attachment_id"), row.get("thread_id") or "", row.get("kind") or "document",
        row.get("filename") or "", row.get("ext") or "", row.get("mime") or "",
        int(row.get("bytes") or 0), row.get("sha256") or "", row.get("file_id") or "",
        row.get("status") or "ready", row.get("parse_format") or "",
        int(row.get("pages") or 0), int(row.get("sheets") or 0), int(row.get("rows") or 0),
        int(row.get("chars") or 0), row.get("summary") or None, row.get("mm_text") or None,
        row.get("error") or None,
    )
    new_id = base.insert(sql, params)
    logger.info(
        "附件记录写入 | id=%s attachment_id=%s thread_id=%s kind=%s bytes=%d status=%s",
        new_id, row.get("attachment_id"), row.get("thread_id") or "",
        row.get("kind") or "document", int(row.get("bytes") or 0),
        row.get("status") or "ready",
    )
    return new_id


def get(attachment_id: str) -> dict[str, Any] | None:
    return base.query_one(
        f"SELECT {COLUMNS} FROM `{TABLE}` WHERE attachment_id = %s",
        (str(attachment_id or "").strip(),),
    )


def find_by_sha(thread_id: str, sha256: str) -> dict[str, Any] | None:
    """同一会话内内容相同 → 复用（避免用户连点上传产生重复文件）。"""
    row = base.query_one(
        f"SELECT {COLUMNS} FROM `{TABLE}` WHERE thread_id = %s AND sha256 = %s "
        "AND status = 'ready' ORDER BY id ASC LIMIT 1",
        (str(thread_id or "").strip(), str(sha256 or "").strip()),
    )
    if row:
        logger.debug(
            "附件去重命中 | thread_id=%s sha256=%s attachment_id=%s",
            thread_id, str(sha256 or "")[:16], row.get("attachment_id"),
        )
    return row


def list_by_thread(thread_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    return base.query(
        f"SELECT {COLUMNS} FROM `{TABLE}` WHERE thread_id = %s "
        "ORDER BY id ASC LIMIT %s",
        (str(thread_id or "").strip(), max(1, int(limit or 50))),
    )


def list_recent(thread_id: str, *, hours: float = 2, limit: int = 6) -> list[dict[str, Any]]:
    """最近 N 小时内的附件（用于跨轮追问时携带上下文）。"""
    return base.query(
        f"SELECT {COLUMNS} FROM `{TABLE}` WHERE thread_id = %s "
        f"AND created_at >= {db_driver.sql_seconds_ago('%s', 3, base.dialect())} "
        "ORDER BY id DESC LIMIT %s",
        (str(thread_id or "").strip(), max(1, int(float(hours) * 3600)), max(1, int(limit or 6))),
    )


def delete(attachment_id: str) -> int:
    affected = base.execute(
        f"DELETE FROM `{TABLE}` WHERE attachment_id = %s",
        (str(attachment_id or "").strip(),),
    )
    logger.info("附件记录删除 | attachment_id=%s affected=%d", attachment_id, affected)
    return affected


def purge_older_than(days: float) -> list[str]:
    """删掉超过 TTL 的记录，返回被删记录的 ``file_id``（供服务层删数据库文件）。"""
    seconds = max(60, int(float(days) * 86400))
    rows = base.query(
        f"SELECT attachment_id, file_id FROM `{TABLE}` "
        f"WHERE created_at < {db_driver.sql_seconds_ago('%s', 3, base.dialect())}",
        (seconds,),
    )
    if not rows:
        return []
    ids = [r["attachment_id"] for r in rows if r.get("attachment_id")]
    if not ids:
        return []
    marks = ", ".join(["%s"] * len(ids))
    base.execute(f"DELETE FROM `{TABLE}` WHERE attachment_id IN ({marks})", tuple(ids))
    logger.info(
        "附件 TTL 清理 | days=%s deleted=%d（文件由服务层删除）", days, len(ids),
    )
    return [str(r.get("file_id") or "") for r in rows if r.get("file_id")]
