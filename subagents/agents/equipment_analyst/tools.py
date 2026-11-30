# -*- coding: utf-8 -*-
"""工具白名单：设备状态与上位机版本分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "data_source_status",
    "list_mes_devices",
    "list_device_points",
    "device_point_stats",
    "device_point_series",
    "oee_downtime_summary",
    "build_equipment_queries",
    "describe_mes_table",
    "run_readonly_sql",
    "run_sql_to_csv",
    "analyze_csv_trend",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
