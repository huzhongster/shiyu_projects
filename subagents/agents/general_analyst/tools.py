# -*- coding: utf-8 -*-
"""工具白名单：通用兜底分析员（元技能链路）只允许使用这些工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "attachment_read",
    "find_capability",
    "run_meta_skill",
    "run_meta_pipeline",
    "list_mes_tables",
    "describe_mes_table",
    "search_mes_dictionary",
    "run_readonly_sql",
    "validate_mes_sql",
    "analyze_csv_pareto",
    "compare_csv_groups",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
