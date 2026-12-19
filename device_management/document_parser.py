#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备文档管理 — 核心文档解析与检索编排器

职责：
1. 文档解析管道：格式检测 → 转图片 → OCR → 切片 → 嵌入 → Whoosh 索引 → LLM 摘要
2. 混合检索：Whoosh BM25 全文 + SQLite 向量语义检索，双路召回合并排序
3. 文档删除：清理文件、Whoosh 索引、SQLite 向量/元数据
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import numpy as np

# ── 文本切片器（兼容多版本 langchain） ──
try:
    from langchain_text_splitters import RecursiveCharacterTextSplitter
except Exception:
    try:
        from langchain.text_splitter import RecursiveCharacterTextSplitter
    except Exception:
        # 简易回退实现
        import re as _re
        
        class RecursiveCharacterTextSplitter:
            """简易文本切片器，当 langchain 不可用时使用"""
            def __init__(self, chunk_size=3000, chunk_overlap=300, separators=None, **kwargs):
                self.chunk_size = chunk_size
                self.chunk_overlap = chunk_overlap
                self._separators = separators or ["\n\n", "\n", "。", ".", " ", ""]
            
            def split_text(self, text: str) -> list[str]:
                if len(text) <= self.chunk_size:
                    return [text]
                chunks = []
                start = 0
                while start < len(text):
                    end = min(start + self.chunk_size, len(text))
                    chunks.append(text[start:end])
                    start += (self.chunk_size - self.chunk_overlap)
                return chunks

logger = logging.getLogger(__name__)

from .config import device_doc_config
from .convert_documents_to_jpg import (
    convert_document_to_images,
    is_faq_by_heuristics,
    extract_faq_rows_to_text,
)
from .document_chunk_manager import get_chunk_manager
from .whoosh_function import get_whoosh_manager
from .ppocr.image_ocr import init_ocr_model, perform_ocr_on_image
from .summary_function import generate_summary
from .utils import (
    l2_normalize,
    get_parsed_text_content,
    search_top_k_vectorized,
    extract_embeddable_texts,
)

# ── 文本切片器（兼容多版本 langchain） ──
try:
    from langchain_text_splitters import RecursiveCharacterTextSplitter
except Exception:
    try:
        from langchain.text_splitter import RecursiveCharacterTextSplitter
    except Exception:
        # 简易回退实现
        import re as _re
        
        class RecursiveCharacterTextSplitter:
            """简易文本切片器，当 langchain 不可用时使用"""
            def __init__(self, chunk_size=3000, chunk_overlap=300, separators=None, **kwargs):
                self.chunk_size = chunk_size
                self.chunk_overlap = chunk_overlap
                self._separators = separators or ["\n\n", "\n", "。", ".", " ", ""]
            
            def split_text(self, text: str) -> list[str]:
                if len(text) <= self.chunk_size:
                    return [text]
                chunks = []
                start = 0
                while start < len(text):
                    end = min(start + self.chunk_size, len(text))
                    chunks.append(text[start:end])
                    start += (self.chunk_size - self.chunk_overlap)
                return chunks

# ── 配置 ──
DOC_STORAGE_DIR = device_doc_config.DOC_STORAGE_DIR
CHUNK_SIZE = device_doc_config.CHUNK_SIZE
CHUNK_OVERLAP = device_doc_config.CHUNK_OVERLAP
EMBEDDING_DIM = device_doc_config.EMBEDDING_DIM


# ==============================
# SQLite 任务状态表（device_documents）
# ==============================

import sqlite3
from contextlib import contextmanager


@contextmanager
def _get_db_conn():
    """获取 vectors.db 连接"""
    conn = sqlite3.connect(str(device_doc_config.VECTOR_DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_doc_db():
    """初始化文档管理相关数据库表"""
    device_doc_config.ensure_directories()
    with _get_db_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS device_documents (
                task_id TEXT PRIMARY KEY,
                original_filename TEXT NOT NULL,
                original_file_path TEXT NOT NULL,
                image_paths TEXT,
                parsed_text_path TEXT,
                summary_json TEXT,
                status TEXT DEFAULT 'queued',
                total_pages INTEGER DEFAULT 0,
                total_chunks INTEGER DEFAULT 0,
                error_message TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS device_doc_analysis (
                模版ID TEXT,
                模板名字 TEXT,
                指标名称 TEXT,
                单位 TEXT,
                报警内容 TEXT,
                报警具体描述 TEXT,
                触发形式 TEXT,
                一级预警阈值 TEXT,
                二级预警阈值 TEXT,
                三级预警阈值 TEXT,
                元素ID TEXT,
                文档名字 TEXT,
                created_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS device_doc_panel (
                模版ID TEXT,
                模板名字 TEXT,
                指标名称 TEXT,
                指标描述 TEXT,
                时间滑动窗口大小 TEXT,
                指标计算公式 TEXT,
                图表类型 TEXT,
                元素ID TEXT,
                文档名字 TEXT,
                created_at TEXT
            )
        """)
        logger.info("文档数据库表初始化完成")


# ==============================
# DocumentParser — 核心编排器
# ==============================

class DocumentParser:
    """设备文档 RAG 知识库核心解析器"""

    def __init__(self, llm_instance=None):
        """
        Args:
            llm_instance: LLM 实例（ChatOpenAI 或 OpenAI 客户端），
                          用于生成文档摘要和文本嵌入
        """
        self.llm = llm_instance
        self._ocr_instance = None

    @property
    def ocr(self):
        """延迟加载 OCR 实例"""
        if self._ocr_instance is None:
            self._ocr_instance = init_ocr_model()
        return self._ocr_instance

    # ── 嵌入向量生成 ──

    def _embed_text(self, text: str) -> np.ndarray:
        """单文本 → 归一化向量"""
        if self.llm is None:
            logger.warning("LLM 实例未注入，返回零向量")
            return np.zeros(EMBEDDING_DIM, dtype=np.float32)

        try:
            # LangChain ChatOpenAI 的 embed_query 方法
            if hasattr(self.llm, 'embed_query'):
                vec = self.llm.embed_query(text)
                return l2_normalize(np.array(vec, dtype=np.float32))

            # OpenAI 客户端
            if hasattr(self.llm, 'embeddings'):
                resp = self.llm.embeddings.create(model="text-embedding-3-small", input=text)
                vec = resp.data[0].embedding
                return l2_normalize(np.array(vec, dtype=np.float32))

            logger.warning("LLM 实例不支持嵌入方法")
            return np.zeros(EMBEDDING_DIM, dtype=np.float32)
        except Exception as e:
            logger.error(f"文本嵌入失败: {e}")
            return np.zeros(EMBEDDING_DIM, dtype=np.float32)

    def _embed_texts(self, texts: list[str]) -> np.ndarray:
        """批量文本 → 归一化向量矩阵 (N, d)"""
        if not texts:
            return np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
        return np.stack([self._embed_text(t) for t in texts], axis=0)

    # ── 文档处理管道 ──

    def process_document(self, file_path: str, task_id: str | None = None) -> dict:
        """
        完整文档处理管道。

        Args:
            file_path: 源文件绝对路径
            task_id: 任务 ID，不传则自动生成

        Returns:
            {"task_id": ..., "status": ..., "total_pages": ..., ...}
        """
        if task_id is None:
            task_id = str(uuid.uuid4())

        file_path = str(file_path)
        original_filename = os.path.basename(file_path)

        # 更新状态：processing（同时写入 original_filename）
        _update_task_status(task_id, "processing",
                            original_filename=original_filename,
                            file_path=file_path)

        try:
            ext = os.path.splitext(file_path)[1].lower()

            # === 分支1: Excel FAQ 特殊处理 ===
            if ext in (".xls", ".xlsx"):
                faq_check = is_faq_by_heuristics(file_path)
                if faq_check.get("is_faq"):
                    logger.info("[DocumentParser] 检测到 FAQ 型 Excel: %s", original_filename)
                    faq_rows = extract_faq_rows_to_text(file_path)
                    ocr_text = json.dumps(faq_rows, ensure_ascii=False)
                    total_pages = len(faq_rows)
                    image_paths = []
                else:
                    logger.info("[DocumentParser] 普通 Excel: %s，跳过图片转换", original_filename)
                    ocr_text = _read_excel_as_text(file_path)
                    total_pages = 1
                    image_paths = []
            else:
                # === 分支2: 文档 → 图片 → OCR ===
                image_paths = convert_document_to_images(file_path)
                total_pages = len(image_paths)
                logger.info("[DocumentParser] 文档转为 %d 张图片: %s", total_pages, original_filename)

                if total_pages == 0:
                    raise ValueError(f"文档转换后无图片: {original_filename}")

                ocr_parts: list[str] = []
                for i, img_path in enumerate(image_paths):
                    text = perform_ocr_on_image(img_path, self.ocr)
                    ocr_parts.append(text)
                    logger.debug("[DocumentParser] OCR 完成 第%d/%d页: %s", i + 1, total_pages, original_filename)
                ocr_text = "\n\n".join(ocr_parts)

            if not ocr_text or not ocr_text.strip():
                raise ValueError(f"OCR 结果为空: {original_filename}")

            # 保存 OCR 结果
            parsed_text_path = str(DOC_STORAGE_DIR / f"{task_id}_parsed.json")
            with open(parsed_text_path, "w", encoding="utf-8") as f:
                json.dump({"task_id": task_id, "filename": original_filename, "ocr_text": ocr_text, "total_pages": total_pages}, f, ensure_ascii=False, indent=2)

            # === 文本切片 ===
            text_splitter = RecursiveCharacterTextSplitter(
                chunk_size=CHUNK_SIZE,
                chunk_overlap=CHUNK_OVERLAP,
                separators=["\n\n", "\n", "。", ".", " ", ""],
            )
            chunks = text_splitter.split_text(ocr_text)
            total_chunks = len(chunks)
            logger.info("[DocumentParser] 切片完成: %d chunks", total_chunks)

            # === LLM 摘要（异步友好，这里同步调用） ===
            summary_result: dict = {}
            try:
                summary_result = generate_summary(
                    content=ocr_text,
                    llm_instance=self.llm,
                )
                logger.info("[DocumentParser] 摘要生成完成: %s", summary_result.get("title", ""))
            except Exception as e:
                logger.warning("[DocumentParser] 摘要生成失败（非致命）: %s", e)

            # === 嵌入 + SQLite 向量索引 ===
            chunk_manager = get_chunk_manager()
            embeddings = self._embed_texts(chunks)

            for i, (chunk_text, emb) in enumerate(zip(chunks, embeddings)):
                chunk_manager.add_chunk(
                    file_path=file_path,
                    file_handle_id=task_id,
                    chunk_index=i,
                    content=chunk_text,
                    embedding=emb,
                    metadata={
                        "filename": original_filename,
                        "total_pages": total_pages,
                        "chunk_total": total_chunks,
                    },
                )

            logger.info("[DocumentParser] 向量索引完成: %d 条", total_chunks)

            # === Whoosh 全文索引 ===
            whoosh = get_whoosh_manager()
            for i, chunk_text in enumerate(chunks):
                whoosh.add_document(
                    doc_id=f"{task_id}_{i}",
                    file_path=file_path,
                    file_handle_id=task_id,
                    chunk_index=i,
                    content=chunk_text,
                    metadata={"filename": original_filename, "total_pages": total_pages},
                    title=summary_result.get("title", original_filename),
                    device_type=summary_result.get("device_type", ""),
                    device_name=summary_result.get("device_name", ""),
                    device_id=summary_result.get("device_id", ""),
                    text=chunk_text,
                    summary=json.dumps(summary_result, ensure_ascii=False) if summary_result else "",
                )

            logger.info("[DocumentParser] Whoosh 索引完成: %d 条", total_chunks)

            # === 更新最终状态 ===
            _update_task_status(
                task_id,
                "completed",
                total_pages=total_pages,
                total_chunks=total_chunks,
                image_paths=json.dumps(image_paths, ensure_ascii=False),
                parsed_text_path=parsed_text_path,
                summary_json=json.dumps(summary_result, ensure_ascii=False) if summary_result else None,
                original_filename=original_filename,
                file_path=file_path,
            )

            logger.info("[DocumentParser] 文档处理完成 | task_id=%s file=%s pages=%d chunks=%d",
                        task_id, original_filename, total_pages, total_chunks)

            return {
                "task_id": task_id,
                "status": "completed",
                "original_filename": original_filename,
                "total_pages": total_pages,
                "total_chunks": total_chunks,
                "summary": summary_result,
            }

        except Exception as e:
            logger.exception("[DocumentParser] 文档处理失败 | task_id=%s file=%s: %s", task_id, original_filename, e)
            _update_task_status(task_id, "failed", error=str(e))
            return {
                "task_id": task_id,
                "status": "failed",
                "error": str(e),
            }

    # ── 混合检索 ──

    def search_documents(
        self,
        query: str,
        top_k: int = 10,
        whoosh_weight: float = 0.5,
        vector_weight: float = 0.5,
    ) -> list[dict]:
        """
        混合检索：Whoosh BM25 + 向量语义。

        Args:
            query: 搜索查询
            top_k: 返回条数
            whoosh_weight: Whoosh 结果权重
            vector_weight: 向量结果权重

        Returns:
            [{"content": ..., "score": ..., "source": "whoosh"|"vector", ...}, ...]
        """
        # ── 1. Whoosh 全文检索 ──
        whoosh_results: list[tuple[dict, float]] = []
        try:
            whoosh = get_whoosh_manager()
            whoosh_results = whoosh.search_top_k(query, k=top_k * 2)
        except Exception as e:
            logger.warning("Whoosh 检索失败: %s", e)

        # ── 2. 向量语义检索 ──
        vector_results: list[tuple[dict, float]] = []
        try:
            chunk_manager = get_chunk_manager()
            meta_list, vectors_matrix = chunk_manager.load_from_sqlite_and_build_index()
            if len(meta_list) > 0 and vectors_matrix.shape[0] > 0:
                query_vec = self._embed_text(query)
                vector_results = search_top_k_vectorized(query_vec, meta_list, vectors_matrix, k=top_k * 2)
        except Exception as e:
            logger.warning("向量检索失败: %s", e)

        # ── 3. 合并去重排序 ──
        merged: dict[str, dict] = {}

        for meta, score in whoosh_results:
            chunk_id = str(meta.get("id", ""))
            merged[chunk_id] = {
                "content": meta.get("content", meta.get("text", "")),
                "score": score * whoosh_weight,
                "source": "whoosh",
                "file_path": meta.get("file_path", ""),
                "file_handle_id": meta.get("file_handle_id", ""),
                "chunk_index": meta.get("chunk_index", 0),
                "title": meta.get("title", ""),
            }

        for meta, score in vector_results:
            chunk_id = str(meta.get("id", ""))
            vec_score = score * vector_weight
            if chunk_id in merged:
                merged[chunk_id]["score"] += vec_score
                merged[chunk_id]["source"] = "hybrid"
            else:
                merged[chunk_id] = {
                    "content": meta.get("content", ""),
                    "score": vec_score,
                    "source": "vector",
                    "file_path": meta.get("file_path", ""),
                    "file_handle_id": meta.get("file_handle_id", ""),
                    "chunk_index": meta.get("chunk_index", 0),
                    "title": meta.get("title", ""),
                }

        # 按分数降序
        sorted_items = sorted(merged.values(), key=lambda x: x["score"], reverse=True)
        return sorted_items[:top_k]

    # ── 文档删除 ──

    def delete_document(self, task_id: str) -> dict:
        """删除文档及其所有索引"""
        deleted_info = {"task_id": task_id, "whoosh_deleted": 0, "sqlite_deleted": 0, "files_removed": []}

        # 1. 获取文档信息
        doc_info = _get_task_info(task_id)
        file_path = doc_info.get("original_file_path", "")
        parsed_path = doc_info.get("parsed_text_path", "")

        # 2. Whoosh 索引删除
        try:
            whoosh = get_whoosh_manager()
            deleted_info["whoosh_deleted"] = whoosh.delete_by_filters(file_handle_id=task_id)
        except Exception as e:
            logger.warning("Whoosh 删除失败: %s", e)

        # 3. SQLite 向量删除
        try:
            cm = get_chunk_manager()
            deleted_info["sqlite_deleted"] = cm.delete_from_sqlite_by_filters(file_handle_id=task_id)
        except Exception as e:
            logger.warning("SQLite 删除失败: %s", e)

        # 4. 清理解析文件
        if parsed_path and os.path.exists(parsed_path):
            os.remove(parsed_path)
            deleted_info["files_removed"].append(parsed_path)

        # 5. 清理任务状态
        _delete_task(task_id)

        logger.info("[DocumentParser] 文档已删除 | task_id=%s", task_id)
        return deleted_info

    # ── 文档信息查询 ──

    def get_document_info(self, task_id: str) -> dict | None:
        """获取文档处理信息"""
        return _get_task_info(task_id)

    def list_documents(self, status: str | None = None, page: int = 1, page_size: int = 50) -> dict:
        """列出所有文档（分页）"""
        return _list_tasks(status=status, page=page, page_size=page_size)

    def get_document_chunks(self, task_id: str) -> list[dict]:
        """获取文档的所有文本块"""
        try:
            cm = get_chunk_manager()
            meta_list, _ = cm.load_from_sqlite_and_build_index()
            return [m for m in meta_list if m.get("file_handle_id") == task_id]
        except Exception as e:
            logger.error("获取文档块失败: %s", e)
            return []

    def get_document_summary(self, task_id: str) -> dict | None:
        """获取文档 LLM 摘要"""
        info = _get_task_info(task_id)
        summary_json = info.get("summary_json")
        if summary_json:
            try:
                return json.loads(summary_json) if isinstance(summary_json, str) else summary_json
            except json.JSONDecodeError:
                return None
        return None


# ==============================
# 任务状态辅助 CRUD
# ==============================

def _update_task_status(
    task_id: str,
    status: str,
    **kwargs,
):
    """更新或插入任务记录"""
    now = datetime.utcnow().isoformat()
    with _get_db_conn() as conn:
        existing = conn.execute("SELECT task_id FROM device_documents WHERE task_id = ?", (task_id,)).fetchone()
        if existing:
            sets = ["status = ?", "updated_at = ?"]
            params = [status, now]
            for key, val in kwargs.items():
                if key in ("total_pages", "total_chunks"):
                    sets.append(f"{key} = ?")
                    params.append(val)
                elif key in ("image_paths", "parsed_text_path", "summary_json", "error_message", "original_filename", "error"):
                    col = "error_message" if key == "error" else key
                    sets.append(f"{col} = ?")
                    params.append(val if val is not None else "")
            params.append(task_id)
            conn.execute(f"UPDATE device_documents SET {', '.join(sets)} WHERE task_id = ?", params)
        else:
            conn.execute(
                """INSERT INTO device_documents
                   (task_id, original_filename, original_file_path, image_paths, parsed_text_path,
                    summary_json, status, total_pages, total_chunks, error_message, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task_id,
                    kwargs.get("original_filename", ""),
                    kwargs.get("file_path", ""),
                    kwargs.get("image_paths", ""),
                    kwargs.get("parsed_text_path", ""),
                    kwargs.get("summary_json", ""),
                    status,
                    kwargs.get("total_pages", 0),
                    kwargs.get("total_chunks", 0),
                    kwargs.get("error", kwargs.get("error_message", "")),
                    now, now,
                ),
            )


def _get_task_info(task_id: str) -> dict:
    """获取单个任务信息"""
    with _get_db_conn() as conn:
        row = conn.execute("SELECT * FROM device_documents WHERE task_id = ?", (task_id,)).fetchone()
        if row:
            return dict(row)
        return {}


def _list_tasks(status: str | None = None, page: int = 1, page_size: int = 50) -> dict:
    """列出所有任务（分页）"""
    with _get_db_conn() as conn:
        # 构建查询条件
        where_clause = ""
        params: list = []
        if status:
            where_clause = " WHERE status = ?"
            params.append(status)

        # 总数
        total_row = conn.execute(f"SELECT COUNT(*) FROM device_documents{where_clause}", params).fetchone()
        total = total_row[0] if total_row else 0

        # 分页查询
        offset = (page - 1) * page_size
        rows = conn.execute(
            f"SELECT * FROM device_documents{where_clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            params + [page_size, offset],
        ).fetchall()

        return {
            "items": [dict(r) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // page_size) if total > 0 else 1,
        }


def _delete_task(task_id: str):
    """删除任务记录"""
    with _get_db_conn() as conn:
        conn.execute("DELETE FROM device_documents WHERE task_id = ?", (task_id,))


# ==============================
# Excel 辅助
# ==============================

def _read_excel_as_text(file_path: str) -> str:
    """将 Excel 读取为文本（普通表格用）"""
    try:
        import pandas as pd
        df = pd.read_excel(file_path)
        return df.to_string(index=False)
    except Exception as e:
        logger.warning("Excel 转文本失败: %s", e)
        return f"[Excel 文件: {os.path.basename(file_path)}]"


# ==============================
# 全局解析器工厂
# ==============================

_parser: DocumentParser | None = None


def get_parser(llm_instance=None) -> DocumentParser:
    """获取 DocumentParser 单例"""
    global _parser
    if _parser is None or (llm_instance is not None and _parser.llm is None):
        _parser = DocumentParser(llm_instance=llm_instance)
    return _parser
