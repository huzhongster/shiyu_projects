"""图纸文件存储（RD-001~009）。

与普通附件（``/files/upload``，20MB）分两个通道：图纸单文件可达 100MB，
白名单限制在工程图格式内，落盘后计算 sha256 供"同一文件重复上传"判别。

预览策略（不引入 Pillow/PDF 渲染依赖）：

* ``.pdf`` → ``PDF``，浏览器原生查看；
* ``.png/.jpg/.jpeg/.webp`` → ``IMAGE``，浏览器原生查看；
* ``.dwg/.dxf/.step/.stp/.igs/.iges`` → ``CAD``，只允许下载后用专业软件打开。
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode

settings = get_settings()

_UPLOAD_ROOT = Path(os.environ.get("UPLOAD_DIR", "var/uploads"))
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")

#: 允许的扩展名 → 预览类型
EXTENSIONS: dict[str, str] = {
    ".pdf": "PDF",
    ".png": "IMAGE",
    ".jpg": "IMAGE",
    ".jpeg": "IMAGE",
    ".webp": "IMAGE",
    ".bmp": "IMAGE",
    ".dwg": "CAD",
    ".dxf": "CAD",
    ".step": "CAD",
    ".stp": "CAD",
    ".igs": "CAD",
    ".iges": "CAD",
}

_PREVIEW_LABELS = {"PDF": "PDF 文档", "IMAGE": "图片", "CAD": "CAD 图纸（需下载查看）"}


def allowed_extensions() -> list[str]:
    return sorted(EXTENSIONS)


def preview_kind_of(name: str | None) -> str:
    suffix = Path(name or "").suffix.lower()
    kind = EXTENSIONS.get(suffix)
    if not kind:
        raise AppError(
            ErrorCode.FILE_INVALID,
            f"不支持的图纸格式：{suffix or '未知'}",
            detail={"extensions": allowed_extensions()},
        )
    return kind


def max_bytes() -> int:
    return int(settings.drawing_max_mb) * 1024 * 1024


def tenant_dir(tenant_id: int) -> Path:
    path = _UPLOAD_ROOT / "drawings" / f"t{tenant_id}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_path(tenant_id: int, file_key: str) -> Path:
    if not _SAFE_NAME.match(file_key or ""):
        raise AppError(ErrorCode.VALIDATION, "图纸文件名非法", detail={"fileKey": file_key})
    root = tenant_dir(tenant_id).resolve()
    path = (root / file_key).resolve()
    if root not in path.parents:
        raise AppError(ErrorCode.VALIDATION, "图纸文件名非法", detail={"fileKey": file_key})
    if not path.is_file():
        raise AppError(ErrorCode.NOT_FOUND, "图纸文件不存在", detail={"fileKey": file_key})
    return path


async def save(tenant_id: int, upload: UploadFile) -> dict[str, Any]:
    """落盘并返回 ``fileKey/originName/size/contentType/checksum/previewKind``。"""
    origin = upload.filename or ""
    suffix = Path(origin).suffix.lower()
    preview_kind = preview_kind_of(origin)
    file_key = f"{uuid.uuid4().hex}{suffix}"
    path = tenant_dir(tenant_id) / file_key
    digest = hashlib.sha256()
    size = 0
    limit = max_bytes()
    with path.open("wb") as fp:
        while chunk := await upload.read(1 << 20):
            size += len(chunk)
            if size > limit:
                fp.close()
                path.unlink(missing_ok=True)
                raise AppError(
                    ErrorCode.FILE_INVALID,
                    f"图纸超出 {settings.drawing_max_mb}MB 限制",
                    detail={"maxBytes": limit},
                )
            digest.update(chunk)
            fp.write(chunk)
    if size == 0:
        path.unlink(missing_ok=True)
        raise AppError(ErrorCode.FILE_INVALID, "上传的图纸文件为空")
    return {
        "fileKey": file_key,
        "originName": origin,
        "size": size,
        "contentType": upload.content_type,
        "checksum": digest.hexdigest(),
        "previewKind": preview_kind,
    }


def remove(tenant_id: int, file_key: str | None) -> None:
    """删除磁盘文件（尽力而为，不因缺失报错）。"""
    if not file_key or not _SAFE_NAME.match(file_key):
        return
    try:
        (tenant_dir(tenant_id) / file_key).unlink(missing_ok=True)
    except OSError:  # pragma: no cover - 磁盘异常不应阻断业务
        pass


def preview_label(kind: str | None) -> str:
    return _PREVIEW_LABELS.get(str(kind or ""), str(kind or ""))


__all__ = [
    "EXTENSIONS",
    "allowed_extensions",
    "preview_kind_of",
    "preview_label",
    "max_bytes",
    "tenant_dir",
    "safe_path",
    "save",
    "remove",
]
