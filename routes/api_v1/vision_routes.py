# -*- coding: utf-8 -*-
"""routes.api_v1.vision_routes —— 视觉检测（批量检测任务 + 训练样本维护）。

* 批量检测：multipart 上传多张图片 → 创建后台任务 → 轮询任务详情 → 下载导出文件；
* 样本维护：正常/异常样本批量上传（可选 VOC XML / JSON 标注）、筛选分页、
  编辑、软删、恢复、彻底删除（admin）。
* 写操作要求 ``X-Role`` ∈ ``services.fmea.WRITE_ROLES``；操作人取 ``X-Operator``。
"""
from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response

from core.api_errors import bad_param, not_found, role_denied
from core.permissions import require_permission
from core import paths
from routes.api_v1._leak_guard import actor_of, role_of
from routes.api_v1.envelope import Timer, new_trace_id, ok, ok_page
from services import fmea
from services import vision
from services import vision_storage as vs

router = APIRouter(prefix="/vision", tags=["v1 · vision"])


def _actor(request: Request) -> tuple[str, str]:
    return actor_of(request), role_of(request)


def _require_write(request: Request) -> tuple[str, str]:
    actor, role = _actor(request)
    require_permission(request, "vision:write")
    return actor, role


def _download_headers(filename: str, inline: bool) -> dict[str, str]:
    return {
        "Content-Disposition": (
            f"{'inline' if inline else 'attachment'}; "
            f"filename=\"{quote(filename)}\"; filename*=UTF-8''{quote(filename)}"
        ),
        "Cache-Control": "private, max-age=600",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }


def _file_response(path: Path, filename: str, *, inline: bool = False,
                   media_type: str | None = None) -> FileResponse:
    mt = media_type
    if not mt:
        suffix = Path(filename).suffix.lower()
        mt = (paths.DOWNLOAD_MIME_TYPES.get(suffix)
              or mimetypes.guess_type(filename)[0]
              or "application/octet-stream")
    return FileResponse(str(path), media_type=mt, filename=filename,
                        content_disposition_type="inline" if inline else "attachment",
                        headers=_download_headers(filename, inline))


def _bytes_response(data: bytes, filename: str, *, inline: bool = False,
                    media_type: str | None = None) -> Response:
    """直接返回数据库中的图片/标注字节（不依赖容器本地文件）。"""
    mt = media_type
    if not mt:
        suffix = Path(filename).suffix.lower()
        mt = (paths.DOWNLOAD_MIME_TYPES.get(suffix)
              or mimetypes.guess_type(filename)[0]
              or "application/octet-stream")
    return Response(content=data, media_type=mt,
                    headers=_download_headers(filename, inline))


# ============================================================
# 元数据
# ============================================================
@router.get("/meta", summary="视觉检测元数据（接口配置 / 上传限制 / 导出格式）")
def vision_meta():
    with Timer() as t:
        data = vision.meta()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ============================================================
# 批量检测任务
# ============================================================
@router.post("/tasks", summary="上传图片并创建批量检测任务（部分成功，后台执行）")
async def vision_task_create(
    request: Request,
    files: list[UploadFile] = File(..., description="一个或多个图片文件"),
    threshold: str | None = Form(None, description="置信度阈值 0~1；缺省用配置值"),
):
    actor, role = _require_write(request)
    if not files:
        raise bad_param("至少需要一张图片", hint="multipart/form-data 字段名 files")
    cfg = vision.config()
    try:
        th = float(threshold) if threshold is not None and str(threshold).strip() != "" else float(cfg.get("threshold", 0.5))
    except ValueError as exc:
        raise bad_param(f"threshold 非法：{threshold}") from exc
    if th < 0 or th > 1:
        raise bad_param("threshold 必须在 0~1 之间")
    lim = vs.limits(cfg)
    max_files = int(lim.get("max_detect_files") or 50)
    task_id = vision.alloc_task_id()
    metas: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seq = 0
    with Timer() as t:
        for upload in files:
            name = vs.safe_name(getattr(upload, "filename", "") or "")
            try:
                if not name:
                    rejected.append({"name": getattr(upload, "filename", "") or "(未命名)",
                                     "reason": "文件名为空"})
                    continue
                if len(metas) >= max_files:
                    rejected.append({"name": name, "reason": f"单次最多检测 {max_files} 张图片"})
                    continue
                seq += 1
                try:
                    if hasattr(upload, "file") and hasattr(upload.file, "seek"):
                        upload.file.seek(0)
                    meta = vision.save_task_image(task_id, upload.file, name, seq=seq, cfg=cfg)
                    metas.append(meta)
                except vs.VisionStorageError as exc:
                    rejected.append({"name": name, "reason": exc.reason})
                except Exception as exc:  # noqa: BLE001
                    rejected.append({"name": name, "reason": f"处理失败：{type(exc).__name__}"})
            finally:
                try:
                    await upload.close()
                except Exception:  # noqa: BLE001
                    pass
        if not metas:
            raise bad_param("没有有效的图片文件", detail={"rejected": rejected,
                                                          "limits": vs.public_limits(cfg)})
        dto = vision.create_task(
            task_id, metas, threshold=th, operator=actor, role=role,
            background=True, cfg=cfg,
        )
    dto["rejected"] = rejected
    dto["accepted"] = len(metas)
    dto["failed"] = len(rejected)
    dto["limits"] = vs.public_limits(cfg)
    return ok(dto, query_ms=t.ms, trace_id=new_trace_id(),
              extra_meta={"persist": True, "accepted": len(metas)})


@router.get("/tasks", summary="批量检测任务列表（分页 / 状态 / 关键字 / 时间筛选）")
def vision_task_list(
    status: str | None = Query(None, description="queued/running/completed/partial/failed/cancelled"),
    keyword: str | None = Query(None, description="任务编号或操作人"),
    start: str | None = Query(None, description="创建时间起 YYYY-MM-DD"),
    end: str | None = Query(None, description="创建时间止 YYYY-MM-DD"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    with Timer() as t:
        items, total = vision.list_tasks(
            status=status, keyword=keyword, start=start, end=end,
            page=page, page_size=page_size,
        )
    return ok_page(items, page=page, page_size=page_size, total=total,
                   query_ms=t.ms, trace_id=new_trace_id())


@router.get("/tasks/{task_id}", summary="检测任务详情（含逐图结果与标注图地址）")
def vision_task_detail(task_id: str):
    with Timer() as t:
        data = vision.get_task(task_id)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.delete("/tasks/{task_id}", summary="删除检测任务（同时清理数据库中的原图/标注图）")
def vision_task_delete(request: Request, task_id: str):
    actor, role = _require_write(request)
    with Timer() as t:
        data = vision.delete_task(task_id, actor=actor, role=role)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/tasks/{task_id}/cancel", summary="取消排队/运行中的检测任务")
def vision_task_cancel(request: Request, task_id: str):
    actor, role = _require_write(request)
    with Timer() as t:
        data = vision.cancel_task(task_id, actor=actor, role=role)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/tasks/{task_id}/images/{image_id}/original", summary="查看或下载检测原图")
def vision_task_image_original(
    task_id: str,
    image_id: str,
    download: int = Query(0, ge=0, le=1, description="1 = 作为附件下载"),
):
    data, name, mime = vision.get_task_image_bytes(task_id, image_id, "original")
    return _bytes_response(data, name, inline=not download, media_type=mime)


@router.get("/tasks/{task_id}/images/{image_id}/annotated", summary="查看或下载检测标注图")
def vision_task_image_annotated(
    task_id: str,
    image_id: str,
    download: int = Query(0, ge=0, le=1, description="1 = 作为附件下载"),
):
    data, name, _mime = vision.get_task_image_bytes(task_id, image_id, "annotated")
    return _bytes_response(data, f"{Path(name).stem}_annotated.png", inline=not download,
                           media_type="image/png")


@router.post("/tasks/{task_id}/images/{image_id}/annotated/rebuild",
             summary="重新生成单张检测标注图（使用已保存检测框，不调用视觉模型）")
def vision_task_image_annotated_rebuild(request: Request, task_id: str, image_id: str):
    actor, role = _require_write(request)
    with Timer() as t:
        data = vision.rebuild_annotated(task_id, image_id, actor=actor, role=role)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id(), extra_meta={"persist": True})


@router.get("/tasks/{task_id}/export", summary="导出检测结果（JSON/CSV/XML/标注图/原图/PDF/打包）")
def vision_task_export(
    request: Request,
    task_id: str,
    format: str = Query("json", description="json/csv/xml_zip/annotated_zip/originals_zip/report_pdf/bundle_zip"),
):
    require_permission(request, "data:export")
    try:
        path, name, media = vision.export_task(task_id, format)
    except Exception as exc:  # noqa: BLE001
        if exc.__class__.__name__ == "ApiError":
            raise
        raise
    return _file_response(path, name, inline=False, media_type=media)


# ============================================================
# 训练样本维护
# ============================================================
@router.post("/samples/upload", summary="批量上传训练样本（正常/异常 + 可选标注，按文件名配对）")
async def vision_sample_upload(
    request: Request,
    images: list[UploadFile] = File(..., description="一个或多个图片文件"),
    sample_type: str = Form(..., description="normal / abnormal"),
    annotations: list[UploadFile] | None = File(None, description="可选 VOC XML / JSON 标注"),
    label: str | None = Form(None, description="缺陷/类别标签"),
    remark: str | None = Form(None, description="备注"),
    batch_id: str | None = Form(None, description="批次号；缺省服务端生成"),
):
    actor, role = _require_write(request)
    if not images:
        raise bad_param("至少需要一张图片", hint="multipart/form-data 字段名 images")
    image_files: list[tuple[Any, str]] = []
    annotation_files: list[tuple[Any, str]] = []
    try:
        for upload in images:
            image_files.append((upload.file, getattr(upload, "filename", "") or ""))
        for upload in annotations or []:
            annotation_files.append((upload.file, getattr(upload, "filename", "") or ""))
        with Timer() as t:
            data = vision.upload_samples(
                sample_type, image_files, annotation_files,
                label=label, remark=remark, batch_id=batch_id,
                operator=actor, role=role,
            )
    finally:
        for upload in list(images) + list(annotations or []):
            try:
                await upload.close()
            except Exception:  # noqa: BLE001
                pass
    return ok(data, query_ms=t.ms, trace_id=new_trace_id(),
              extra_meta={"persist": True, "accepted": data.get("accepted", 0)})


@router.get("/samples/stats", summary="样本统计（正常/异常/已标注/已删除等 KPI）")
def vision_sample_stats():
    with Timer() as t:
        data = vision.sample_stats()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/samples/facets", summary="样本筛选选项（批次/标签）")
def vision_sample_facets():
    with Timer() as t:
        data = vision.sample_facets()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/samples", summary="样本列表（类型/标签/关键字/批次/时间筛选，分页）")
def vision_sample_list(
    sample_type: str | None = Query(None, description="normal / abnormal"),
    label: str | None = Query(None, description="标签模糊匹配"),
    keyword: str | None = Query(None, description="文件名/标签/编号/备注/框标签/批次"),
    batch_id: str | None = Query(None, description="批次号"),
    start: str | None = Query(None, description="创建时间起"),
    end: str | None = Query(None, description="创建时间止"),
    include_deleted: int = Query(0, ge=0, le=1, description="1 = 包含已软删样本"),
    deleted: str | None = Query(None, pattern="^(active|deleted|all)$",
                                description="active/deleted/all（优先于 include_deleted）"),
    sort: str | None = Query(None, description="created_at_desc/created_at_asc/updated_at_desc/filename_asc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    with Timer() as t:
        items, total = vision.list_samples(
            sample_type=sample_type, label=label, keyword=keyword, batch_id=batch_id,
            start=start, end=end, include_deleted=bool(include_deleted),
            deleted=deleted, sort=sort, page=page, page_size=page_size,
        )
    return ok_page(items, page=page, page_size=page_size, total=total,
                   query_ms=t.ms, trace_id=new_trace_id())


@router.post("/samples/batch", summary="批量维护样本（软删/恢复/改类型/改标签/改备注）")
def vision_sample_batch(request: Request, payload: dict = Body(...)):
    actor, role = _require_write(request)
    with Timer() as t:
        data = vision.batch_samples(payload, actor=actor, role=role)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/samples/{sample_id}", summary="样本详情（含标注框与图片/标注文件地址）")
def vision_sample_detail(sample_id: str):
    with Timer() as t:
        data = vision.get_sample(sample_id)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.patch("/samples/{sample_id}", summary="编辑样本（类型/标签/备注/标注 JSON，乐观锁）")
def vision_sample_update(request: Request, sample_id: str, payload: dict = Body(...)):
    actor, role = _require_write(request)
    with Timer() as t:
        data = vision.update_sample(sample_id, payload, actor=actor, role=role)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.delete("/samples/{sample_id}", summary="删除样本（默认软删；purge=1 仅 admin 彻底删除）")
def vision_sample_delete(
    request: Request,
    sample_id: str,
    purge: int = Query(0, ge=0, le=1, description="1 = 彻底删除（仅 admin）"),
):
    actor, role = _require_write(request)
    with Timer() as t:
        data = vision.delete_sample(sample_id, actor=actor, role=role, purge=bool(purge))
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/samples/{sample_id}/restore", summary="恢复已软删样本")
def vision_sample_restore(request: Request, sample_id: str):
    actor, role = _require_write(request)
    with Timer() as t:
        data = vision.restore_sample(sample_id, actor=actor, role=role)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/samples/{sample_id}/image", summary="查看样本图片")
def vision_sample_image(sample_id: str):
    data, name, mime = vision.get_sample_file_bytes(sample_id, "image")
    return _bytes_response(data, name, inline=True, media_type=mime)


@router.get("/samples/{sample_id}/annotation", summary="下载样本标注文件")
def vision_sample_annotation(sample_id: str):
    data, name, mime = vision.get_sample_file_bytes(sample_id, "annotation")
    return _bytes_response(data, name, inline=False, media_type=mime)
