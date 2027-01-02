# -*- coding: utf-8 -*-
"""core.attachment_runtime —— 附件限额、类型白名单与文件名清洗。

上传内容不再写入磁盘：``services.file_store`` 使用本模块的配置与清洗规则，
校验后写入数据库 BLOB。本模块不再提供文件系统落盘/路径解析能力。
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from core.cache import ttl_cache
from core.paths import PROJECT_ROOT

logger = logging.getLogger("jac_s800.attachment")

__all__ = [
    "ATTACH_PREFIX", "AttachmentError", "UnsupportedType", "FileTooLarge",
    "EmptyFile", "limits", "max_bytes", "new_attachment_id", "sanitize_filename",
    "classify", "mime_of", "sniff_ok",
]

ATTACH_PREFIX = "att-"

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

_MAGIC = {
    ".pdf": (b"%PDF-",), ".docx": (b"PK\x03\x04",), ".xlsx": (b"PK\x03\x04",),
    ".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",), ".webp": (b"RIFF",), ".bmp": (b"BM",),
}
_TEXT_LIKE = {".txt", ".md", ".csv", ".json", ".log"}


class AttachmentError(Exception):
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


_CONF_PATH = PROJECT_ROOT / "conf" / "attachment_limits.json"
_DEFAULTS: dict[str, Any] = {
    "max_files": 3, "max_mb": 20, "max_image_mb": 5,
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
    cfg = dict(_DEFAULTS)
    try:
        raw = json.loads(_CONF_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key, value in raw.items():
                if not key.startswith("_"):
                    cfg[key] = value
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        logger.warning("附件限额配置解析失败：%s", exc)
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


def new_attachment_id() -> str:
    import uuid

    return ATTACH_PREFIX + uuid.uuid4().hex[:16]


def sanitize_filename(name: Any, *, limit: int = 120) -> str:
    """仅用于展示名清洗；绝不参与数据库寻址。"""
    raw = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", raw).strip("._ ")
    if not cleaned:
        cleaned = "file"
    if len(cleaned) > limit:
        stem = Path(cleaned).stem[: max(0, limit - 8)]
        cleaned = stem + Path(cleaned).suffix
    return cleaned


def classify(filename: Any) -> tuple[str, str]:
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
    ext = str(ext or "").lower()
    if ext in _TEXT_LIKE:
        return b"\x00" not in head
    wanted = _MAGIC.get(ext)
    return True if not wanted else any(head.startswith(sig) for sig in wanted)
