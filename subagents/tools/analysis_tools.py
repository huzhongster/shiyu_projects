# -*- coding: utf-8 -*-
"""离线分析工具：CSV 输入，纯标准库输出。"""
from __future__ import annotations

from subagents.core import analysis
from subagents.core.tooling import tool


@tool
def analyze_csv_cpk(
    csv_path: str,
    value_column: str,
    lsl: float | None = None,
    usl: float | None = None,
    group_column: str = "",
    min_n: int = 30,
) -> str:
    """Compute Cp/Cpk, descriptive statistics and a histogram from a CSV column. Supply at least one specification limit; without limits only distribution is valid. Set group_column to compute one Cpk per group (e.g. one tightening point per row) and get a worst-first table instead of a single index."""
    try:
        return analysis.cpk_report(
            csv_path, value_column, lsl, usl, group_column=group_column, min_n=min_n
        )
    except Exception as exc:
        return f"CPK 分析失败：{exc}"


@tool
def summarize_csv(csv_path: str, columns: str = "") -> str:
    """Summarize row count, non-null count, distinct count and numeric statistics for a CSV."""
    try:
        selected = [c.strip() for c in columns.split(",") if c.strip()] or None
        return analysis.summarize(csv_path, selected)
    except Exception as exc:
        return f"CSV 概览失败：{exc}"


@tool
def analyze_csv_pareto(csv_path: str, category_column: str, value_column: str = "", top: int = 15) -> str:
    """Build a Pareto ranking from a CSV. Leave value_column empty to count rows; otherwise sum that numeric column."""
    try:
        return analysis.pareto(csv_path, category_column, value_column or None, top)
    except Exception as exc:
        return f"Pareto 分析失败：{exc}"


@tool
def compare_csv_groups(csv_path: str, group_column: str, value_column: str, top: int = 20) -> str:
    """Compare numeric values across groups with count, mean, standard deviation, min and max."""
    try:
        return analysis.compare_groups(csv_path, group_column, value_column, top)
    except Exception as exc:
        return f"分组比较失败：{exc}"


@tool
def analyze_csv_trend(csv_path: str, time_column: str, value_column: str, bucket: str = "day") -> str:
    """Aggregate a numeric CSV column by day or month, returning count, mean, min and max."""
    try:
        return analysis.trend(csv_path, time_column, value_column, bucket)
    except Exception as exc:
        return f"趋势分析失败：{exc}"


ANALYSIS_TOOLS = [
    analyze_csv_cpk,
    summarize_csv,
    analyze_csv_pareto,
    compare_csv_groups,
    analyze_csv_trend,
]
