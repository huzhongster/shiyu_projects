# -*- coding: utf-8 -*-
"""工具白名单：产品主数据发布校验员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_masterdata_consistency_queries",
    "describe_mes_table",
    "find_mes_relationships",
    "run_readonly_sql",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
