# -*- coding: utf-8 -*-
"""SQL 工具：只在单条只读 SELECT 的边界内工作。"""
from __future__ import annotations

from subagents.core.sql_guard import (
    build_select,
    run_readonly_sql as _run,
    run_sql_to_csv as _csv,
    validate_sql,
)
from subagents.core.tooling import tool


@tool
def run_readonly_sql(sql: str, max_rows: int = 200) -> str:
    """Execute one read-only SQL Server SELECT/CTE after a strict guard. Returns a Markdown result or an actionable refusal. Never use it for DML or DDL."""
    return _run(sql, max_rows=max_rows)


@tool
def run_sql_to_csv(sql: str, filename: str = "", max_rows: int = 20000) -> str:
    """Execute one read-only SQL Server SELECT/CTE and export the full result set to a CSV file under tmp/. Returns the absolute CSV path, the column list and which columns are numeric, so the result can be fed to analyze_csv_cpk / compare_csv_groups. Use this whenever a capability/statistics question needs raw rows instead of a Markdown preview."""
    return _csv(sql, filename=filename, max_rows=max_rows)


@tool
def validate_mes_sql(sql: str) -> str:
    """Statically validate a SQL statement against the read-only guard and real table names before execution."""
    result = validate_sql(sql)
    lines = ["通过" if result.ok else "未通过"]
    if result.errors:
        lines.append("错误：\n- " + "\n- ".join(result.errors))
    if result.warnings:
        lines.append("提示：\n- " + "\n- ".join(result.warnings))
    return "\n".join(lines)


@tool
def build_mes_select(
    table: str,
    columns: str = "",
    where: str = "",
    order_by: str = "",
    top: int = 100,
) -> str:
    """Build a SQL Server SELECT using only real columns. Pass columns as comma-separated names, or leave empty to select all non-audit columns."""
    selected = [c.strip() for c in columns.split(",") if c.strip()] or None
    try:
        return build_select(table, selected, where, order_by, top)
    except Exception as exc:
        return f"生成 SQL 失败：{exc}"


SQL_TOOLS = [run_readonly_sql, run_sql_to_csv, validate_mes_sql, build_mes_select]
