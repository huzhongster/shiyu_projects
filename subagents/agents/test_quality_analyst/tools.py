# -*- coding: utf-8 -*-
"""工具白名单：测试质量与直通率分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "attachment_read",
    "quality_ops_overview",
    "eol_quality",
    "data_source_status",
    "build_test_event_query",
    "build_fpy_query",
    "run_readonly_sql",
    "analyze_csv_pareto",
    "compare_csv_groups",
    "describe_mes_table",
    "run_sql_to_csv",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
