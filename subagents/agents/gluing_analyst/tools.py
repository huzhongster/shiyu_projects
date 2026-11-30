# -*- coding: utf-8 -*-
"""工具白名单：涂胶工艺分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "attachment_read",
    "build_gluing_query",
    "build_parameter_drift_query",
    "analyze_csv_pareto",
    "compare_csv_groups",
    "run_readonly_sql",
    "run_sql_to_csv",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
