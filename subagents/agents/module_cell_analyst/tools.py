# -*- coding: utf-8 -*-
"""工具白名单：电芯来料与模组段分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_module_trace_queries",
    "build_cell_containment_queries",
    "build_ocv_distribution_query",
    "describe_mes_table",
    "run_readonly_sql",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
