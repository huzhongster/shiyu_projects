#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备文档管理 — 工具函数

从旧 __init__.py 中提取的向量归一化、文本解析、页面聚合等辅助函数。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)


# ==============================
# 向量工具
# ==============================

def l2_normalize(vector: np.ndarray) -> np.ndarray:
    """L2 归一化向量，避免除零"""
    norm = np.linalg.norm(vector)
    if norm == 0:
        return vector
    return vector / norm


def search_top_k_vectorized(
    query_vec: np.ndarray,
    meta_list: list[dict],
    vectors_matrix: np.ndarray,
    k: int = 20,
) -> list[tuple[dict, float]]:
    """
    在已归一化的向量矩阵中做余弦相似度检索，返回 top-k 结果。

    Args:
        query_vec: 查询向量 (d,)，已 L2 归一化
        meta_list: 元数据列表，长度 N
        vectors_matrix: 文档向量矩阵 (N, d)，已 L2 归一化
        k: 返回条数

    Returns:
        [(meta_dict, similarity_score), ...]  按分数降序
    """
    if vectors_matrix.shape[0] == 0:
        return []

    # 余弦相似度 = 点积（因为已归一化）
    scores = np.dot(vectors_matrix, query_vec)  # (N,)
    top_k_indices = np.argsort(scores)[::-1][:k]

    results: list[tuple[dict, float]] = []
    for idx in top_k_indices:
        score = float(scores[idx])
        if score > 0:  # 过滤掉完全不相关的
            results.append((meta_list[idx], score))

    return results


def search_similar_documents_from_sqlite(
    query_vec: np.ndarray,
    meta_list: list[dict],
    vectors_matrix: np.ndarray,
    k: int = 20,
) -> list[tuple[dict, float]]:
    """search_top_k_vectorized 的别名，兼容旧接口"""
    return search_top_k_vectorized(query_vec, meta_list, vectors_matrix, k)


# ==============================
# 文本解析工具
# ==============================

def get_parsed_text_content(parsed_text_path: str) -> str | None:
    """从解析后的 JSON 文件中提取 OCR 全文文本"""
    try:
        with open(parsed_text_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, list):
            texts = []
            for item in data:
                if isinstance(item, dict) and item.get("text"):
                    texts.append(item["text"])
            return "\n".join(texts) if texts else None

        if isinstance(data, dict) and data.get("text"):
            return data["text"]

        return None
    except Exception as e:
        logger.warning("读取解析文本失败: %s, error=%s", parsed_text_path, e)
        return None


def get_min_max_neighbors_with_original(nums: list[int]) -> list[int]:
    """
    将页面号列表中连续的页面号聚合为范围表示。
    例如 [1,2,3,5,6,9] → [1, 3, 5, 6, 9]
    """
    if not nums:
        return []

    sorted_nums = sorted(set(nums))
    result: list[int] = []
    i = 0
    while i < len(sorted_nums):
        start = sorted_nums[i]
        j = i
        while j + 1 < len(sorted_nums) and sorted_nums[j + 1] == sorted_nums[j] + 1:
            j += 1
        end = sorted_nums[j]
        if start == end:
            result.append(start)
        else:
            result.append(start)
            result.append(end)
        i = j + 1
    return result


def parse_pages(text: str) -> list[int]:
    """
    从文本中提取页面号列表。
    支持格式: "1-3,5,7-9" 或 "第1页" 或 "page 1"
    """
    pages: set[int] = set()

    # 匹配 "1-3" 范围
    range_pattern = re.compile(r"(\d+)\s*[-–]\s*(\d+)")
    for m in range_pattern.finditer(text):
        start, end = int(m.group(1)), int(m.group(2))
        for p in range(start, end + 1):
            pages.add(p)

    # 匹配单独的数字
    single_pattern = re.compile(r"(?<![-\d])\d+(?![-\d])")
    for m in single_pattern.finditer(text):
        pages.add(int(m.group()))

    return sorted(pages)


def extract_embeddable_texts(
    structured_json: dict | None,
    pages_results_json: list | None = None,
) -> list[dict]:
    """
    从结构化 JSON 中提取可供嵌入的文本片段列表。

    Args:
        structured_json: LLM 生成的摘要结构化 JSON
        pages_results_json: OCR 逐页结果

    Returns:
        [{"text": "...", "metadata": {...}}, ...]
    """
    texts: list[dict] = []

    if structured_json:
        # 提取 title
        title = structured_json.get("title", "")
        if title:
            texts.append({"text": f"文档标题: {title}", "metadata": {"type": "title"}})

        # 提取 summary_list
        summary_list = structured_json.get("summary_list", [])
        if isinstance(summary_list, list):
            for item in summary_list:
                if isinstance(item, dict):
                    chapter = item.get("chapter", "")
                    key_points = item.get("key_points", [])
                    from_pages = item.get("from_pages", [])

                    text_parts = [chapter] if chapter else []
                    if isinstance(key_points, list):
                        text_parts.extend(key_points)
                    combined = "\n".join(text_parts)
                    if combined.strip():
                        texts.append({
                            "text": combined,
                            "metadata": {
                                "type": "summary",
                                "chapter": chapter,
                                "from_pages": from_pages,
                            },
                        })

    # 从 OCR 逐页结果中提取
    if pages_results_json and isinstance(pages_results_json, list):
        for page_item in pages_results_json:
            if isinstance(page_item, dict):
                page_text = page_item.get("text", "")
                page_num = page_item.get("page", 0)
                if page_text.strip():
                    texts.append({
                        "text": page_text,
                        "metadata": {"type": "page", "page": page_num},
                    })

    return texts
