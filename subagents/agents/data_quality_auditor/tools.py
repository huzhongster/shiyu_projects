# -*- coding: utf-8 -*-
"""工具白名单：MES 数据质量稽核员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "describe_mes_table",
    "search_mes_dictionary",
    "run_readonly_sql",
    "build_mes_select",
    "validate_mes_sql",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
