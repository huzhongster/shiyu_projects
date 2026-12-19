# -*- coding: utf-8 -*-
"""subagents.query_router —— 业务域判定与取数计划子 Agent（纯文本）。"""
from __future__ import annotations

from core.llm_runtime import _deepseek_text_middleware
from subagents._loader import load

QUERY_ROUTER = {
    "name": "query_router",
    "description": (
        "涂装业务域路由：把用户问题映射到七大业务域（SPC/过程能力、异常与根因、全链路追溯、"
        "供应商画像、良率与缺陷、预测性维护、OEE 就绪度），并给出取数计划"
        "（用哪个工具、什么过滤条件、预期量级）与口径风险提示。"
        "熟悉 56 个涂装参数点（PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS）、100 台设备六测点、"
        "5 个涂料批次与 10 个涂装缺陷码。"
        "不取数、不下结论、不输出具体数值。当问题需要跨多个数据源、或你不确定该查哪张表时使用。"
    ),
    "system_prompt": load("query_router"),
    # ``tools: []`` 只去掉 10 个自定义取数工具；中间件注入的文件/执行工具仍在
    # （详见 query_rewriter.py 的注释）。“不取数”靠提示词约束 + 本提示词里明写的
    # “不输出任何具体数值”，不是靠工具列表为空。
    "tools": [],
    "middleware": [_deepseek_text_middleware],
    "skills": ["skills"],
}

__all__ = ["QUERY_ROUTER"]
