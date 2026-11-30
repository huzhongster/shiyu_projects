# -*- coding: utf-8 -*-
"""工具白名单：辅助工艺参数分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_aux_process_queries",
    "build_parameter_drift_query",
    "analyze_csv_cpk",
    "analyze_csv_pareto",
    "run_sql_to_csv",
    "run_readonly_sql",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
