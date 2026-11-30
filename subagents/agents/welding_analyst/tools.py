# -*- coding: utf-8 -*-
"""工具白名单：焊接与焊后质量分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "attachment_read",
    "build_welding_query",
    "build_parameter_drift_query",
    "analyze_csv_cpk",
    "compare_csv_groups",
    "run_sql_to_csv",
    "run_readonly_sql",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
