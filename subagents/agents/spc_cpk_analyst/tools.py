# -*- coding: utf-8 -*-
"""工具白名单：SPC 与过程能力分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "attachment_read",
    "run_sql_to_csv",
    "run_readonly_sql",
    "analyze_csv_cpk",
    "summarize_csv",
    "compare_csv_groups",
    "analyze_csv_trend",
    "analyze_csv_pareto",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
