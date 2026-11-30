# -*- coding: utf-8 -*-
"""core.attachment_repo —— ``chat_attachment`` 表的读写（纯 DAO）。

为什么单独一层
--------------
``core.attachment_store`` 只该操心**文件系统语义**（落盘、路径清洗、清理），
一旦把 SQL 也写进去，单测就得同时准备 sqlite 与磁盘目录。本模块把「行的读写」
隔离出来：

    from core import attachment_repo as repo
    repo.insert({"file_id": ..., "name": ..., ...})

SQLite 是服务侧的运行账本（``data/store/service.sqlite3``），**不是** MES 业务库；
MES 库永远只读。异常原样向上抛，由调用方翻译成「归档库不可用」之类的可读提示。

行 → 前端 DTO 的翻译放在 :func:`to_dto`，因为 API 字段名（camelCase、派生字段
``previewUrl``）属于「对外契约」，路由层不该各自拼一遍。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Iterable, Optional
from urllib.parse import quote

from core import sqlite_store

logger = logging.getLogger("mes.attachment_repo")

TABLE = "chat_attachment"

#: 可写列（白名单，防止把任意键拼进 SQL）
COLUMNS: tuple[str, ...] = (
    "file_id", "thread_id", "name", "stored_name", "ext", "kind", "format",
    "mime", "bytes", "sha256", "stored_path", "status",
    "parse_status", "pages", "sheets", "row_count", "chars",
    "summary", "parse_error", "parsed_at", "created_at", "updated_at",
)

#: 解析结果列（``update_parse`` 专用）
_PARSE_COLUMNS: tuple[str, ...] = (
    "format", "parse_status", "pages", "sheets", "row_count",
    "chars", "summary", "parse_error", "parsed_at", "updated_at",
)

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

_FORMAT_LABEL = {
    "text": "纯文本",
    "markdown": "Markdown",
    "csv": "CSV 表格",
    "tsv": "TSV 表格",
    "json": "JSON",
    "html": "HTML",
    "docx": "Word 文档",
    "xlsx": "Excel 工作簿",
    "xls": "Excel 工作簿",
    "pptx": "PPT 演示文稿",
    "ppt": "PPT 演示文稿",
    "pdf": "PDF 文档",
    "image": "图片", "table": "表格",
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _row_dict(row: Any) -> Optional[dict[str, Any]]:
    return dict(row) if row is not None else None


# ============================================================
# 写
# ============================================================
def insert(row: dict[str, Any]) -> None:
    """插入一行（``file_id`` 唯一）。重复插入抛 ``IntegrityError``。"""
    fields = dict(row)
    fields.setdefault("created_at", _now())
    fields.setdefault("updated_at", fields["created_at"])
    cols = [c for c in COLUMNS if c in fields]
    if not cols:
        raise ValueError("insert 需要至少一个字段")
    placeholders = ", ".join(["?"] * len(cols))
    sql = (
        f"INSERT INTO {TABLE} ({', '.join(cols)}) VALUES ({placeholders})"
    )
    sqlite_store.execute(sql, [fields[c] for c in cols])


def upsert(row: dict[str, Any]) -> None:
    """插入或忽略（旧附件回填索引用；不覆盖已有解析结果）。"""
    fields = dict(row)
    fields.setdefault("created_at", _now())
    fields.setdefault("updated_at", fields["created_at"])
    cols = [c for c in COLUMNS if c in fields]
    if not cols:
        raise ValueError("upsert 需要至少一个字段")
    placeholders = ", ".join(["?"] * len(cols))
    sql = (
        f"INSERT INTO {TABLE} ({', '.join(cols)}) VALUES ({placeholders}) "
        "ON CONFLICT(file_id) DO NOTHING"
    )
    sqlite_store.execute(sql, [fields[c] for c in cols])


def update(file_id: str, fields: dict[str, Any]) -> int:
    """按 ``file_id`` 更新可写列；返回受影响行数。"""
    allowed = set(COLUMNS)
    pairs = [(k, v) for k, v in (fields or {}).items() if k in allowed]
    if not pairs:
        return 0
    if not any(k == "updated_at" for k, _ in pairs):
        pairs.append(("updated_at", _now()))
    sets = ", ".join(f"{k} = ?" for k, _ in pairs)
    values = [v for _, v in pairs] + [file_id]
    return sqlite_store.execute(
        f"UPDATE {TABLE} SET {sets} WHERE file_id = ?", values
    )


def update_parse(file_id: str, fields: dict[str, Any]) -> int:
    """只更新解析结果列（防止误改 ``stored_path`` / ``sha256``）。"""
    allowed = set(_PARSE_COLUMNS)
    pairs = [(k, v) for k, v in (fields or {}).items() if k in allowed]
    if not pairs:
        return 0
    if "updated_at" not in dict(pairs):
        pairs.append(("updated_at", _now()))
    sets = ", ".join(f"{k} = ?" for k, _ in pairs)
    values = [v for _, v in pairs] + [file_id]
    return sqlite_store.execute(
        f"UPDATE {TABLE} SET {sets} WHERE file_id = ?", values
    )


def delete(file_id: str) -> int:
    return sqlite_store.execute(f"DELETE FROM {TABLE} WHERE file_id = ?", [file_id])


def delete_by_stored(thread_id: str, stored_name: str) -> int:
    return sqlite_store.execute(
        f"DELETE FROM {TABLE} WHERE thread_id = ? AND stored_name = ?",
        [thread_id, stored_name],
    )


def purge_older_than(days: float) -> list[str]:
    """删除超过保留期的行，返回被删行的 ``stored_path``（供调用方删文件）。"""
    cutoff = (datetime.now() - timedelta(days=float(days))).isoformat(timespec="seconds")
    rows = sqlite_store.query(
        f"SELECT stored_path FROM {TABLE} WHERE created_at < ?", [cutoff]
    )
    paths = [str(r.get("stored_path") or "") for r in rows if r.get("stored_path")]
    if rows:
        sqlite_store.execute(f"DELETE FROM {TABLE} WHERE created_at < ?", [cutoff])
    return paths


# ============================================================
# 读
# ============================================================
def get(file_id: str) -> Optional[dict[str, Any]]:
    if not file_id:
        return None
    rows = sqlite_store.query(
        f"SELECT * FROM {TABLE} WHERE file_id = ? LIMIT 1", [str(file_id)]
    )
    return rows[0] if rows else None


def get_many(file_ids: Iterable[str]) -> list[dict[str, Any]]:
    ids = [str(x) for x in (file_ids or []) if x]
    if not ids:
        return []
    marks = ", ".join(["?"] * len(ids))
    return sqlite_store.query(
        f"SELECT * FROM {TABLE} WHERE file_id IN ({marks})", ids
    )


def get_by_stored(thread_id: str, stored_name: str) -> Optional[dict[str, Any]]:
    rows = sqlite_store.query(
        f"SELECT * FROM {TABLE} WHERE thread_id = ? AND stored_name = ? "
        "ORDER BY id DESC LIMIT 1",
        [str(thread_id or ""), str(stored_name or "")],
    )
    return rows[0] if rows else None


def get_by_name(thread_id: str, name: str) -> Optional[dict[str, Any]]:
    rows = sqlite_store.query(
        f"SELECT * FROM {TABLE} WHERE thread_id = ? AND name = ? "
        "ORDER BY id DESC LIMIT 1",
        [str(thread_id or ""), str(name or "")],
    )
    return rows[0] if rows else None


def list_by_thread(thread_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
    return sqlite_store.query(
        f"SELECT * FROM {TABLE} WHERE thread_id = ? ORDER BY id ASC LIMIT ?",
        [str(thread_id or ""), int(limit)],
    )


def list_recent(thread_id: str, *, hours: float = 2, limit: int = 6) -> list[dict[str, Any]]:
    cutoff = (datetime.now() - timedelta(hours=float(hours))).isoformat(timespec="seconds")
    return sqlite_store.query(
        f"SELECT * FROM {TABLE} WHERE thread_id = ? AND parse_status = 'ready' "
        "AND created_at > ? ORDER BY id DESC LIMIT ?",
        [str(thread_id or ""), cutoff, int(limit)],
    )


def find_by_sha(thread_id: str, sha256: str) -> Optional[dict[str, Any]]:
    if not sha256:
        return None
    rows = sqlite_store.query(
        f"SELECT * FROM {TABLE} WHERE thread_id = ? AND sha256 = ? "
        "ORDER BY id ASC LIMIT 1",
        [str(thread_id or ""), str(sha256)],
    )
    return rows[0] if rows else None


def counts() -> dict[str, int]:
    row = sqlite_store.query(
        f"SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN kind = 'image' THEN 1 ELSE 0 END) AS images, "
        "SUM(CASE WHEN kind = 'document' THEN 1 ELSE 0 END) AS documents, "
        "SUM(CASE WHEN parse_status = 'ready' THEN 1 ELSE 0 END) AS ready, "
        "SUM(CASE WHEN parse_status = 'failed' THEN 1 ELSE 0 END) AS failed "
        f"FROM {TABLE}"
    )
    data = row[0] if row else {}
    return {
        k: int(data.get(k) or 0)
        for k in ("total", "images", "documents", "ready", "failed")
    }


# ============================================================
# 行 → DTO
# ============================================================
def _norm_kind(row: dict[str, Any]) -> tuple[str, str | None]:
    """返回 ``(kind, format)``。

    旧版的 ``kind`` 存的是解析类型（table/pdf/docx…），新版的 ``kind`` 是文件
    类型（document/image），解析类型挪到 ``format``。这里统一归一，旧记录也能
    正确渲染。
    """
    raw_kind = str(row.get("kind") or "").strip()
    ext = str(row.get("ext") or "").lower()
    fmt = str(row.get("format") or "").strip() or None
    if raw_kind in ("document", "image"):
        return raw_kind, fmt
    # 旧记录：kind 其实是解析类型
    if raw_kind:
        fmt = fmt or raw_kind
    return ("image" if ext in _IMAGE_EXTS else "document"), fmt


def _label(row: dict[str, Any]) -> str:
    """「Excel 工作簿 · 3 张表 · 200 行」这样的一行人话摘要。"""
    kind, fmt = _norm_kind(row)
    if kind == "image":
        head = "图片"
    else:
        head = _FORMAT_LABEL.get(str(fmt or "").lower()) or (str(fmt).upper() if fmt else "文档")
    bits = [head]
    if int(row.get("sheets") or 0):
        bits.append(f"{int(row['sheets'])} 张表")
    if int(row.get("pages") or 0):
        bits.append(f"{int(row['pages'])} 页")
    if int(row.get("row_count") or 0) and not int(row.get("pages") or 0):
        bits.append(f"{int(row['row_count'])} 行")
    return " · ".join(bits)


def to_dto(row: Optional[dict[str, Any]], *, preview_base: str = "") -> Optional[dict[str, Any]]:
    """行 → 对外 DTO（camelCase，与长城 ``cc_chat_attachment`` 对齐）。

    字段与 ``POST /api/v1/portal/upload`` 的 ``saved[]`` 一致，前端同一套解析
    代码即可处理「刚上传」与「历史回放」两种来源。
    """
    if not row:
        return None
    kind, fmt = _norm_kind(row)
    thread_id = str(row.get("thread_id") or "")
    stored_name = str(row.get("stored_name") or "")
    rel = str(row.get("stored_path") or "")
    preview = ""
    if thread_id and stored_name:
        base = preview_base.rstrip("/")
        preview = (
            f"{base}/api/v1/portal/files/{quote(thread_id, safe='')}/"
            f"{quote(stored_name, safe='')}?inline=1"
        )
    created = row.get("created_at")
    created_text = (
        created.strftime("%Y-%m-%d %H:%M:%S")
        if hasattr(created, "strftime")
        else (str(created) if created else None)
    )
    size = int(row.get("bytes") or 0)
    return {
        "file_id": str(row.get("file_id") or ""),
        "attachmentId": str(row.get("file_id") or ""),
        "thread_id": thread_id or None,
        "name": str(row.get("name") or ""),
        "stored_name": stored_name,
        "ext": str(row.get("ext") or ""),
        "kind": kind,
        "format": fmt,
        "mime": str(row.get("mime") or "application/octet-stream"),
        "size": size,
        "bytes": size,
        "sha256": row.get("sha256"),
        "status": str(row.get("status") or "sent"),
        "parseStatus": row.get("parse_status"),
        "pages": int(row.get("pages") or 0),
        "sheets": int(row.get("sheets") or 0),
        "rows": int(row.get("row_count") or 0),
        "chars": int(row.get("chars") or 0),
        "summaryLine": _label(row) if row.get("parse_status") else "",
        "summary": str(row.get("summary") or ""),
        "error": row.get("parse_error"),
        "path": rel,
        "previewUrl": preview,
        "createdAt": created_text,
    }
