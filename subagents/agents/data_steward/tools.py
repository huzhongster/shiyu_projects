# -*- coding: utf-8 -*-
"""工具白名单：MES 数据字典管家只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "attachment_read",
    "data_source_status",
    "list_mes_devices",
    "search_mes_dictionary",
    "describe_mes_table",
    "find_mes_relationships",
    "assess_mes_column_impact",
    "list_mes_tables",
    "build_mes_select",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
