# -*- coding: utf-8 -*-
"""工具白名单：电芯上传批次三段对账员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_cell_ingest_recon_queries",
    "build_json_profile_query",
    "run_readonly_sql",
    "run_sql_to_csv",
    "analyze_csv_pareto",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
