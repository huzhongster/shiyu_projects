# -*- coding: utf-8 -*-
"""工具白名单：物料绑定与批次消耗分析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_material_exposure_query",
    "build_lot_containment_queries",
    "describe_mes_table",
    "run_readonly_sql",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
