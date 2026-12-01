# -*- coding: utf-8 -*-
"""core.attachment_runtime —— 问答附件的落盘、校验、寻址与清理。

## 为什么单独一层

``services.attachment`` 要同时操心「数据库记录」和「文件字节」，混在一起后
单测就得同时准备 MySQL 与磁盘。本模块**只碰文件系统**（严格讲只碰
``data/uploads/``），可以在没有归档库的环境里独立测试：

    sink = UploadSink(thread_id="t1", filename="参数表.xlsx")
    sink.write(b"...")
    meta = sink.close()        # {attachment_id, ext, kind, bytes, sha256, ...}

## 安全边界

1. **后缀白名单**来自 ``conf/attachment_limits.json``（``allowed_exts``），
   不在表里的直接拒，不做"猜类型"。
2. **magic bytes 二次校验**：``.exe`` 改名成 ``.pdf`` 会被 ``%PDF`` 检查拦下。
   纯文本类（txt/csv/...）不查 magic，改为拒绝含 NUL 的二进制内容。
3. **文件名清洗**：只留字母数字/中文/``._-``，长度截断；落盘名再加
   ``{attachment_id}__`` 前缀，因此磁盘上永远不会有用户可控的完整路径。
4. **读取必须回落到 ``UPLOAD_DIR`` 内**（``resolve_stored_path``），
   工具层拿到的 ``stored_path`` 即使被篡改也无法越权读 ``/etc/passwd``。

## 限额

``max_mb`` 按 kind 区分（图片另有更小的 ``max_image_mb``）。边写边记字节数，
超限立刻删半成品 —— 不等到全部收完才发现（50MB 打满磁盘时才报错的体验很差）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, BinaryIO, Iterator

from core.cache import ttl_cache
from core.paths import PROJECT_ROOT, UPLOAD_DIR

logger = logging.getLogger("jac_s800.attachment")

__all__ = [
    "ATTACH_PREFIX",
    "AttachmentError",
    "UnsupportedType",
    "FileTooLarge",
    "EmptyFile",
    "limits",
    "new_attachment_id",
    "sanitize_filename",
    "classify",
    "sniff_ok",
    "UploadSink",
    "resolve_stored_path",
    "rel_to_root",
    "purge_files",
    "mime_of",
]

ATTACH_PREFIX = "att-"

#: 后缀 → magic 前缀。只列"必须对得上"的（纯文本类不查）。
_MAGIC: dict[str, tuple[bytes, ...]] = {
    ".pdf": (b"%PDF",),
    ".docx": (b"PK\x03\x04",),
    ".xlsx": (b"PK\x03\x04",),
    ".png": (b"\x89PNG\r\n\x1a\n", b"\x89PNG"),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".webp": (b"RIFF",),
    ".bmp": (b"BM",),
}

_TEXT_LIKE = {".txt", ".md", ".csv", ".json", ".log"}

_MIME = {
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}

_CHUNK = 64 * 1024


class AttachmentError(Exception):
    """附件处理失败（``reason`` 是给前端看的短句）。"""

    def __init__(self, reason: str, *, code: str = "attachment_error"):
        super().__init__(reason)
        self.reason = reason
        self.code = code


class UnsupportedType(AttachmentError):
    def __init__(self, reason: str = "不支持的文件类型"):
        super().__init__(reason, code="unsupported_type")


class FileTooLarge(AttachmentError):
    def __init__(self, reason: str = "文件超过大小限制"):
        super().__init__(reason, code="file_too_large")


class EmptyFile(AttachmentError):
    def __init__(self, reason: str = "文件为空"):
        super().__init__(reason, code="empty_file")


# ============================================================
# 配置
# ============================================================
_CONF_PATH = PROJECT_ROOT / "conf" / "attachment_limits.json"

_DEFAULTS: dict[str, Any] = {
    "max_files": 3,
    "max_mb": 20,
    "max_image_mb": 5,
    "inline_chars": 6000,
    "inline_total_chars": 12000,
    "inline_table_rows": 20,
    "inline_sheets": 3,
    "parse_timeout_s": 30,
    "mm_timeout_s": 60,
    "ttl_days": 7,
    "allowed_exts": {
        ".txt": "document", ".md": "document", ".csv": "document",
        ".json": "document", ".log": "document", ".docx": "document",
        ".xlsx": "document", ".pdf": "document", ".png": "image",
        ".jpg": "image", ".jpeg": "image", ".webp": "image", ".bmp": "image",
    },
}


@ttl_cache(300, name="attachment.limits")
def limits() -> dict[str, Any]:
    """读取限额配置（300s TTL；``core.cache.clear_all()`` 可热刷）。"""
    cfg = dict(_DEFAULTS)
    try:
        raw = json.loads(_CONF_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key, value in raw.items():
                if key.startswith("_"):
                    continue
                cfg[key] = value
    except FileNotFoundError:
        logger.warning("附件限额配置不存在：%s（使用内置默认值）", _CONF_PATH)
    except (OSError, ValueError) as e:  # noqa: BLE001
        logger.warning("附件限额配置解析失败：%s | %s（使用内置默认值）", _CONF_PATH, e)
    exts = cfg.get("allowed_exts")
    if not isinstance(exts, dict) or not exts:
        exts = _DEFAULTS["allowed_exts"]
    cfg["allowed_exts"] = {str(k).lower(): str(v) for k, v in exts.items()}
    return cfg


def max_bytes(kind: str = "document") -> int:
    cfg = limits()
    mb = cfg.get("max_image_mb") if kind == "image" else cfg.get("max_mb")
    try:
        return int(float(mb) * 1024 * 1024)
    except (TypeError, ValueError):
        return 20 * 1024 * 1024


# ============================================================
# 命名与类型
# ============================================================
def new_attachment_id() -> str:
    return ATTACH_PREFIX + uuid.uuid4().hex[:16]


def sanitize_filename(name: Any, *, limit: int = 120) -> str:
    """保留字母/数字/中文/``._-``，其余压成 ``_``；去掉前导点防止隐藏文件。"""
    raw = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", raw).strip("._ ")
    if not cleaned:
        cleaned = "file"
    if len(cleaned) > limit:
        stem = Path(cleaned).stem[: max(0, limit - 8)]
        cleaned = stem + Path(cleaned).suffix
    return cleaned


def classify(filename: Any) -> tuple[str, str]:
    """按后缀判定 ``(kind, ext)``；不在白名单抛 ``UnsupportedType``。"""
    ext = Path(str(filename or "")).suffix.lower()
    exts = limits()["allowed_exts"]
    kind = exts.get(ext)
    if not kind:
        raise UnsupportedType(
            f"不支持的文件类型 {ext or '(无后缀)'}，可上传：" + "、".join(sorted(exts))
        )
    return kind, ext


def mime_of(ext: str) -> str:
    return _MIME.get(str(ext or "").lower(), "application/octet-stream")


def sniff_ok(head: bytes, ext: str) -> bool:
    """magic bytes 校验。纯文本类改为「不得含 NUL」。"""
    ext = str(ext or "").lower()
    if ext in _TEXT_LIKE:
        return b"\x00" not in head
    wanted = _MAGIC.get(ext)
    if not wanted:
        return True
    return any(head.startswith(sig) for sig in wanted)


# ============================================================
# 落盘
# ============================================================
class UploadSink:
    """边收边写、边算 SHA-256 的上传接收器。

    用法::

        sink = UploadSink(thread_id, filename)
        sink.write(chunk)          # 可重复；超限抛 FileTooLarge（半成品已被删除）
        meta = sink.close()        # 完整落盘，返回元信息

    出错务必调 ``abort()``（``close`` 的 except 分支也会自动调）。
    """

    def __init__(self, thread_id: str, filename: Any):
        self.filename = sanitize_filename(filename)
        self.kind, self.ext = classify(self.filename)
        self.thread_id = str(thread_id or "").strip() or "misc"
        self.attachment_id = new_attachment_id()
        self.limit = max_bytes(self.kind)

        folder = UPLOAD_DIR / sanitize_filename(self.thread_id, limit=64)
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / f"{self.attachment_id}__{self.filename}"
        self.part_path = self.path.with_name(self.path.name + ".part")

        self.bytes = 0
        self._sha = hashlib.sha256()
        self._head = b""
        self._fh: BinaryIO | None = open(self.part_path, "wb")
        self._done = False

    # ── 写入 ──
    def write(self, chunk: bytes) -> None:
        if not chunk or self._done or self._fh is None:
            return
        self.bytes += len(chunk)
        if self.bytes > self.limit:
            self.abort()
            raise FileTooLarge(
                f"{self.filename} 超过 {round(self.limit / 1024 / 1024)}MB 上限"
            )
        if len(self._head) < 32:
            self._head += chunk[: 32 - len(self._head)]
        self._sha.update(chunk)
        self._fh.write(chunk)

    # ── 收尾 ──
    def close(self) -> dict[str, Any]:
        if self._done:
            return self.meta()
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        if self.bytes <= 0:
            self.abort()
            raise EmptyFile("文件为空")
        if not sniff_ok(self._head, self.ext):
            self.abort()
            raise UnsupportedType(f"{self.filename} 的内容与后缀 {self.ext} 不符，已拒绝")
        os.replace(self.part_path, self.path)
        self._done = True
        return self.meta()

    def abort(self) -> None:
        try:
            if self._fh is not None:
                self._fh.close()
                self._fh = None
        finally:
            for p in (self.part_path, self.path):
                try:
                    p.unlink(missing_ok=True)
                except OSError:  # pragma: no cover - 磁盘异常
                    pass
            self._done = True

    def meta(self) -> dict[str, Any]:
        return {
            "attachment_id": self.attachment_id,
            "thread_id": self.thread_id,
            "kind": self.kind,
            "filename": self.filename,
            "ext": self.ext,
            "mime": mime_of(self.ext),
            "bytes": self.bytes,
            "sha256": self._sha.hexdigest(),
            "stored_path": rel_to_root(self.path),
        }


def rel_to_root(path: Path) -> str:
    """绝对路径 → 相对项目根的 POSIX 路径（``data/uploads/...``）。"""
    try:
        return Path(path).resolve().relative_to(PROJECT_ROOT).as_posix()
    except (ValueError, OSError):  # pragma: no cover - 项目外的路径
        return Path(path).as_posix()


def resolve_stored_path(stored_path: Any) -> Path:
    """把库里存的相对路径还原成**白名单内**的绝对路径。

    Raises:
        AttachmentError: 路径越界（``../../etc/passwd``）或文件不存在。
    """
    raw = str(stored_path or "").strip()
    if not raw:
        raise AttachmentError("附件路径为空", code="bad_path")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as e:
        raise AttachmentError(f"附件文件不存在或不可读：{e}", code="not_found") from e
    if not resolved.is_relative_to(UPLOAD_DIR.resolve()):
        raise AttachmentError("附件路径越界（不在 data/uploads 内）", code="path_forbidden")
    if not resolved.is_file():
        raise AttachmentError("附件不是普通文件", code="bad_path")
    return resolved


# ============================================================
# 清理
# ============================================================
def purge_files(ttl_days: float | None = None) -> int:
    """删除 ``UPLOAD_DIR`` 下超过 TTL 的附件文件（只删文件，不动数据库）。"""
    days = float(ttl_days if ttl_days is not None else limits().get("ttl_days") or 7)
    cutoff = time.time() - days * 86400
    removed = 0
    try:
        for folder in UPLOAD_DIR.iterdir():
            if not folder.is_dir():
                continue
            for item in folder.iterdir():
                try:
                    if item.is_file() and item.stat().st_mtime < cutoff:
                        item.unlink()
                        removed += 1
                except OSError:  # pragma: no cover
                    continue
            try:
                if not any(folder.iterdir()):
                    folder.rmdir()
            except OSError:  # pragma: no cover
                pass
    except OSError as e:  # pragma: no cover
        logger.warning("[attachment.purge] 清理失败 | %s: %s", type(e).__name__, e)
    return removed
