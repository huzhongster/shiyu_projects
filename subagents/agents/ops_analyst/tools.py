# -*- coding: utf-8 -*-
"""工具白名单：生产运营分析员只允许使用这些工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "plan_achievement_board",
    "downtime_pareto",
    "improvement_advice",
    "oee_readiness",
    "oee_loss_tree",
    "oee_downtime_summary",
    "quality_ops_overview",
    "data_source_status",
    "run_readonly_sql",
    "describe_mes_table",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
