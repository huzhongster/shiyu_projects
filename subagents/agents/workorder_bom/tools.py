# -*- coding: utf-8 -*-
"""工具白名单：工单进度与 BOM 齐套分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_workorder_progress_query",
    "build_masterdata_consistency_queries",
    "describe_mes_table",
    "run_readonly_sql",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
