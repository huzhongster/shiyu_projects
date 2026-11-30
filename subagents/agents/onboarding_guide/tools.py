# -*- coding: utf-8 -*-
"""工具白名单：MES 数据地图与新人导航只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "list_mes_tables",
    "search_mes_dictionary",
    "describe_mes_table",
    "find_mes_relationships",
    "build_mes_select",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
