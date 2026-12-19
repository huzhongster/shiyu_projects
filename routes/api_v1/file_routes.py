# -*- coding: utf-8 -*-
"""routes.api_v1.file_routes —— 服务端登记文件的 ID 下载入口。

只接受服务端生成的 file_id，不接受路径、文件名或 MIME 参数。
当前只开放 purpose=report 的生成文件；上传附件/知识库/CVS 各有业务路由和权限检查。
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from core.api_errors import bad_param, not_found
from core.permissions import require_permission
from routes.api_v1.envelope import Timer, new_trace_id
from services import file_store

router = APIRouter(prefix="/files", tags=["v1 · files"])


@router.get("/{file_id}", summary="下载服务端登记的报告文件（只接受 file_id）")
def download_registered_file(request: Request, file_id: str):
    require_permission(request, "data:export")
    fid = str(file_id or "").strip()
    if not fid or len(fid) > 48:
        raise bad_param("文件 ID 格式不正确")
    with Timer() as t:
        meta = file_store.get_file(fid, purpose="report")
        if not meta:
            raise not_found(f"文件不存在：{fid}")
        headers = {
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(str(meta.get('filename') or 'report.md'))}",
            "Content-Length": str(int(meta.get("bytes") or 0)),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "no-store",
            "X-Query-Ms": f"{t.ms:.2f}",
            "X-Trace-Id": new_trace_id(),
        }
        return StreamingResponse(
            file_store.iter_bytes(fid, purpose="report"),
            media_type=str(meta.get("mime") or "application/octet-stream"),
            headers=headers,
        )
