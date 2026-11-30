# -*- coding: utf-8 -*-
"""工具白名单：NG 分层根因分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "attachment_read",
    "quality_ops_overview",
    "screw_quality",
    "welding_quality",
    "glue_window",
    "data_source_status",
    "build_test_event_query",
    "build_parameter_drift_query",
    "build_tightening_query",
    "build_gluing_query",
    "build_welding_query",
    "analyze_csv_pareto",
    "run_readonly_sql",
    "run_sql_to_csv",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
