# -*- coding: utf-8 -*-
"""services.vision_blob —— 视觉检测图片/附件的数据库二进制存取。

视觉检测的原图、标注图、样本图片和样本标注文件统一存入归档库
``jac_vision_blob``，图片内容统一以 Base64 字符串保存（MySQL / GaussDB 一致），
不再依赖容器本地 ``data/uploads/vision`` 路径。

表按 ``(owner_type, owner_id, kind)`` 唯一：
    owner_type = task_image / sample
    owner_id   = jac_vision_image.image_id / jac_vision_sample.sample_id
    kind       = original / annotated / image / annotation
"""
from __future__ import annotations

import base64
import hashlib
import mimetypes
from typing import Any

from core import db_driver
from core.api_errors import store_unavailable
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now

__all__ = [
    "OWNER_TASK_IMAGE",
    "OWNER_SAMPLE",
    "KIND_ORIGINAL",
    "KIND_ANNOTATED",
    "KIND_IMAGE",
    "KIND_ANNOTATION",
    "to_bytes",
    "guess_mime",
    "put_blob",
    "get_blob",
    "has_blob",
    "delete_blob",
    "delete_blobs",
]

OWNER_TASK_IMAGE = "task_image"
OWNER_SAMPLE = "sample"
KIND_ORIGINAL = "original"
KIND_ANNOTATED = "annotated"
KIND_IMAGE = "image"
KIND_ANNOTATION = "annotation"

_MAGIC_MIME: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
)

_EXT_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "bmp": "image/bmp",
    "webp": "image/webp",
    "gif": "image/gif",
    "xml": "application/xml",
    "json": "application/json",
    "txt": "text/plain; charset=utf-8",
}


def to_bytes(value: Any) -> bytes | None:
    """把驱动返回的 bytes / memoryview / bytearray 统一成 bytes。"""
    if value is None:
        return None
    if isinstance(value, bytes):
        return value
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8")
    try:
        return bytes(value)
    except Exception:  # noqa: BLE001
        return None


def guess_mime(filename: str = "", data: bytes | None = None) -> str:
    """优先按内容 magic 判断图片 MIME，其次按扩展名，最后返回 octet-stream。"""
    raw = to_bytes(data) or b""
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    for magic, mime in _MAGIC_MIME:
        if raw.startswith(magic):
            return mime
    name = str(filename or "").strip()
    ext = ""
    if "." in name:
        ext = name.rsplit(".", 1)[-1].lower()
    if ext in _EXT_MIME:
        return _EXT_MIME[ext]
    guessed = mimetypes.guess_type(name)[0]
    return guessed or "application/octet-stream"


def _now_s() -> str:
    return fmt_time(now()) or ""


def _decode_blob_text(value: Any) -> bytes | None:
    """把数据库中保存的 Base64 字符串还原成 bytes；兼容历史原始二进制。"""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return base64.b64decode(value)
        except Exception:  # noqa: BLE001
            return value.encode("utf-8")
    raw = to_bytes(value)
    if raw is None:
        return None
    try:
        return base64.b64decode(raw, validate=True)
    except Exception:  # noqa: BLE001 - 兼容历史 BYTEA/LONGBLOB 原始字节
        return raw


def put_blob(owner_type: str, owner_id: str, kind: str, data: Any, *,
             mime: str | None = None, filename: str = "",
             sha256: str | None = None) -> dict[str, Any]:
    """写入/覆盖一条二进制记录，返回元信息。"""
    raw = to_bytes(data)
    if raw is None:
        raise ValueError("图片内容为空")
    mt = mime or guess_mime(filename, raw)
    digest = sha256 or hashlib.sha256(raw).hexdigest()
    size = len(raw)
    ts = _now_s()
    encoded = base64.b64encode(raw).decode("ascii")
    params = (mt, size, digest, encoded, ts, owner_type, owner_id, kind)
    try:
        exists = dao_base.query_one(
            "SELECT id FROM jac_vision_blob "
            "WHERE owner_type = %s AND owner_id = %s AND kind = %s",
            (owner_type, owner_id, kind),
        )
        if exists:
            dao_base.execute(
                "UPDATE jac_vision_blob SET mime = %s, bytes = %s, sha256 = %s, "
                " data = %s, updated_at = %s "
                "WHERE owner_type = %s AND owner_id = %s AND kind = %s",
                params,
            )
        else:
            try:
                dao_base.execute(
                    "INSERT INTO jac_vision_blob "
                    "(owner_type, owner_id, kind, mime, bytes, sha256, data, "
                    " created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (owner_type, owner_id, kind, mt, size, digest, encoded, ts, ts),
                )
            except Exception as exc:  # noqa: BLE001 - 并发插入撞唯一键时转 UPDATE
                if not db_driver.is_duplicate_key(exc):
                    raise
                dao_base.execute(
                    "UPDATE jac_vision_blob SET mime = %s, bytes = %s, sha256 = %s, "
                    " data = %s, updated_at = %s "
                    "WHERE owner_type = %s AND owner_id = %s AND kind = %s",
                    params,
                )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法保存视觉图片", detail=str(exc)) from exc
    return {"mime": mt, "bytes": size, "sha256": digest}


def get_blob(owner_type: str, owner_id: str, kind: str) -> dict[str, Any] | None:
    """读取一条二进制记录；不存在返回 None。"""
    try:
        row = dao_base.query_one(
            "SELECT mime, bytes, sha256, data FROM jac_vision_blob "
            "WHERE owner_type = %s AND owner_id = %s AND kind = %s",
            (owner_type, owner_id, kind),
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取视觉图片", detail=str(exc)) from exc
    if not row:
        return None
    raw = _decode_blob_text(row.get("data"))
    if raw is None:
        return None
    return {
        "data": raw,
        "mime": str(row.get("mime") or "application/octet-stream"),
        "bytes": int(row.get("bytes") or len(raw)),
        "sha256": str(row.get("sha256") or ""),
    }


def has_blob(owner_type: str, owner_id: str, kind: str) -> bool:
    row = dao_base.query_one(
        "SELECT id FROM jac_vision_blob "
        "WHERE owner_type = %s AND owner_id = %s AND kind = %s",
        (owner_type, owner_id, kind),
    )
    return bool(row)


def delete_blob(owner_type: str, owner_id: str, kind: str) -> None:
    dao_base.execute(
        "DELETE FROM jac_vision_blob "
        "WHERE owner_type = %s AND owner_id = %s AND kind = %s",
        (owner_type, owner_id, kind),
    )


def delete_blobs(owner_type: str, owner_id: str) -> None:
    dao_base.execute(
        "DELETE FROM jac_vision_blob WHERE owner_type = %s AND owner_id = %s",
        (owner_type, owner_id),
    )
