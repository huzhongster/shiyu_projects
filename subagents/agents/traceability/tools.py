# -*- coding: utf-8 -*-
"""工具白名单：单件全链路追溯与批次围堵只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "attachment_read",
    "trace_pack_profile",
    "trace_module_profile",
    "build_pack_trace_queries",
    "build_module_trace_queries",
    "build_cell_containment_queries",
    "build_lot_containment_queries",
    "run_readonly_sql",
    "describe_mes_table",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
