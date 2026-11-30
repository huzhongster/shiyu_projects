# -*- coding: utf-8 -*-
"""工具白名单：工步生命周期与返修链分析只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "describe_mes_table",
    "run_readonly_sql",
    "build_oee_queries",
    "build_pack_trace_queries",
    "run_sql_to_csv",
    "analyze_csv_trend",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
