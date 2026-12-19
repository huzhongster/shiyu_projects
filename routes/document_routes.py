#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备文档管理 — REST API 路由

端点前缀: /api/documents/*

POST   /api/documents/upload         上传文档并触发异步处理
GET    /api/documents                 列出所有已上传文档
GET    /api/documents/{task_id}       获取单个文档详情
DELETE /api/documents/{task_id}       删除文档及其索引
POST   /api/documents/search          混合搜索文档内容
GET    /api/documents/{task_id}/chunks  获取文档的所有文本块
GET    /api/documents/{task_id}/summary 获取文档的 LLM 摘要
"""
from __future__ import annotations

import logging
import os
import shutil
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from device_management.document_parser import init_doc_db, get_parser, DocumentParser
from device_management.config import device_doc_config

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/documents", tags=["设备文档管理"])

# ── 文档存储目录 ──
DOC_STORAGE_DIR = device_doc_config.DOC_STORAGE_DIR


# ==============================
# 依赖注入：获取 DocumentParser
# ==============================

def get_doc_parser() -> DocumentParser:
    """获取 DocumentParser 实例（可从外部注入 LLM）"""
    return get_parser()


# ==============================
# Pydantic 模型
# ==============================

class SearchRequest(BaseModel):
    query: str = Field(..., description="搜索查询文本", examples=["设备故障怎么处理？"])
    top_k: int = Field(10, ge=1, le=100, description="返回结果数量")
    whoosh_weight: float = Field(0.5, ge=0.0, le=1.0, description="全文检索权重")
    vector_weight: float = Field(0.5, ge=0.0, le=1.0, description="向量检索权重")


class DocumentResponse(BaseModel):
    task_id: str
    original_filename: str
    status: str
    total_pages: int
    total_chunks: int
    error_message: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class SearchResult(BaseModel):
    content: str
    score: float
    source: str
    file_path: str
    file_handle_id: str
    chunk_index: int
    title: str


class ChunkResponse(BaseModel):
    id: int | str
    content: str
    chunk_index: int
    file_handle_id: str


class SummaryResponse(BaseModel):
    title: str | None = None
    device_type: str | None = None
    device_name: str | None = None
    device_id: str | None = None
    summary: str | None = None
    raw: dict | None = None


# ==============================
# 端点
# ==============================

@router.post("/upload")
async def upload_document(
    file: UploadFile = File(..., description="要上传的文档文件（支持 PDF/Word/PPT/Excel/图片等）"),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    parser: DocumentParser = Depends(get_doc_parser),
):
    """
    上传设备文档，后台自动处理（PDF→图片→OCR→切片→嵌入→索引→摘要）。

    - 返回 `task_id`，可通过 GET /api/documents/{task_id} 查询处理状态
    - 处理完成后可搜索和检索文档内容
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="文件名不能为空")

    # 生成 task_id
    task_id = str(uuid.uuid4())

    # 保存原始文件
    device_doc_config.ensure_directories()
    safe_name = Path(file.filename).name  # 过滤路径穿越
    dest_path = DOC_STORAGE_DIR / f"{task_id}_{safe_name}"
    try:
        with open(dest_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
    except Exception as e:
        logger.exception("文件保存失败: %s", e)
        raise HTTPException(status_code=500, detail=f"文件保存失败: {e}")
    finally:
        await file.close()

    # 异步后台处理
    background_tasks.add_task(
        parser.process_document,
        file_path=str(dest_path),
        task_id=task_id,
    )

    logger.info("文档已上传并加入处理队列 | task_id=%s filename=%s", task_id, safe_name)

    return {
        "task_id": task_id,
        "original_filename": safe_name,
        "status": "queued",
        "message": "文档已上传，正在后台处理中",
    }


class PaginatedDocumentResponse(BaseModel):
    items: list[DocumentResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


@router.get("")
async def list_documents(
    status: Optional[str] = Query(None, description="按状态过滤：queued/processing/completed/failed"),
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量，最大 200"),
    parser: DocumentParser = Depends(get_doc_parser),
) -> PaginatedDocumentResponse:
    """
    分页列出所有已上传的文档及其处理状态。
    """
    result = parser.list_documents(status=status, page=page, page_size=page_size)
    return PaginatedDocumentResponse(
        items=[
            DocumentResponse(
                task_id=d.get("task_id", ""),
                original_filename=d.get("original_filename", ""),
                status=d.get("status", ""),
                total_pages=d.get("total_pages", 0),
                total_chunks=d.get("total_chunks", 0),
                error_message=d.get("error_message"),
                created_at=d.get("created_at"),
                updated_at=d.get("updated_at"),
            )
            for d in result["items"]
        ],
        total=result["total"],
        page=result["page"],
        page_size=result["page_size"],
        total_pages=result["total_pages"],
    )


@router.get("/{task_id}")
async def get_document_detail(
    task_id: str,
    parser: DocumentParser = Depends(get_doc_parser),
) -> DocumentResponse:
    """
    获取单个文档的处理详情。
    """
    doc = parser.get_document_info(task_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"文档未找到: {task_id}")
    return DocumentResponse(
        task_id=doc.get("task_id", ""),
        original_filename=doc.get("original_filename", ""),
        status=doc.get("status", ""),
        total_pages=doc.get("total_pages", 0),
        total_chunks=doc.get("total_chunks", 0),
        error_message=doc.get("error_message"),
        created_at=doc.get("created_at"),
        updated_at=doc.get("updated_at"),
    )


@router.delete("/{task_id}")
async def delete_document(
    task_id: str,
    parser: DocumentParser = Depends(get_doc_parser),
):
    """
    删除文档及其所有关联的索引数据。
    """
    doc = parser.get_document_info(task_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"文档未找到: {task_id}")

    result = parser.delete_document(task_id)
    logger.info("文档已删除 | task_id=%s result=%s", task_id, result)
    return {"message": "文档已删除", "task_id": task_id, "details": result}


@router.post("/search")
async def search_documents(
    req: SearchRequest,
    parser: DocumentParser = Depends(get_doc_parser),
) -> list[SearchResult]:
    """
    混合搜索文档内容（Whoosh 全文 + 向量语义检索）。

    - 返回按相关性排序的结果列表
    - 每条结果包含匹配的文本块、来源文档和相关性分数
    """
    results = parser.search_documents(
        query=req.query,
        top_k=req.top_k,
        whoosh_weight=req.whoosh_weight,
        vector_weight=req.vector_weight,
    )
    return [
        SearchResult(
            content=r.get("content", ""),
            score=r.get("score", 0),
            source=r.get("source", ""),
            file_path=r.get("file_path", ""),
            file_handle_id=r.get("file_handle_id", ""),
            chunk_index=r.get("chunk_index", 0),
            title=r.get("title", ""),
        )
        for r in results
    ]


@router.get("/{task_id}/chunks")
async def get_document_chunks(
    task_id: str,
    parser: DocumentParser = Depends(get_doc_parser),
) -> list[ChunkResponse]:
    """
    获取某个文档的所有文本块。
    """
    doc = parser.get_document_info(task_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"文档未找到: {task_id}")

    chunks = parser.get_document_chunks(task_id)
    return [
        ChunkResponse(
            id=c.get("id", 0),
            content=c.get("content", ""),
            chunk_index=c.get("chunk_index", 0),
            file_handle_id=c.get("file_handle_id", ""),
        )
        for c in chunks
    ]


@router.get("/{task_id}/summary")
async def get_document_summary(
    task_id: str,
    parser: DocumentParser = Depends(get_doc_parser),
) -> SummaryResponse:
    """
    获取文档的 LLM 生成的结构化摘要。
    """
    doc = parser.get_document_info(task_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"文档未找到: {task_id}")

    summary = parser.get_document_summary(task_id)
    if not summary:
        return SummaryResponse(raw=None)

    return SummaryResponse(
        title=summary.get("title"),
        device_type=summary.get("device_type"),
        device_name=summary.get("device_name"),
        device_id=summary.get("device_id"),
        summary=summary.get("summary"),
        raw=summary,
    )
