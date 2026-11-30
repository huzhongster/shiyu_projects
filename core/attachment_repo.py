# -*- coding: utf-8 -*-
"""core.attachment_repo —— ``cc_chat_attachment`` 表的读写（纯 DAO）。

为什么单独一层
--------------
``core.attachments`` 只该操心**文件系统语义**（暂存区 → 会话目录、路径清洗、
清理），一旦把 SQL 也写进去，单测就得同时准备 MySQL 与磁盘目录。本模块把
「行的读写」隔离出来：

    from core import attachment_repo as repo
    repo.insert({"file_id": ..., "name": ..., ...})

与 ``quality_control.quality_repo`` 保持同一风格：每调用一次连接，``try/finally``
关闭，写操作显式 ``commit``/``rollback``；异常**原样向上抛**，由调用方翻译成
「归档库不可用」之类的用户可读提示 —— DAO 不该擅自吞异常，否则路由层无法
区分「查不到」和「库挂了」。

表结构见 ``db_schema/sql/attachment.sql``（DDL 是唯一真相源）。

行 → 前端 DTO 的翻译放在 :func:`to_dto`，因为 API 字段名（camelCase、派生字段
``previewUrl``）属于「对外契约」，路由层不该各自拼一遍。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import quote

logger = logging.getLogger("core.attachment_repo")

TABLE = "cc_chat_attachment"

#: 可写列（白名单，防止把任意键拼进 SQL）
COLUMNS: tuple[str, ...] = (
    "file_id", "thread_id", "name", "ext", "kind", "mime", "bytes", "sha256",
    "stored_path", "status", "parse_status", "parse_format",
    "pages", "sheets", "row_count", "chars", "summary", "parse_error", "parsed_at",
)

#: 解析结果列（``update_parse`` 专用）
_PARSE_COLUMNS: tuple[str, ...] = (
    "parse_status", "parse_format", "pages", "sheets", "row_count",
    "chars", "summary", "parse_error", "parsed_at",
)

_FORMAT_LABEL = {
    "text": "文本",
    "markdown": "Markdown",
    "csv": "CSV 表格",
    "json": "JSON",
    "html": "HTML",
    "docx": "Word 文档",
    "xlsx": "Excel 工作簿",
    "pdf": "PDF 文档",
    "image": "图片",
}


# ============================================================
# 连接与基础执行
# ============================================================
def _conn():
    """取得一个 pymysql 连接（调用方负责 close）。"""
    from core.config_manager import get_connection

    return get_connection()


def _fetch_all(sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    import pymysql

    conn = _conn()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(sql, tuple(params))
            return list(cur.fetchall() or [])
    finally:
        conn.close()


def _fetch_one(sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
    rows = _fetch_all(sql, params)
    return rows[0] if rows else None


def _execute(sql: str, params: Sequence[Any] = ()) -> int:
    """执行写语句并提交，返回受影响行数。"""
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            affected = cur.rowcount
        conn.commit()
        return int(affected or 0)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _pairs(fields: Dict[str, Any], allowed: Sequence[str]) -> tuple[list[str], list[Any]]:
    """过滤出允许写的列，返回 ``(["col = %s", ...], [values])``。"""
    sets: list[str] = []
    values: list[Any] = []
    for key in allowed:
        if key in fields:
            sets.append(f"`{key}` = %s")
            values.append(fields[key])
    return sets, values


# ============================================================
# 写
# ============================================================
def insert(row: Dict[str, Any]) -> None:
    """插入一行（``file_id`` 唯一）。重复插入抛 ``IntegrityError``，由调用方决定语义。"""
    cols = [c for c in COLUMNS if c in row]
    if not cols:
        raise ValueError("insert 需要至少一个字段")
    placeholders = ", ".join(["%s"] * len(cols))
    sql = (
        f"INSERT INTO `{TABLE}` ({', '.join('`' + c + '`' for c in cols)}) "
        f"VALUES ({placeholders})"
    )
    _execute(sql, [row[c] for c in cols])


def update(file_id: str, fields: Dict[str, Any]) -> int:
    """按 ``file_id`` 更新可写列；返回受影响行数。"""
    sets, values = _pairs(fields, COLUMNS)
    if not sets:
        return 0
    values.append(file_id)
    return _execute(f"UPDATE `{TABLE}` SET {', '.join(sets)} WHERE `file_id` = %s", values)


def update_parse(file_id: str, fields: Dict[str, Any]) -> int:
    """只更新解析结果列（防止误改 ``stored_path`` / ``sha256``）。"""
    sets, values = _pairs(fields, _PARSE_COLUMNS)
    if not sets:
        return 0
    values.append(file_id)
    return _execute(f"UPDATE `{TABLE}` SET {', '.join(sets)} WHERE `file_id` = %s", values)


def claim_for_send(file_ids: Sequence[str], thread_id: str) -> int:
    """把一批附件标记为已发送并归属到会话（幂等）。

    只改 ``status`` / ``thread_id``，**不动** ``stored_path`` —— 文件搬家由
    ``core.attachments.resolve_attachments`` 负责，DAO 不碰磁盘。
    """
    if not file_ids:
        return 0
    marks = ", ".join(["%s"] * len(file_ids))
    return _execute(
        f"UPDATE `{TABLE}` SET `status` = 'sent', `thread_id` = %s "
        f"WHERE `file_id` IN ({marks})",
        [thread_id, *file_ids],
    )


def delete(file_id: str) -> int:
    """删除一行；返回受影响行数（0 表示本来就不存在）。"""
    return _execute(f"DELETE FROM `{TABLE}` WHERE `file_id` = %s", [file_id])


def purge_older_than(days: float) -> List[str]:
    """删除超过保留期的行，返回被删行的 ``stored_path``（供调用方删文件）。"""
    rows = _fetch_all(
        f"SELECT `stored_path` FROM `{TABLE}` "
        "WHERE `created_at` < (NOW() - INTERVAL %s DAY)",
        [float(days)],
    )
    paths = [str(r.get("stored_path") or "") for r in rows if r.get("stored_path")]
    if rows:
        _execute(
            f"DELETE FROM `{TABLE}` WHERE `created_at` < (NOW() - INTERVAL %s DAY)",
            [float(days)],
        )
    return paths


# ============================================================
# 读
# ============================================================
def get(file_id: str) -> Optional[Dict[str, Any]]:
    if not file_id:
        return None
    return _fetch_one(f"SELECT * FROM `{TABLE}` WHERE `file_id` = %s", [file_id])


def get_many(file_ids: Sequence[str]) -> List[Dict[str, Any]]:
    """批量取（不保证顺序；调用方自行按需排列）。"""
    ids = [str(x) for x in (file_ids or []) if x]
    if not ids:
        return []
    marks = ", ".join(["%s"] * len(ids))
    return _fetch_all(f"SELECT * FROM `{TABLE}` WHERE `file_id` IN ({marks})", ids)


def list_by_thread(thread_id: str, *, limit: int = 50) -> List[Dict[str, Any]]:
    """某会话的附件（按上传顺序）。"""
    return _fetch_all(
        f"SELECT * FROM `{TABLE}` WHERE `thread_id` = %s ORDER BY `id` ASC LIMIT %s",
        [thread_id, int(limit)],
    )


def list_recent(thread_id: str, *, hours: float = 2, limit: int = 6) -> List[Dict[str, Any]]:
    """会话内最近 N 小时解析成功的附件（供「追问时没重新上传」的场景）。"""
    return _fetch_all(
        f"SELECT * FROM `{TABLE}` WHERE `thread_id` = %s AND `parse_status` = 'ready' "
        "AND `created_at` > (NOW() - INTERVAL %s HOUR) ORDER BY `id` DESC LIMIT %s",
        [thread_id, float(hours), int(limit)],
    )


def find_by_sha(thread_id: str, sha256: str) -> Optional[Dict[str, Any]]:
    """同会话内内容相同的附件（调用方据此复用旧记录）。"""
    if not sha256:
        return None
    return _fetch_one(
        f"SELECT * FROM `{TABLE}` WHERE `thread_id` = %s AND `sha256` = %s "
        "ORDER BY `id` ASC LIMIT 1",
        [thread_id, sha256],
    )


def counts() -> Dict[str, int]:
    """存储/解析现状（``core.attachments.describe()`` 与 ``/api/portal/storage`` 用）。"""
    row = _fetch_one(
        f"SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN `status` = 'tmp' THEN 1 ELSE 0 END) AS staged, "
        "SUM(CASE WHEN `status` = 'sent' THEN 1 ELSE 0 END) AS sent, "
        "SUM(CASE WHEN `parse_status` = 'ready' THEN 1 ELSE 0 END) AS ready, "
        "SUM(CASE WHEN `parse_status` = 'failed' THEN 1 ELSE 0 END) AS failed "
        f"FROM `{TABLE}`"
    ) or {}
    return {k: int(row.get(k) or 0) for k in ("total", "staged", "sent", "ready", "failed")}


# ============================================================
# 行 → DTO
# ============================================================
def _label(row: Dict[str, Any]) -> str:
    """「Excel 工作簿 · 3 张表 · 200 行」这样的一行人话摘要。"""
    fmt = str(row.get("parse_format") or "")
    head = _FORMAT_LABEL.get(fmt) or ("文档" if row.get("kind") != "image" else "图片")
    bits = [head]
    if fmt == "xlsx":
        if row.get("sheets"):
            bits.append(f"{int(row['sheets'])} 张表")
        if row.get("row_count"):
            bits.append(f"{int(row['row_count'])} 行")
    elif fmt == "pdf":
        if row.get("pages"):
            bits.append(f"{int(row['pages'])} 页")
        elif row.get("chars"):
            bits.append(f"{int(row['chars'])} 字")
    elif fmt == "docx":
        if row.get("chars"):
            bits.append(f"{int(row['chars'])} 字")
    elif fmt in ("csv", "text", "markdown", "json", "html"):
        if row.get("row_count"):
            bits.append(f"{int(row['row_count'])} 行")
        elif row.get("chars"):
            bits.append(f"{int(row['chars'])} 字")
    return " · ".join(bits)


def to_dto(row: Optional[Dict[str, Any]], *, preview_base: str = "") -> Optional[Dict[str, Any]]:
    """行 → 对外 DTO（camelCase）。

    字段与 ``POST /api/chat/upload`` 的 ``files[]`` 一致，前端同一套解析代码即可
    处理「刚上传」与「历史回放」两种来源。
    """
    if not row:
        return None
    rel = str(row.get("stored_path") or "")
    preview = ""
    if rel:
        base = preview_base.rstrip("/")
        preview = f"{base}/download?filename={quote(rel)}&inline=1"
    return {
        "file_id": str(row.get("file_id") or ""),
        "attachmentId": str(row.get("file_id") or ""),
        "thread_id": row.get("thread_id"),
        "name": str(row.get("name") or ""),
        "ext": str(row.get("ext") or ""),
        "kind": str(row.get("kind") or "document"),
        "mime": str(row.get("mime") or "application/octet-stream"),
        "size": int(row.get("bytes") or 0),
        "bytes": int(row.get("bytes") or 0),
        "sha256": row.get("sha256"),
        "status": str(row.get("status") or "tmp"),
        "parseStatus": row.get("parse_status"),
        "format": row.get("parse_format"),
        "pages": int(row.get("pages") or 0),
        "sheets": int(row.get("sheets") or 0),
        "rows": int(row.get("row_count") or 0),
        "chars": int(row.get("chars") or 0),
        "summaryLine": _label(row) if row.get("parse_status") else "",
        "error": row.get("parse_error"),
        "path": rel,
        "previewUrl": preview,
        "createdAt": (
            row["created_at"].strftime("%Y-%m-%d %H:%M:%S")
            if hasattr(row.get("created_at"), "strftime")
            else (str(row.get("created_at")) if row.get("created_at") else None)
        ),
    }
