# -*- coding: utf-8 -*-
"""工具白名单：MES 车间看板设计器只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_dashboard_queries",
    "describe_mes_table",
    "run_readonly_sql",
    "run_sql_to_csv",
    "analyze_csv_trend",
    "analyze_csv_pareto",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
