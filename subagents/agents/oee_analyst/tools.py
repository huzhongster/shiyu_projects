# -*- coding: utf-8 -*-
"""工具白名单：节拍、瓶颈与产能分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "attachment_read",
    "oee_readiness",
    "oee_loss_tree",
    "oee_downtime_summary",
    "data_source_status",
    "list_mes_devices",
    "device_point_stats",
    "build_oee_queries",
    "build_dashboard_queries",
    "analyze_csv_trend",
    "describe_mes_table",
    "run_readonly_sql",
    "run_sql_to_csv",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
