# -*- coding: utf-8 -*-
"""工具白名单：MES SQL 上线审查员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "validate_mes_sql",
    "review_mes_sql",
    "describe_mes_table",
    "search_mes_dictionary",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
