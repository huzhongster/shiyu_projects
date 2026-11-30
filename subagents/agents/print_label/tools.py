# -*- coding: utf-8 -*-
"""工具白名单：打印标签链路诊断员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_print_chain_query",
    "describe_mes_table",
    "run_readonly_sql",
    "run_sql_to_csv",
    "analyze_csv_pareto",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
