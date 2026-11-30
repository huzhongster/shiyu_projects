# -*- coding: utf-8 -*-
"""工具白名单：改表影响面与迁移评估员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "assess_mes_column_impact",
    "find_mes_relationships",
    "build_ddl_migration",
    "review_mes_sql",
    "describe_mes_table",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
