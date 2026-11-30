# -*- coding: utf-8 -*-
"""工具白名单：工艺路线配置体检员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_route_config_queries",
    "describe_mes_table",
    "run_readonly_sql",
    "find_mes_relationships",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
