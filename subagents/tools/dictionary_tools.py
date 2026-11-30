# -*- coding: utf-8 -*-
"""字典类工具：所有子代理共享的事实查询入口。"""
from __future__ import annotations

from subagents.core import dictionary
from subagents.core.tooling import tool


@tool
def search_mes_dictionary(keyword: str) -> str:
    """Search the MES data dictionary by table name, table comment, column name or column comment. Use this before guessing any table or field."""
    try:
        return dictionary.search(keyword)
    except Exception as exc:
        return f"检索失败：{exc}"


@tool
def describe_mes_table(table: str) -> str:
    """Describe one real MES table: columns, SQL types, nullability, primary key, soft-delete column and comments."""
    try:
        return dictionary.describe(table)
    except Exception as exc:
        return f"取表结构失败：{exc}"


@tool
def find_mes_relationships(table: str) -> str:
    """Infer candidate parent/child relationships for a table from shared business columns. These are not physical foreign keys."""
    try:
        return dictionary.relations(table)
    except Exception as exc:
        return f"关系推断失败：{exc}"


@tool
def assess_mes_column_impact(table: str, column: str) -> str:
    """Assess which tables share a column and what must be checked before changing or dropping it."""
    try:
        return dictionary.field_impact(table, column)
    except Exception as exc:
        return f"影响面分析失败：{exc}"


@tool
def list_mes_tables(prefix: str = "") -> str:
    """List real MES tables and comments, optionally filtered by a table-name prefix such as Pack_ or Module_."""
    try:
        return dictionary.table_inventory(prefix or None)
    except Exception as exc:
        return f"列表失败：{exc}"


DICTIONARY_TOOLS = [
    search_mes_dictionary,
    describe_mes_table,
    find_mes_relationships,
    assess_mes_column_impact,
    list_mes_tables,
]
