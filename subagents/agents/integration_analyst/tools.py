# -*- coding: utf-8 -*-
"""工具白名单：接口与数据上报诊断员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_integration_queries",
    "build_cell_ingest_recon_queries",
    "validate_mes_sql",
    "run_readonly_sql",
    "run_sql_to_csv",
    "analyze_csv_pareto",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
