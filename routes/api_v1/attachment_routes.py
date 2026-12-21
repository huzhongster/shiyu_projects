# -*- coding: utf-8 -*-
"""routes.api_v1.attachment_routes —— 问答附件（上传 / 列表 / 详情 / 删除）。

## 为什么是「部分成功」语义

用户一次可能拖进 5 个文件，其中 1 个是 ``.exe``、1 个超过 20MB。整批 400 会让
用户重传一遍（前 3 个已经解析完也白费）。所以本端点永远返回 ``200 + 包络``：

    {"items":   [成功入库的 dto, ...],
     "rejected":[{"name": "setup.exe", "reason": "不支持的文件类型：.exe"}, ...],
     "accepted": 3, "failed": 2, "limits": {...}}

前端按 ``rejected`` 逐个弹提示即可。**只有**「一个参数都没传」这种结构性错误才 400。

## 上传流

``UploadFile`` → ``services.attachment.ingest()`` 边读边写（64KB 分片）→
校验大小/magic number → 解析（图片走视觉模型）→ 落 ``jac_attachment`` → 返回 dto。

解析失败的附件**照样入库**（``status="failed"``），这样前端能显示是哪张图没识别出来，
而不是"上传了但列表里没有"。
"""
from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse

from core import attachment_runtime as rt
from core.api_errors import bad_param, not_found, store_unavailable
from core.permissions import require_permission
from core.chat_runtime import resolve_thread_id
from routes.api_v1.envelope import Timer, new_trace_id, ok
from services import attachment as attachment_service

logger = logging.getLogger("jac_s800.routes.attachment")

router = APIRouter(prefix="/attachments", tags=["v1 · attachments"])


def _status_of(exc: rt.AttachmentError) -> int:
    """把运行时异常映射成 HTTP 状态（仅用于日志/调试，包络里用 code 表达）。"""
    return {
        "unsupported_type": 400,
        "empty_file": 400,
        "path_forbidden": 400,
        "file_too_large": 413,
        "store_unavailable": 503,
    }.get(getattr(exc, "code", ""), 400)


@router.post("", summary="上传附件（多文件，部分成功；图片走多模态，文档走解析器）")
async def upload_attachments(
    files: list[UploadFile] = File(..., description="一个或多个文件"),
    thread_id: str | None = Form(None, description="会话 ID；缺省由服务端生成"),
):
    if not files:
        raise bad_param("至少需要一个文件", hint="使用 multipart/form-data，字段名 files")

    cfg = attachment_service.limits()
    tid = str(thread_id or "").strip() or resolve_thread_id(None)
    items: list[dict] = []
    rejected: list[dict] = []

    max_files = int(cfg.get("max_files") or 3)
    with Timer() as t:
        for idx, upload in enumerate(files):
            name = rt.sanitize_filename(getattr(upload, "filename", "") or "")
            if not name:
                rejected.append({"name": getattr(upload, "filename", "") or "(未命名)",
                                 "reason": "文件名为空"})
                continue
            if idx >= max_files:
                rejected.append({"name": name,
                                 "reason": f"单次最多上传 {max_files} 个文件"})
                continue
            try:
                dto = await attachment_service.ingest(tid, name, upload)
                items.append(dto)
            except rt.AttachmentError as e:
                logger.info("[attachment.upload] 拒绝 | %s | %s", name, e.reason)
                rejected.append({"name": name, "reason": e.reason})
            except Exception as e:  # noqa: BLE001 - 单个文件失败不能拖垮整批
                logger.exception("[attachment.upload] 异常 | %s", name)
                rejected.append({"name": name, "reason": f"处理失败：{type(e).__name__}"})
            finally:
                try:
                    await upload.close()
                except Exception:  # noqa: BLE001  # pragma: no cover
                    pass

    if not items and rejected and len(rejected) == len(files):
        # 全部失败：仍然是 200 + 包络，前端据 rejected 提示即可
        return ok(
            {"items": [], "rejected": rejected, "threadId": tid,
             "accepted": 0, "failed": len(rejected), "limits": _public_limits(cfg)},
            query_ms=t.ms, trace_id=new_trace_id(),
            extra_meta={"persist": True, "accepted": 0},
        )

    return ok(
        {"items": items, "rejected": rejected, "threadId": tid,
         "accepted": len(items), "failed": len(rejected), "limits": _public_limits(cfg)},
        query_ms=t.ms, trace_id=new_trace_id(),
        extra_meta={"persist": True, "accepted": len(items)},
    )


def _public_limits(cfg: dict) -> dict:
    """暴露给前端的限额（用于上传前的本地校验提示，不暴露服务端路径等信息）。"""
    return {
        "maxFiles": int(cfg.get("max_files") or 3),
        "maxMb": float(cfg.get("max_mb") or 20),
        "maxImageMb": float(cfg.get("max_image_mb") or 5),
        "allowedExts": list((cfg.get("allowed_exts") or {}).keys()),
    }


@router.get("", summary="列出某会话的附件（按上传顺序）")
def list_attachments(
    thread_id: str = Query(..., description="会话 ID"),
    limit: int = Query(50, ge=1, le=200),
):
    tid = str(thread_id or "").strip()
    if not tid:
        raise bad_param("thread_id 不能为空")
    with Timer() as t:
        try:
            items = attachment_service.list_for_thread(tid, limit=limit)
        except Exception as e:  # noqa: BLE001
            raise store_unavailable(f"归档库不可用：{type(e).__name__}") from e
    return ok({"items": items, "total": len(items)}, query_ms=t.ms,
              trace_id=new_trace_id(), extra_meta={"persist": True})


@router.get("/{attachment_id}", summary="附件详情（含解析摘要）")
def get_attachment(attachment_id: str):
    with Timer() as t:
        try:
            dto = attachment_service.get_dto(attachment_id)
        except Exception as e:  # noqa: BLE001
            raise store_unavailable(f"归档库不可用：{type(e).__name__}") from e
    if not dto:
        raise not_found(f"附件不存在：{attachment_id}", hint="检查 GET /api/v1/attachments?thread_id=")
    return ok(dto, query_ms=t.ms, trace_id=new_trace_id())


@router.delete("/{attachment_id}", summary="删除附件（同时删文件）")
def delete_attachment(attachment_id: str):
    with Timer() as t:
        try:
            removed = attachment_service.remove(attachment_id)
        except Exception as e:  # noqa: BLE001
            raise store_unavailable(f"归档库不可用：{type(e).__name__}") from e
    if not removed:
        raise not_found(f"附件不存在：{attachment_id}")
    return ok({"attachmentId": attachment_id, "removed": True}, query_ms=t.ms,
              trace_id=new_trace_id(), extra_meta={"persist": True})


@router.get("/{attachment_id}/content", summary="附件原文件（图片预览 / 文档下载）")
def attachment_content(
    request: Request,
    attachment_id: str,
    download: int = Query(0, ge=0, le=1, description="1 = 以附件形式下载；0 = 内联预览"),
):
    require_permission(request, "data:export")
    """直接把落盘的文件吐回去。

    ``<img :src="previewUrl">`` 与 ``window.open(previewUrl)`` 都走这里，
    所以**不能**要求 JSON 包络；出错时前端拿到的是非 2xx，按状态码提示即可。
    只按 ``attachment_id`` 查数据库文件登记；内容来自 ``jac_file_chunk``，
    不接受任何客户端给的文件路径。
    """
    try:
        info = attachment_service.content_of(attachment_id)
    except rt.AttachmentError as e:
        if e.code == "not_found":
            raise not_found(e.reason, hint="确认附件是否已被删除或超过保留期") from e
        raise bad_param(e.reason) from e
    except Exception as e:  # noqa: BLE001
        raise store_unavailable(f"归档库不可用：{type(e).__name__}") from e

    # 只有通过完整解码校验的栅格图片可以内联；文档一律强制下载，避免浏览器执行
    inline_ok = str(info.get("kind") or "") == "image" and not int(download)
    disposition = "inline" if inline_ok else "attachment"
    headers = {
        "Content-Disposition": (
            f"{disposition}; filename=\"attachment-{attachment_id[:12]}\"; "
            f"filename*=UTF-8''{quote(info['name'])}"
        ),
        "Content-Length": str(int(info.get("bytes") or 0)),
        "Cache-Control": "private, max-age=600",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    return StreamingResponse(
        info["iter"], media_type=info["mime"], headers=headers,
    )
