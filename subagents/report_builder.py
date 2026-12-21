# -*- coding: utf-8 -*-
"""subagents.report_builder —— 报告组织子 Agent（纯文本）。"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from subagents._loader import load

REPORT_BUILDER = {
    "name": "report_builder",
    "description": (
        "涂装报告组织：把已经取好的结构化发现（工具返回的 JSON / 要点）组织成四段式中文报告"
        "（结论 / 口径与数据范围 / 支撑数据 / 置信度与局限），并给出 A/B/C 置信度判定。"
        "保留参数点编号、工序前缀、设备 uid、涂料批次号与缺陷码，单位写 μm/ΔE/℃/s/%/条/台。"
        "不新增数字、不把假设写成结论、不输出 OEE 综合分。"
        "当分析结果需要交付给涂装工艺/设备/质量工程师阅读、或要落盘成报告文件时使用。"
    ),
    "system_prompt": load("report_builder"),
    # 同 query_rewriter：空列表只去掉自定义取数工具，文件工具仍在。
    # 报告组织**不需要**落盘——写文件由主 Agent 用 finalize_report 统一做，
    # 子 Agent 自己写会产生主 Agent 不知道的孤儿文件。
    "tools": [],
    "middleware": [_deepseek_text_middleware],
    "skills": ["skills"],
}

__all__ = ["REPORT_BUILDER"]
