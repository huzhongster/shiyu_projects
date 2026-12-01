"""图纸管理接口（RD-001~009）：图纸台账、版本受控审批、查看水印、派工快照。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.core.errors import AppError, ErrorCode
from app.services import drawing_store
from app.services.drawing_service import DrawingService

router = APIRouter(prefix="/drawings", tags=["图纸管理"], route_class=EnvelopeRoute)

view = require_any("drawing:view")
create = require_all("drawing:create")
edit = require_all("drawing:update")
upload = require_all("drawing:upload")
approve = require_all("drawing:approve")
download = require_any("drawing:download")
print_perm = require_any("drawing:print")
link = require_all("drawing:link")
obsolete = require_all("drawing:obsolete")
delete = require_all("drawing:delete")


def _svc(session: AsyncSession) -> DrawingService:
    return DrawingService(session)


async def _keep_denied(session: AsyncSession, exc: AppError) -> None:
    """被拒访问也要留痕：先提交 DENIED 日志，再把错误抛给全局处理器。"""
    if exc.code == ErrorCode.FORBIDDEN_PERMISSION:
        await session.commit()


# ------------------------------------------------------------------ 元数据
@router.get("/meta", summary="图纸字典")
async def drawing_meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).meta()


@router.get("/stats", summary="图纸统计")
async def drawing_stats(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).stats(dict(request.query_params))


@router.get("/search", summary="图纸检索（含 OCR 全文）")
async def drawing_search(request: Request, session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await _svc(session).search(dict(request.query_params))


@router.get("/access-logs", summary="图纸访问日志")
async def drawing_access_logs(request: Request, session: AsyncSession = Depends(get_db),
                              ctx=Depends(view)):
    return await _svc(session).access_page(dict(request.query_params))


# ------------------------------------------------------------------ 上传（大文件独立通道）
@router.post("/upload", summary="上传图纸文件（最大 100MB）")
async def drawing_upload(file: UploadFile = File(...), session: AsyncSession = Depends(get_db),
                         ctx=Depends(upload)):
    # 直接落盘，不入库；返回 fileKey 由前端在「新增版本」时提交
    return await drawing_store.save(int(ctx.tenant_id or 1), file)


# ------------------------------------------------------------------ 工单图纸（BR-47）
@router.get("/work-orders/{wo_id}", summary="工单可用图纸")
async def drawing_of_wo(wo_id: int, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).drawings_of_wo(wo_id)


@router.get("/work-orders/{wo_id}/snapshots", summary="工单图纸快照")
async def drawing_wo_snapshots(wo_id: int, session: AsyncSession = Depends(get_db),
                               ctx=Depends(view)):
    return await _svc(session).snapshots_of_wo(wo_id)


@router.post("/work-orders/{wo_id}/snapshot", summary="固化派工图纸快照")
async def drawing_wo_snapshot(wo_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(link)):
    result = await _svc(session).capture_snapshots(wo_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 列表 / 详情
@router.get("", summary="图纸台账")
async def drawing_list(request: Request, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await _svc(session).page(dict(request.query_params))


@router.post("", summary="新建图纸")
async def drawing_create(payload: dict, session: AsyncSession = Depends(get_db),
                         ctx=Depends(create)):
    result = await _svc(session).create(payload)
    await session.commit()
    return result


@router.get("/{drawing_id}", summary="图纸详情")
async def drawing_detail(drawing_id: int, session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await _svc(session).detail(drawing_id)


@router.put("/{drawing_id}", summary="修改图纸")
async def drawing_update(drawing_id: int, payload: dict, session: AsyncSession = Depends(get_db),
                         ctx=Depends(edit)):
    result = await _svc(session).update(drawing_id, payload)
    await session.commit()
    return result


@router.delete("/{drawing_id}", summary="删除图纸")
async def drawing_delete(drawing_id: int, session: AsyncSession = Depends(get_db),
                         ctx=Depends(delete)):
    result = await _svc(session).delete(drawing_id)
    await session.commit()
    return result


# ------------------------------------------------------------------ 版本
@router.get("/{drawing_id}/versions", summary="图纸版本列表")
async def drawing_versions(drawing_id: int, session: AsyncSession = Depends(get_db),
                           ctx=Depends(view)):
    return await _svc(session).versions_of(drawing_id)


@router.post("/{drawing_id}/versions", summary="新增图纸版本")
async def drawing_version_add(drawing_id: int, payload: dict,
                              session: AsyncSession = Depends(get_db), ctx=Depends(upload)):
    result = await _svc(session).add_version(drawing_id, payload)
    await session.commit()
    return result


@router.put("/{drawing_id}/versions/{version_id}", summary="修改图纸版本")
async def drawing_version_update(drawing_id: int, version_id: int, payload: dict,
                                 session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await _svc(session).update_version(drawing_id, version_id, payload)
    await session.commit()
    return result


@router.delete("/{drawing_id}/versions/{version_id}", summary="删除图纸版本")
async def drawing_version_delete(drawing_id: int, version_id: int,
                                 session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await _svc(session).delete_version(drawing_id, version_id)
    await session.commit()
    return result


@router.post("/{drawing_id}/versions/{version_id}/submit", summary="提交受控审批")
async def drawing_version_submit(drawing_id: int, version_id: int,
                                 session: AsyncSession = Depends(get_db), ctx=Depends(upload)):
    result = await _svc(session).submit_version(drawing_id, version_id)
    await session.commit()
    return result


@router.post("/{drawing_id}/versions/{version_id}/approve", summary="审批通过（受控）")
async def drawing_version_approve(drawing_id: int, version_id: int, payload: dict | None = None,
                                  session: AsyncSession = Depends(get_db), ctx=Depends(approve)):
    result = await _svc(session).approve_version(drawing_id, version_id, payload or {})
    await session.commit()
    return result


@router.post("/{drawing_id}/versions/{version_id}/reject", summary="审批驳回")
async def drawing_version_reject(drawing_id: int, version_id: int, payload: dict | None = None,
                                 session: AsyncSession = Depends(get_db), ctx=Depends(approve)):
    result = await _svc(session).reject_version(drawing_id, version_id, payload or {})
    await session.commit()
    return result


@router.post("/{drawing_id}/versions/{version_id}/obsolete", summary="作废受控版本")
async def drawing_version_obsolete(drawing_id: int, version_id: int,
                                   session: AsyncSession = Depends(get_db),
                                   ctx=Depends(obsolete)):
    result = await _svc(session).obsolete_version(drawing_id, version_id)
    await session.commit()
    return result


@router.post("/{drawing_id}/versions/{version_id}/restore", summary="恢复受控")
async def drawing_version_restore(drawing_id: int, version_id: int,
                                  session: AsyncSession = Depends(get_db),
                                  ctx=Depends(obsolete)):
    result = await _svc(session).restore_version(drawing_id, version_id)
    await session.commit()
    return result


@router.post("/{drawing_id}/versions/{version_id}/ocr", summary="回写图纸 OCR 文本")
async def drawing_version_ocr(drawing_id: int, version_id: int, payload: dict,
                              session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await _svc(session).set_ocr(drawing_id, version_id, payload)
    await session.commit()
    return result


# ------------------------------------------------------------------ 查看 / 下载 / 打印
@router.post("/{drawing_id}/access", summary="记录查看并取水印")
async def drawing_access(drawing_id: int, payload: dict | None = None,
                         session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    body = payload or {}
    try:
        result = await _svc(session).access(drawing_id, str(body.get("action") or "VIEW"),
                                            version_id=body.get("versionId"))
    except AppError as exc:
        await _keep_denied(session, exc)
        raise
    await session.commit()
    return result


@router.get("/{drawing_id}/versions/{version_id}/raw", summary="在线预览原文件",
            response_class=FileResponse)
async def drawing_raw(drawing_id: int, version_id: int, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    path, name = await _svc(session).raw_file(drawing_id, version_id)
    await session.commit()
    return FileResponse(path, filename=name, content_disposition_type="inline")


@router.get("/{drawing_id}/versions/{version_id}/download", summary="下载图纸",
            response_class=FileResponse)
async def drawing_download(drawing_id: int, version_id: int,
                           session: AsyncSession = Depends(get_db), ctx=Depends(download)):
    try:
        path, name = await _svc(session).file_of(drawing_id, version_id, action="DOWNLOAD")
    except AppError as exc:
        await _keep_denied(session, exc)
        raise
    await session.commit()
    return FileResponse(path, filename=name)


@router.get("/{drawing_id}/versions/{version_id}/print", summary="取打印用原文件",
            response_class=FileResponse)
async def drawing_print(drawing_id: int, version_id: int,
                        session: AsyncSession = Depends(get_db), ctx=Depends(print_perm)):
    try:
        path, name = await _svc(session).file_of(drawing_id, version_id, action="PRINT")
    except AppError as exc:
        await _keep_denied(session, exc)
        raise
    await session.commit()
    return FileResponse(path, filename=name, content_disposition_type="inline")


# ------------------------------------------------------------------ 关联
@router.get("/{drawing_id}/links", summary="图纸关联列表")
async def drawing_links(drawing_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).links_of(drawing_id)


@router.post("/{drawing_id}/links", summary="新增图纸关联")
async def drawing_link_add(drawing_id: int, payload: dict,
                           session: AsyncSession = Depends(get_db), ctx=Depends(link)):
    result = await _svc(session).add_link(drawing_id, payload)
    await session.commit()
    return result


@router.delete("/{drawing_id}/links/{link_id}", summary="删除图纸关联")
async def drawing_link_delete(drawing_id: int, link_id: int,
                              session: AsyncSession = Depends(get_db), ctx=Depends(link)):
    result = await _svc(session).delete_link(drawing_id, link_id)
    await session.commit()
    return result
