# -*- coding: utf-8 -*-
"""routes.api_v1.kb_doc_routes —— 知识库文档上传 / 解析 / 分片 / 预览 / 检索。

实现说明见 ``services.kb_service``：
* 上传经 ``services.file_store`` 校验后写入数据库 BLOB（20MB/文件）；
* 按 ``sha256`` 幂等，重复上传返回已有 ``doc_id`` + ``duplicated=true``；
* 文本解析复用 ``core.doc_parse``；扫描 PDF 无文本层标记 ``unsupported``（不做 OCR）；
* 检索仅支持 ``mode=keyword``；``mode=vector`` 返回 400 并提示本期未实现；
* 写操作要求 ``X-Role`` 在 ``WRITE_ROLES`` 内（admin/quality/process/engineer）；
  ``supplier`` 角色只能看到 ``category=供应商资料``。
"""
from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse

from core import attachment_runtime as rt
from core.api_errors import bad_param, role_denied
from core.permissions import require_permission
from core.permissions import require_permission
from routes.api_v1._leak_guard import actor_of, role_of
from routes.api_v1.envelope import Timer, new_trace_id, ok, ok_page
from services import fmea, file_store, kb_service

logger = logging.getLogger("jac_s800.routes.kb")

router = APIRouter(prefix="/kb", tags=["v1 · kb"])


def _actor(request: Request) -> tuple[str, str]:
    return actor_of(request), role_of(request)


def _require_write(request: Request) -> tuple[str, str]:
    actor, role = _actor(request)
    require_permission(request, "business:write")
    return actor, role


# ── 静态路径（必须在 /documents/{doc_id}/... 之前）─────────────
@router.post("/upload", summary="上传知识文档（PDF/Word/Markdown，按 SHA-256 幂等）")
async def kb_upload(
    request: Request,
    file: UploadFile = File(..., description="待上传文件"),
    title: str | None = Form(None, description="标题，缺省取文件名（去扩展名）"),
    category: str = Form("未分类", description="工艺规范/失效案例/整改案例/标准作业/供应商资料"),
    version: str = Form("v1", description="版本号，同标题多版本共存"),
):
    actor, role = _require_write(request)
    name = rt.sanitize_filename(getattr(file, "filename", "") or "")
    if not name:
        raise bad_param("文件名不能为空")
    sink: file_store.BlobUploadSink | None = None
    with Timer() as t:
        try:
            sink = file_store.BlobUploadSink("kb", name)
            while True:
                chunk = await file.read(64 * 1024)
                if not chunk:
                    break
                sink.write(chunk)
            meta = sink.close()
        except rt.AttachmentError as exc:
            if sink is not None:
                sink.abort()
            raise bad_param(exc.reason, detail={"code": getattr(exc, "code", "")}) from exc
        except Exception:
            if sink is not None:
                sink.abort()
            raise
        finally:
            try:
                await file.close()
            except Exception:  # noqa: BLE001
                pass
        data = kb_service.ingest(
            meta, title=title, category=category or "未分类", version=version or "v1",
            operator=actor,
        )
        fmea.audit_event(
            entity_type="document", entity_id=data["docId"],
            action="upload",
            after={"title": data.get("title"), "sha256": data.get("sha256"),
                   "category": data.get("category"), "duplicated": data.get("duplicated")},
            actor=actor, role=role, source="kb",
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/documents", summary="文档列表（元数据 + 解析/分片状态）")
def kb_documents(
    request: Request,
    category: str | None = Query(None, description="分类过滤，可逗号分隔"),
    doc_type: str | None = Query(None, description="md / html / pdf / docx / txt"),
    parse_status: str | None = Query(None, description="pending/parsed/chunked/failed/unsupported"),
    title: str | None = Query(None, description="标题模糊匹配"),
    start: str | None = Query(None, description="上传起始日 YYYY-MM-DD"),
    end: str | None = Query(None, description="上传结束日 YYYY-MM-DD"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    role = role_of(request)
    with Timer() as t:
        items, total = kb_service.list_documents(
            category=category, doc_type=doc_type, parse_status=parse_status,
            title=title, start=start, end=end, page=page, page_size=page_size,
            role=role,
        )
    return ok_page(items, page=page, page_size=page_size, total=total,
                   query_ms=t.ms, trace_id=new_trace_id())


@router.get("/search", summary="知识检索（关键词命中，返回高亮片段与来源文档）")
def kb_search(
    request: Request,
    q: str = Query(..., min_length=1, description="检索词"),
    mode: str = Query("keyword", description="keyword（本期）/ vector（未实现）"),
    category: str | None = Query(None, description="限定分类"),
    doc_id: str | None = Query(None, description="限定单文档内检索"),
    top_k: int = Query(10, ge=1, le=50, description="返回片段数"),
    highlight: int = Query(1, ge=0, le=1, description="1 = 返回 <em> 高亮片段"),
):
    with Timer() as t:
        data = kb_service.search(
            q, mode=mode, category=category, doc_id=doc_id, top_k=top_k,
            highlight=bool(highlight), role=role_of(request),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 动态路径 ─────────────────────────────────────────────────
@router.get("/documents/{doc_id}", summary="文档详情（元数据 + 解析状态）")
def kb_document_detail(request: Request, doc_id: str):
    data = kb_service.get_document(doc_id)
    if role_of(request) == "supplier" and data.get("category") != "供应商资料":
        raise role_denied("supplier 角色只能查看供应商资料")
    with Timer() as t:
        return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.delete("/documents/{doc_id}", summary="删除文档及其分片（同时清理落盘文件）")
def kb_document_delete(request: Request, doc_id: str):
    actor, role = _require_write(request)
    with Timer() as t:
        data = kb_service.delete_document(doc_id, actor=actor)
        fmea.audit_event(
            entity_type="document", entity_id=doc_id, action="delete",
            before={"docId": doc_id}, actor=actor, role=role, source="kb",
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/documents/{doc_id}/parse", summary="解析文档（抽文本 + 保留章节层级）")
def kb_document_parse(
    request: Request,
    doc_id: str,
    force: int = Query(0, ge=0, le=1, description="1 = 已解析也重跑"),
    ocr: int = Query(0, ge=0, le=1, description="1 = 对扫描件启用 OCR（缺依赖返回 unsupported）"),
):
    _require_write(request)
    if ocr:
        raise bad_param("本期不支持 OCR，请先转换为可复制文本的 PDF / Word / Markdown",
                        detail={"ocr": 1})
    with Timer() as t:
        data = kb_service.parse_document(doc_id, force=bool(force))
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/documents/{doc_id}/chunk", summary="分片（默认 800 字/片，保留章节路径，幂等重切）")
def kb_document_chunk(
    request: Request,
    doc_id: str,
    chunk_size: int = Query(800, ge=200, le=2000, description="单片目标字符数"),
    overlap: int = Query(80, ge=0, le=400, description="相邻片重叠字符数"),
    replace: int = Query(1, ge=0, le=1, description="1 = 先删旧分片再写入"),
):
    _require_write(request)
    with Timer() as t:
        data = kb_service.chunk_document(
            doc_id, chunk_size=chunk_size, overlap=overlap, replace=bool(replace),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/documents/{doc_id}/chunks", summary="文档分片明细（按 seq 升序）")
def kb_document_chunks(request: Request, doc_id: str):
    doc = kb_service.get_document(doc_id)
    if role_of(request) == "supplier" and doc.get("category") != "供应商资料":
        raise role_denied("supplier 角色只能查看供应商资料")
    with Timer() as t:
        chunks = kb_service.get_chunks(doc_id)
    return ok({"docId": doc_id, "total": len(chunks), "chunks": chunks},
              query_ms=t.ms, trace_id=new_trace_id())


@router.get("/documents/{doc_id}/preview", summary="在线预览（按章节树 + 关键词高亮）")
def kb_document_preview(
    request: Request,
    doc_id: str,
    q: str | None = Query(None, description="高亮关键词"),
    section: str | None = Query(None, description="只返回某章节（section_path 前缀）"),
    fmt: str = Query("html", description="html / text"),
):
    doc = kb_service.get_document(doc_id)
    if role_of(request) == "supplier" and doc.get("category") != "供应商资料":
        raise role_denied("supplier 角色只能查看供应商资料")
    with Timer() as t:
        data = kb_service.preview(doc_id, q=q, section=section, fmt=fmt)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/documents/{doc_id}/download", summary="下载原始文件（保留原文件名与 MIME）")
def kb_document_download(
    request: Request,
    doc_id: str,
    inline: int = Query(0, ge=0, le=1, description="1 = 内联预览，0 = 附件下载"),
):
    require_permission(request, "data:export", "supplier:read")
    doc = kb_service.get_document(doc_id)
    if role_of(request) == "supplier" and doc.get("category") != "供应商资料":
        raise role_denied("supplier 角色只能查看供应商资料")
    info = kb_service.download_info(doc_id)
    # 上传文档一律作为附件下载，禁止在浏览器中内联执行
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(info['filename'])}",
        "Content-Length": str(int(info["bytes"])),
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "Cache-Control": "private, max-age=600",
    }
    return StreamingResponse(info["iter"], media_type=info["mime"], headers=headers)
