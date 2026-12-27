# -*- coding: utf-8 -*-
"""routes.api_v1.kb_routes —— 知识库文档上传 / 解析 / 分片 / 检索（docx 1.5.2）。

**路由声明顺序**：``/documents`` ``/search`` 必须在 ``/documents/{doc_id}/...`` 之前
（否则 ``GET /api/v1/kb/documents`` 会被 ``/documents/{doc_id}`` 吃掉）。

## 分期

* Phase A：全部 501（本文件）
* Phase D：上传 → 存 ``data/kb/<doc_id>.<ext>`` + 写 ``jac_kb_document``；
  解析 → 抽文本 + 保留章节层级；分片 → 500–1000 字/片写 ``jac_kb_chunk``；
  检索 → ``FULLTEXT ... WITH PARSER ngram`` 关键词命中（``mode=keyword``）
* 向量化（``mode=vector``）**本期不实现**，返回 501 并指向
  ``jac_kb_chunk.embedding`` 占位列 —— 不要假装做了 RAG

## 幂等与版本

同一个 ``sha256`` 重复上传返回已有 ``doc_id``（``duplicated=true``），不产生副本。
同 ``title`` 不同内容 → 新 ``doc_id``，``version`` 自增，旧版本保留可检索
（docx 1.5.3.6 增量更新与版本管理）。

## RBAC（docx 1.5.4）

``X-Role`` 决定可见范围：``supplier`` 租户只能看 ``category=供应商资料`` 且响应
需脱敏；``admin`` / ``quality`` / ``process`` 可见全部。Phase D 实现时在
``services.kb_service`` 收口，不在路由里写 if。
"""
from __future__ import annotations

from fastapi import APIRouter, File, Form, Query, UploadFile

from routes.api_v1.envelope import nyi

router = APIRouter(prefix="/kb", tags=["v1 · kb"])


# ── 静态路径（必须在 /documents/{doc_id}/... 之前）─────────────
@router.post("/upload", summary="上传知识文档（PDF/Word/Markdown，按 SHA-256 幂等）")
async def kb_upload(
    file: UploadFile = File(..., description="待上传文件"),
    title: str | None = Form(None, description="标题，缺省取文件名（去扩展名）"),
    category: str = Form("未分类", description="工艺规范/失效案例/整改案例/标准作业/供应商资料"),
    version: str = Form("v1", description="版本号，同标题多版本共存"),
    operator: str | None = Form(None, description="上传人"),
):
    return nyi("POST /api/v1/kb/upload", phase="D")


@router.get("/documents", summary="文档列表（元数据 + 解析/分片状态）")
def kb_documents(
    category: str | None = Query(None, description="分类过滤，可逗号分隔"),
    doc_type: str | None = Query(None, description="md / html / pdf / docx / txt"),
    parse_status: str | None = Query(None, description="pending/parsed/chunked/failed/unsupported"),
    title: str | None = Query(None, description="标题模糊匹配"),
    start: str | None = Query(None, description="上传起始日 YYYY-MM-DD"),
    end: str | None = Query(None, description="上传结束日 YYYY-MM-DD"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    return nyi("GET /api/v1/kb/documents", phase="D")


@router.get("/search", summary="知识检索（关键词命中，返回高亮片段与来源文档）")
def kb_search(
    q: str = Query(..., min_length=1, description="检索词（中文走 ngram 全文索引）"),
    mode: str = Query("keyword", description="keyword（本期）/ vector（未实现，返回 501）"),
    category: str | None = Query(None, description="限定分类"),
    doc_id: str | None = Query(None, description="限定单文档内检索"),
    top_k: int = Query(10, ge=1, le=50, description="返回片段数"),
    highlight: int = Query(1, ge=0, le=1, description="1 = 返回 <em> 高亮片段"),
):
    return nyi("GET /api/v1/kb/search", phase="D")


# ── 动态路径 ─────────────────────────────────────────────────
@router.post("/documents/{doc_id}/parse", summary="解析文档（抽文本 + 保留章节层级，扫描件 OCR 降级）")
def kb_document_parse(
    doc_id: str,
    force: int = Query(0, ge=0, le=1, description="1 = 已解析也重跑"),
    ocr: int = Query(0, ge=0, le=1, description="1 = 对扫描件启用 OCR（缺依赖时返回 unsupported）"),
):
    return nyi("POST /api/v1/kb/documents/{id}/parse", phase="D")


@router.post("/documents/{doc_id}/chunk", summary="分片（默认 500-1000 字/片，保留章节路径，幂等重切）")
def kb_document_chunk(
    doc_id: str,
    chunk_size: int = Query(800, ge=200, le=2000, description="单片目标字符数"),
    overlap: int = Query(80, ge=0, le=400, description="相邻片重叠字符数"),
    replace: int = Query(1, ge=0, le=1, description="1 = 先删旧分片再写入"),
):
    return nyi("POST /api/v1/kb/documents/{id}/chunk", phase="D")


@router.get("/documents/{doc_id}/preview", summary="在线预览（按章节树 + 关键词高亮 + 目录跳转锚点）")
def kb_document_preview(
    doc_id: str,
    q: str | None = Query(None, description="高亮关键词"),
    section: str | None = Query(None, description="只返回某章节（section_path 前缀）"),
    fmt: str = Query("html", description="html / text"),
):
    return nyi("GET /api/v1/kb/documents/{id}/preview", phase="D")


@router.get("/documents/{doc_id}/download", summary="下载原始文件（保留原文件名与 MIME）")
def kb_document_download(
    doc_id: str,
    inline: int = Query(0, ge=0, le=1, description="1 = 内联预览，0 = 附件下载"),
):
    return nyi("GET /api/v1/kb/documents/{id}/download", phase="D")
