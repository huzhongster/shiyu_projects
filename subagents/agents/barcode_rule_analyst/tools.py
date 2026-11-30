# -*- coding: utf-8 -*-
"""工具白名单：条码与铭牌规则解析员只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "inspect_pack_barcode",
    "describe_mes_table",
    "run_readonly_sql",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
