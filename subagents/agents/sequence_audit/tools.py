# -*- coding: utf-8 -*-
"""工具白名单：发号器与序列连续性审计员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "build_sequence_audit_queries",
    "describe_mes_table",
    "run_readonly_sql",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
