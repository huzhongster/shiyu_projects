"""文件接口：附件上传、下载与删除。

本地磁盘存储（``var/uploads/<tenant>/``），生产环境可替换为对象存储；
文件名使用随机串，避免路径穿越与重名覆盖。
"""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse

from app.api.deps import current_ctx
from app.api.envelope import EnvelopeRoute
from app.core.context import RequestContext
from app.core.errors import AppError, ErrorCode

router = APIRouter(prefix="/files", tags=["文件"], route_class=EnvelopeRoute)

_UPLOAD_ROOT = Path(os.environ.get("UPLOAD_DIR", "var/uploads"))
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
_MAX_BYTES = 20 * 1024 * 1024


def _tenant_dir(ctx: RequestContext) -> Path:
    path = _UPLOAD_ROOT / f"t{ctx.tenant_id or 0}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_path(name: str, ctx: RequestContext) -> Path:
    if not _SAFE_NAME.match(name):
        raise AppError(ErrorCode.VALIDATION, "文件名非法", detail={"name": name})
    path = (_tenant_dir(ctx) / name).resolve()
    root = _tenant_dir(ctx).resolve()
    if root not in path.parents:
        raise AppError(ErrorCode.VALIDATION, "文件名非法", detail={"name": name})
    if not path.is_file():
        raise AppError(ErrorCode.NOT_FOUND, "文件不存在", detail={"name": name})
    return path


@router.post("/upload", summary="上传附件")
async def upload(file: UploadFile = File(...), ctx: RequestContext = Depends(current_ctx)):
    suffix = Path(file.filename or "").suffix.lower()
    name = f"{uuid.uuid4().hex}{suffix}"
    path = _tenant_dir(ctx) / name
    size = 0
    with path.open("wb") as fp:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > _MAX_BYTES:
                fp.close()
                path.unlink(missing_ok=True)
                raise AppError(ErrorCode.FILE_INVALID, "文件超出 20MB 限制",
                               detail={"maxBytes": _MAX_BYTES})
            fp.write(chunk)
    return {
        "name": name,
        "originName": file.filename,
        "size": size,
        "contentType": file.content_type,
        "url": f"/files/{name}",
    }


@router.get("/{name}", summary="下载附件", response_class=FileResponse)
async def download(name: str, ctx: RequestContext = Depends(current_ctx)):
    path = _safe_path(name, ctx)
    return FileResponse(path, filename=name)


@router.delete("/{name}", summary="删除附件")
async def delete(name: str, ctx: RequestContext = Depends(current_ctx)):
    path = _safe_path(name, ctx)
    path.unlink(missing_ok=True)
    return {"deleted": name}
