# -*- coding: utf-8 -*-
"""工具白名单：MES CRUD 脚手架生成器只允许使用这些领域工具。"""
from subagents.tools import TOOL_REGISTRY

TOOL_NAMES = (
    "describe_mes_table",
    "generate_entity_model",
    "generate_repository_sql",
    "generate_form_schema",
)

TOOLS = tuple(TOOL_REGISTRY[name] for name in TOOL_NAMES)

__all__ = ["TOOL_NAMES", "TOOLS"]
