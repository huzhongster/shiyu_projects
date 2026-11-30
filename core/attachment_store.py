# -*- coding: utf-8 -*-
"""附件落盘与索引 —— 对话里上传的图片/文档存到哪里、怎么找回、怎么删。

## 目录布局

::

    data/uploads/<thread_id>/20261124-153012-glue_sample.csv
    data/uploads/<thread_id>/<同名>.meta.json

每个文件旁边放一份 ``.meta.json``（原始文件名、大小、sha256、file_id、解析统计）。
**原始文件名留在 meta 里，磁盘文件名做清洗** —— 中文与空格在 URL 里会被转义，
磁盘上用清洗过的名字更稳，但用户看到的必须是原名。

SQLite 的 ``chat_attachment`` 是**索引 + 解析摘要**，磁盘文件与 meta.json 是
真身。两者不一致时以磁盘为准、索引可重建：旧附件第一次被列出/引用时会自动
回填索引，不需要停机迁移。

## 限额从 ``conf/attachment_limits.json`` 读

不在代码里写死：限额属于运维配置，改了不该改代码。读取带 mtime 缓存，
改文件即生效。图片和文档使用不同的大小上限。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from core import attachment_repo as repo
from core import paths
from core.api_errors import ApiError, ErrorCode

logger = logging.getLogger("mes.attachment_store")

__all__ = [
    "UPLOAD_ROOT",
    "LIMITS_PATH",
    "IMAGE_EXTS",
    "limits",
    "defaults",
    "check_file",
    "kind_of",
    "mime_of",
    "save",
    "thread_dir",
    "list_files",
    "list_all",
    "resolve",
    "resolve_ref",
    "get_by_id",
    "delete",
    "prune",
    "read_meta",
    "safe_thread",
    "write_meta",
    "record_of",
    "public_limits",
    "to_record",
]

UPLOAD_ROOT = paths.UPLOAD_DIR
LIMITS_PATH = paths.CONF_DIR / "attachment_limits.json"

#: 图片后缀（与长城的 IMAGE_EXTS 对齐；webp/bmp/gif 也收，前端预览按 mime 走）
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

#: 限额文件缺失/损坏时的兜底值（与仓库里的 conf/attachment_limits.json 一致）。
_DEFAULTS: dict[str, Any] = {
    "max_file_bytes": 100 * 1024 * 1024,
    "max_image_bytes": 10 * 1024 * 1024,
    "max_files_per_request": 20,
    "max_images_per_request": 10,
    "max_documents_per_request": 10,
    "max_total_bytes": 200 * 1024 * 1024,
    "max_chars_per_file": 60_000,
    "max_chars_total": 120_000,
    "max_preview_chars": 2_000,
    "retention_days": 14,
    "ttl_days": 7,
    "inline_chars": 6_000,
    "inline_total_chars": 12_000,
    "inline_table_rows": 20,
    "inline_sheets": 3,
    "parse_timeout_s": 30,
    "mm_timeout_s": 60,
    "pdf_vision_enabled": True,
    "pdf_vision_pages": 3,
    "docx_images_enabled": True,
    "docx_image_max": 10,
    "docx_image_min_bytes": 4096,
    "recent_context": True,
    "recent_context_chars": 800,
    "recent_context_hours": 2,
    "allowed_extensions": [
        ".csv", ".tsv", ".txt", ".json", ".md", ".html", ".htm",
        ".log", ".sql", ".xlsx", ".xls", ".pdf", ".docx", ".pptx", ".ppt",
        ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif",
    ],
    "rejected_with_hint": {
        ".doc": "老版 .doc 需要 antiword，当前不支持；请另存为 .docx 或 .txt 再上传",
        ".zip": "请先解压，只上传里面的 .csv / .xlsx / .txt / 图片",
        ".rar": "请先解压，只上传里面的 .csv / .xlsx / .txt / 图片",
        ".exe": "可执行文件不能作为附件",
    },
}

_MIME_TYPES = {
    ".csv": "text/csv; charset=utf-8",
    ".tsv": "text/tab-separated-values; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".sql": "text/plain; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
}

_LIMITS_CACHE: tuple[float, dict[str, Any]] | None = None

#: 磁盘文件名的非法字符（保留中文，禁止路径分隔与 ``..``）。
_UNSAFE = re.compile(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", re.UNICODE)


def defaults() -> dict[str, Any]:
    """兜底限额的副本（测试与 ``/portal/limits`` 用）。"""
    return json.loads(json.dumps(_DEFAULTS))


def limits() -> dict[str, Any]:
    """读限额配置（按 mtime 缓存，改文件即生效）。"""
    global _LIMITS_CACHE
    try:
        mtime = LIMITS_PATH.stat().st_mtime
    except OSError:
        return defaults()
    if _LIMITS_CACHE and _LIMITS_CACHE[0] == mtime:
        return _LIMITS_CACHE[1]
    try:
        raw = json.loads(LIMITS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return defaults()
    merged = defaults()
    merged.update({k: v for k, v in raw.items() if not k.startswith("_")})
    # rejected_with_hint 是整段替换，缺 key 时补默认值，避免配置只写了 .doc 就丢掉 .exe 提示
    hints = defaults().get("rejected_with_hint") or {}
    hints.update(merged.get("rejected_with_hint") or {})
    merged["rejected_with_hint"] = hints
    _LIMITS_CACHE = (mtime, merged)
    return merged


def _safe_thread(thread_id: str) -> str:
    cleaned = "".join(ch for ch in (thread_id or "") if ch.isalnum() or ch in "-_")[:80]
    return cleaned or "default"


def safe_thread(thread_id: str) -> str:
    """公开的会话目录名清洗（供 attachment_parse 等模块复用）。"""
    return _safe_thread(thread_id)


def thread_dir(thread_id: str, *, create: bool = True) -> Path:
    path = (UPLOAD_ROOT / _safe_thread(thread_id)).resolve()
    try:
        path.relative_to(UPLOAD_ROOT.resolve())
    except ValueError:  # pragma: no cover - _safe_thread 已过滤分隔符
        raise ApiError(ErrorCode.PATH_FORBIDDEN, "附件目录越界", detail=str(path)) from None
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_filename(name: str) -> str:
    """原始文件名 → 磁盘安全名（保留中文与扩展名）。"""
    base = Path(str(name or "")).name  # 去掉任何目录部分
    stem = _UNSAFE.sub("-", Path(base).stem).strip(".-") or "file"
    suffix = _UNSAFE.sub("", Path(base).suffix).lower()
    return f"{stem[:80]}{suffix}"


def _ext(name: str) -> str:
    return Path(str(name or "")).suffix.lower()


def kind_of(ext: str) -> str:
    """``.png`` → ``image``，其余 → ``document``。"""
    return "image" if str(ext or "").lower() in IMAGE_EXTS else "document"


def mime_of(ext: str) -> str:
    return _MIME_TYPES.get(str(ext or "").lower(), "application/octet-stream")


def reject_hint(ext: str) -> str:
    """被拒格式的转换建议（``conf/attachment_limits.json`` 里配的）。"""
    table = limits().get("rejected_with_hint") or {}
    return str(
        table.get(ext)
        or "只支持文本 / 表格 / 文档 / 图片："
        "csv / tsv / txt / md / json / html / log / sql / xlsx / xls / pdf / docx / pptx / ppt / png / jpg"
    )


def check_file(name: str, size: int) -> None:
    """校验单个文件是否可以接收。不合规抛 400。"""
    cfg = limits()
    ext = _ext(name)
    allowed = [str(item).lower() for item in cfg.get("allowed_extensions") or []]
    if not ext:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"文件没有扩展名：{name}",
            hint=reject_hint(""),
        )
    if ext not in allowed:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"不支持的文件类型：{ext}",
            hint=reject_hint(ext),
            detail={"allowed": allowed},
        )
    if size <= 0:
        raise ApiError(ErrorCode.BAD_PARAM, f"空文件：{name}", hint="换一个非空文件")
    kind = kind_of(ext)
    key = "max_image_bytes" if kind == "image" else "max_file_bytes"
    max_bytes = int(cfg.get(key) or _DEFAULTS[key])
    if size > max_bytes:
        label = "图片" if kind == "image" else "文件"
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"{label}过大：{name}（{size} 字节，上限 {max_bytes}）",
            hint=f"上限 {max_bytes // (1024 * 1024)} MB；可先压缩/抽样再上传",
            detail={"size": size, "max_bytes": max_bytes, "kind": kind},
        )


def new_file_id() -> str:
    """12 位十六进制随机 id（URL 友好、足够短、不撞）。"""
    return uuid.uuid4().hex[:12]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(paths.PROJECT_ROOT).as_posix()
    except ValueError:  # pragma: no cover - 目录被挪到项目外
        return path.as_posix()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ============================================================
# 落盘
# ============================================================
def save(
    name: str,
    data: bytes,
    *,
    thread_id: str = "default",
    extra: dict[str, Any] | None = None,
    file_id: str | None = None,
) -> dict[str, Any]:
    """把一份上传内容落盘，返回记录（含 ``path`` 与 ``meta_path``）。

    同名文件不会覆盖：后到的加 ``-2`` ``-3`` 序号。覆盖会让已经出现在会话里的
    下载链接指向**另一份内容**，那是比报错更糟的事。
    """
    check_file(name, len(data))
    directory = thread_dir(thread_id)

    safe = _safe_filename(name)
    target = directory / f"{time.strftime('%Y%m%d-%H%M%S')}-{safe}"
    if target.exists():
        suffix = target.suffix
        stem = target.name[: -len(suffix)] if suffix else target.name
        for index in range(2, 1000):
            candidate = directory / f"{stem}-{index}{suffix}"
            if not candidate.exists():
                target = candidate
                break

    target.write_bytes(data)
    digest = _sha256(data)
    ext = _ext(name)
    kind = kind_of(ext)
    fid = str(file_id or new_file_id())
    stored_path = _rel(target)
    meta: dict[str, Any] = {
        "file_id": fid,
        "name": name,
        "stored_name": target.name,
        "ext": ext,
        "kind": kind,
        "mime": mime_of(ext),
        "bytes": len(data),
        "sha256": digest,
        "thread_id": _safe_thread(thread_id),
        "status": "sent",
        "created_at": _now(),
        "stored_path": stored_path,
        "download_path": stored_path,
        "path": str(target),
    }
    if extra:
        payload = dict(extra)
        legacy_kind = payload.pop("kind", None)
        if legacy_kind and legacy_kind not in ("document", "image"):
            payload.setdefault("format", legacy_kind)
        # 基础身份字段不允许被 extra 覆盖
        payload.pop("file_id", None)
        payload.pop("stored_name", None)
        payload.pop("stored_path", None)
        meta.update(payload)
    meta.setdefault("parse_status", None)
    meta.setdefault("summary", "")
    meta.setdefault("parse_error", None)
    meta.setdefault("parsed_at", None)

    meta_path = target.with_suffix(target.suffix + ".meta.json")
    try:
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:  # 元信息写不下不影响文件本身可用
        meta["meta_path"] = ""
    else:
        meta["meta_path"] = str(meta_path)
    return meta


def read_meta(path: Path) -> dict[str, Any]:
    candidate = Path(path)
    if not candidate.name.endswith(".meta.json"):
        candidate = candidate.with_suffix(candidate.suffix + ".meta.json")
    try:
        return json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def write_meta(path: Path, meta: dict[str, Any]) -> Path:
    """把解析结果写回 ``.meta.json``（与 SQLite 双写，磁盘是兜底真身）。"""
    target = Path(path)
    meta_path = target.with_suffix(target.suffix + ".meta.json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta_path


def record_of(meta: dict[str, Any]) -> dict[str, Any]:
    """``save()`` / meta.json 的返回 → 统一内部记录（含绝对路径）。"""
    path = Path(str(meta.get("path") or ""))
    if not path.is_file() and meta.get("stored_path"):
        path = paths.PROJECT_ROOT / str(meta["stored_path"])
    thread_id = str(meta.get("thread_id") or "default")
    return _record_from_meta(thread_id, path, meta)


# ============================================================
# 记录归一化
# ============================================================
def _legacy_file_id(stored_name: str) -> str:
    """旧附件没有 file_id：按磁盘名派生稳定 id（同名文件不会重复）。"""
    return hashlib.sha1(str(stored_name or "").encode("utf-8")).hexdigest()[:12]


def to_record(row: dict[str, Any], *, absolute_path: bool = False) -> dict[str, Any]:
    """SQLite 行 → 内部记录（snake_case，兼容旧 ``list_files`` 调用方）。"""
    dto = repo.to_dto(row) or {}
    record: dict[str, Any] = {
        **dto,
        "stored_name": str(row.get("stored_name") or ""),
        "stored_path": str(row.get("stored_path") or ""),
        "parse_status": row.get("parse_status"),
        "summary": str(row.get("summary") or ""),
        "summary_line": dto.get("summaryLine") or "",
        "parse_error": row.get("parse_error"),
        "preview_url": dto.get("previewUrl") or "",
    }
    if absolute_path and record["stored_path"]:
        record["path"] = str((paths.PROJECT_ROOT / record["stored_path"]).resolve())
    return record


_FORMAT_LABEL = {
    "text": "纯文本", "markdown": "Markdown", "csv": "CSV 表格",
    "tsv": "TSV 表格", "json": "JSON", "html": "HTML", "docx": "Word 文档",
    "xlsx": "Excel 工作簿", "xls": "Excel 工作簿", "pdf": "PDF 文档",
    "pptx": "PPT 演示文稿", "ppt": "PPT 演示文稿",
    "image": "图片", "table": "表格",
}


def _label_of(kind: str, fmt: str, sheets: int, pages: int, rows: int) -> str:
    head = "图片" if kind == "image" else (_FORMAT_LABEL.get(fmt) or (fmt.upper() if fmt else "文档"))
    bits = [head]
    if sheets:
        bits.append(f"{sheets} 张表")
    if pages:
        bits.append(f"{pages} 页")
    if rows and not pages:
        bits.append(f"{rows} 行")
    return " · ".join(bits)


def _record_from_meta(thread_id: str, path: Path, meta: dict[str, Any]) -> dict[str, Any]:
    ext = str(meta.get("ext") or _ext(path.name)).lower()
    stats = meta.get("stats") if isinstance(meta.get("stats"), dict) else {}
    raw_kind = str(meta.get("kind") or "").strip()
    fmt = str(meta.get("format") or stats.get("format") or "").strip() or None
    if raw_kind and raw_kind not in ("document", "image"):
        fmt = fmt or raw_kind
    kind = raw_kind if raw_kind in ("document", "image") else kind_of(ext)
    pages = int(meta.get("pages") or stats.get("pages") or 0)
    sheets = int(meta.get("sheets") or stats.get("sheets") or 0)
    rows = int(meta.get("row_count") or meta.get("rows") or stats.get("rows") or 0)
    stored_name = path.name
    file_id = str(meta.get("file_id") or "").strip() or _legacy_file_id(stored_name)
    stored_path = _rel(path)
    record: dict[str, Any] = {
        "file_id": file_id,
        "attachmentId": file_id,
        "thread_id": _safe_thread(thread_id),
        "name": meta.get("name") or path.name,
        "stored_name": stored_name,
        "ext": ext,
        "kind": kind,
        "format": fmt,
        "mime": meta.get("mime") or mime_of(ext),
        "bytes": int(meta.get("bytes") or path.stat().st_size),
        "size": int(meta.get("bytes") or path.stat().st_size),
        "sha256": meta.get("sha256", ""),
        "status": meta.get("status") or "sent",
        "parse_status": meta.get("parse_status"),
        "parseStatus": meta.get("parse_status"),
        "pages": pages,
        "sheets": sheets,
        "rows": rows,
        "chars": int(meta.get("chars") or 0),
        "summary": str(meta.get("summary") or ""),
        "summary_line": str(
            meta.get("summary_line")
            or meta.get("format_label")
            or _label_of(kind, str(fmt or ""), sheets, pages, rows)
        ),
        "summaryLine": str(
            meta.get("summary_line")
            or meta.get("format_label")
            or _label_of(kind, str(fmt or ""), sheets, pages, rows)
        ),
        "parse_error": meta.get("parse_error"),
        "parsed_at": meta.get("parsed_at"),
        "created_at": meta.get("created_at")
        or datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
        "stored_path": stored_path,
        "path": str(path),
        "preview_url": (
            f"/api/v1/portal/files/{thread_id}/{path.name}?inline=1"
        ),
        "previewUrl": (
            f"/api/v1/portal/files/{thread_id}/{path.name}?inline=1"
        ),
    }
    return record


def _index_legacy(records: Iterable[dict[str, Any]]) -> None:
    """把磁盘上还没有索引的旧附件补进 SQLite（best-effort，不阻塞读）。"""
    for record in records:
        file_id = str(record.get("file_id") or "")
        if not file_id:
            continue
        try:
            if repo.get(file_id):
                continue
            repo.upsert(
                {
                    "file_id": file_id,
                    "thread_id": str(record.get("thread_id") or ""),
                    "name": str(record.get("name") or ""),
                    "stored_name": str(record.get("stored_name") or ""),
                    "ext": str(record.get("ext") or ""),
                    "kind": str(record.get("kind") or "document"),
                    "format": record.get("format"),
                    "mime": str(record.get("mime") or "application/octet-stream"),
                    "bytes": int(record.get("bytes") or 0),
                    "sha256": record.get("sha256"),
                    "stored_path": str(record.get("stored_path") or ""),
                    "status": str(record.get("status") or "sent"),
                    "parse_status": record.get("parse_status"),
                    "pages": int(record.get("pages") or 0),
                    "sheets": int(record.get("sheets") or 0),
                    "row_count": int(record.get("rows") or 0),
                    "chars": int(record.get("chars") or 0),
                    "summary": str(record.get("summary") or ""),
                    "parse_error": record.get("parse_error"),
                    "parsed_at": record.get("parsed_at"),
                    "created_at": str(record.get("created_at") or _now()),
                }
            )
        except Exception as exc:  # noqa: BLE001 - 索引失败不影响文件可用
            logger.warning("旧附件索引回填失败 | file_id=%s error=%s", file_id, exc)


# ============================================================
# 查询
# ============================================================
def list_files(thread_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """列出某个会话的上传文件（新→旧）。读 meta 补原始文件名。

    同时把没有索引的旧文件补进 SQLite；索引只用于摘要/去重/工具读取，
    磁盘文件仍是唯一真身。
    """
    directory = thread_dir(thread_id, create=False)
    if not directory.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(directory.iterdir(), reverse=True):
        if path.is_dir() or path.name.endswith(".meta.json"):
            continue
        meta = read_meta(path)
        out.append(_record_from_meta(thread_id, path, meta))
        if len(out) >= limit:
            break
    _index_legacy(out)
    return out


def list_all(*, limit: int = 200) -> list[dict[str, Any]]:
    """列出全部会话的上传文件（管理页用），按目录 mtime 倒序。"""
    if not UPLOAD_ROOT.is_dir():
        return []
    dirs = [p for p in UPLOAD_ROOT.iterdir() if p.is_dir() and p.name != "tmp"]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    out: list[dict[str, Any]] = []
    for directory in dirs:
        for item in list_files(directory.name):
            item.setdefault("thread_id", directory.name)
            out.append(item)
            if len(out) >= limit:
                return out
    return out


def resolve(thread_id: str, stored_name: str) -> Path:
    """会话内文件名 → 绝对路径（越界/不存在都抛异常）。"""
    directory = thread_dir(thread_id, create=False)
    target = (directory / Path(str(stored_name)).name).resolve()
    try:
        target.relative_to(directory)
    except ValueError:
        raise ApiError(ErrorCode.PATH_FORBIDDEN, "附件路径越界", detail=str(target)) from None
    if not target.is_file() or target.name.endswith(".meta.json"):
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"附件不存在：{stored_name}",
            hint=f"GET /api/v1/portal/files?thread_id={thread_id} 可列出该会话的附件",
        )
    return target


def get_by_id(file_id: str) -> dict[str, Any] | None:
    """按 file_id 取记录（会校验磁盘文件仍存在；不存在返回 None）。"""
    row = repo.get(str(file_id or ""))
    if not row:
        return None
    path = paths.PROJECT_ROOT / str(row.get("stored_path") or "")
    if not path.is_file():
        return None
    return to_record(row, absolute_path=True)


def resolve_ref(thread_id: str, ref: str) -> dict[str, Any]:
    """按 ``file_id`` / ``stored_name`` / 显示名解析附件记录。

    新前端传 file_id，旧前端传 stored_name；两种都必须能工作。
    """
    value = str(ref or "").strip()
    if not value:
        raise ApiError(ErrorCode.BAD_PARAM, "附件引用为空")
    safe_thread = _safe_thread(thread_id)
    row = repo.get(value)
    if row and str(row.get("thread_id") or "") == safe_thread:
        path = paths.PROJECT_ROOT / str(row.get("stored_path") or "")
        if path.is_file():
            return to_record(row, absolute_path=True)
    for item in list_files(thread_id):
        if value in (str(item.get("stored_name") or ""), str(item.get("name") or "")):
            return item
    raise ApiError(
        ErrorCode.NOT_FOUND,
        f"附件不存在：{value}",
        hint=f"GET /api/v1/portal/files?thread_id={thread_id} 可列出该会话的附件",
    )


def delete(thread_id: str, stored_name: str) -> dict[str, Any]:
    """删掉一个附件及其 meta 与索引行。"""
    target = resolve(thread_id, stored_name)
    freed = target.stat().st_size
    meta_path = target.with_suffix(target.suffix + ".meta.json")
    target.unlink()
    removed_meta = False
    if meta_path.is_file():
        meta_path.unlink()
        removed_meta = True
    try:
        repo.delete_by_stored(_safe_thread(thread_id), target.name)
    except Exception as exc:  # noqa: BLE001 - 文件已删，索引失败只记日志
        logger.warning("附件索引删除失败 | thread=%s name=%s error=%s",
                       thread_id, target.name, exc)
    return {
        "thread_id": _safe_thread(thread_id),
        "stored_name": target.name,
        "freed_bytes": freed,
        "meta_removed": removed_meta,
    }


def delete_by_id(file_id: str) -> bool:
    row = repo.get(str(file_id or ""))
    if not row:
        return False
    thread_id = str(row.get("thread_id") or "")
    stored_name = str(row.get("stored_name") or "")
    if thread_id and stored_name:
        try:
            delete(thread_id, stored_name)
            return True
        except ApiError:
            pass
    repo.delete(str(file_id))
    return True


def prune(*, days: int = 0, dry_run: bool = True) -> dict[str, Any]:
    """清理超过保留期的附件。默认 ``dry_run=True`` —— 删文件必须显式确认。"""
    cfg = limits()
    keep_days = int(days or cfg.get("retention_days") or _DEFAULTS["retention_days"])
    cutoff = time.time() - keep_days * 86400
    candidates: list[dict[str, Any]] = []
    for directory in UPLOAD_ROOT.glob("*"):
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            if path.is_dir() or path.name.endswith(".meta.json"):
                continue
            stat = path.stat()
            if stat.st_mtime < cutoff:
                candidates.append(
                    {
                        "thread_id": directory.name,
                        "stored_name": path.name,
                        "bytes": stat.st_size,
                        "mtime": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime)),
                    }
                )
    deleted = 0
    if not dry_run:
        for item in candidates:
            try:
                resolve(item["thread_id"], item["stored_name"])
                delete(item["thread_id"], item["stored_name"])
                deleted += 1
            except ApiError:
                continue
    return {
        "keep_days": keep_days,
        "dry_run": bool(dry_run),
        "candidates": len(candidates),
        "deleted": deleted,
        "freed_bytes": sum(item["bytes"] for item in candidates) if not dry_run else 0,
        "items": candidates[:200],
    }


def public_limits(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """暴露给前端的限额（不含服务端路径等内部信息）。"""
    cfg = cfg or limits()
    return {
        "maxFiles": int(cfg.get("max_files_per_request") or _DEFAULTS["max_files_per_request"]),
        "maxImages": int(cfg.get("max_images_per_request") or _DEFAULTS["max_images_per_request"]),
        "maxDocuments": int(
            cfg.get("max_documents_per_request") or _DEFAULTS["max_documents_per_request"]
        ),
        "maxMb": float(cfg.get("max_file_bytes") or _DEFAULTS["max_file_bytes"]) / (1024 * 1024),
        "maxImageMb": float(cfg.get("max_image_bytes") or _DEFAULTS["max_image_bytes"]) / (1024 * 1024),
        "maxTotalMb": float(cfg.get("max_total_bytes") or _DEFAULTS["max_total_bytes"]) / (1024 * 1024),
        "allowedExts": sorted(str(x).lower() for x in cfg.get("allowed_extensions") or []),
    }


def describe() -> dict[str, Any]:
    """存储现状（供 ``/api/v1/portal/status`` / 排障用）。"""
    out: dict[str, Any] = {
        "store_table": repo.TABLE,
        "store_ok": False,
        "file_count": 0,
        "image_count": 0,
        "document_count": 0,
        "parsed_count": 0,
        "failed_count": 0,
        "allowed_exts": sorted(str(x).lower() for x in limits().get("allowed_extensions") or []),
        "upload_root": str(UPLOAD_ROOT),
        "store_error": None,
    }
    try:
        counts = repo.counts()
        out.update(
            store_ok=True,
            file_count=counts["total"],
            image_count=counts["images"],
            document_count=counts["documents"],
            parsed_count=counts["ready"],
            failed_count=counts["failed"],
        )
    except Exception as exc:  # noqa: BLE001
        out["store_error"] = f"{type(exc).__name__}: {exc}"
    return out
