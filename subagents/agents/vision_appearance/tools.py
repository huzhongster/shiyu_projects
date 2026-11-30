# -*- coding: utf-8 -*-
"""工具白名单：视觉与外观检测分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_vision_queries",
    "analyze_csv_pareto",
    "compare_csv_groups",
    "describe_mes_table",
    "run_readonly_sql",
    "run_sql_to_csv",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
