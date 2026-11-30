# -*- coding: utf-8 -*-
"""工具白名单：交接班生产摘要员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_oee_queries",
    "build_test_event_query",
    "build_equipment_queries",
    "build_integration_queries",
    "analyze_csv_pareto",
    "run_readonly_sql",
    "run_sql_to_csv",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
