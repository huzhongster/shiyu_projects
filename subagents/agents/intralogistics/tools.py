# -*- coding: utf-8 -*-
"""工具白名单：AGV 与台车周转分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_intralogistics_queries",
    "analyze_csv_trend",
    "describe_mes_table",
    "run_readonly_sql",
    "run_sql_to_csv",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
