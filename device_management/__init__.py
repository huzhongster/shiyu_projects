#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备文档管理 (device_management) — RAG 知识库管理包

提供文档解析、OCR、全文检索、向量检索、LLM摘要等功能。
对外暴露简洁的 API 供路由层调用。

主要导出:
- DocumentParser: 核心文档解析与检索编排器
- init_doc_db: 初始化文档数据库表
- get_parser: 获取 DocumentParser 单例
- convert_document_to_images: 文档转图片
- get_whoosh_manager: Whoosh 索引管理器
- get_chunk_manager: SQLite 向量块管理器
- init_ocr_model: PP-OCR 识别器
- generate_summary: LLM 摘要生成
"""
from __future__ import annotations

from .config import device_doc_config
from .document_parser import DocumentParser, init_doc_db, get_parser
from .convert_documents_to_jpg import convert_document_to_images
from .document_chunk_manager import get_chunk_manager, DocumentChunkManager
from .whoosh_function import get_whoosh_manager, WhooshIndexManager
from .ppocr.image_ocr import init_ocr_model, OptimizedPPOCRv5, perform_ocr_on_image, extract_text_from_image
from .summary_function import generate_summary, generate_structured_summary_with_qwen_openai
from .utils import (
    l2_normalize,
    search_top_k_vectorized,
    get_parsed_text_content,
    parse_pages,
    extract_embeddable_texts,
)

__all__ = [
    # 核心编排器
    "DocumentParser",
    "init_doc_db",
    "get_parser",
    # 配置
    "device_doc_config",
    # 文档转换
    "convert_document_to_images",
    # 向量存储
    "get_chunk_manager",
    "DocumentChunkManager",
    # 全文检索
    "get_whoosh_manager",
    "WhooshIndexManager",
    # OCR
    "init_ocr_model",
    "OptimizedPPOCRv5",
    "perform_ocr_on_image",
    "extract_text_from_image",
    # 摘要
    "generate_summary",
    "generate_structured_summary_with_qwen_openai",
    # 工具
    "l2_normalize",
    "search_top_k_vectorized",
    "get_parsed_text_content",
    "parse_pages",
    "extract_embeddable_texts",
]
