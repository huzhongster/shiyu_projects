#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
时间窗口计算工具
================
提供标准化时间窗口计算，用于设备查询时的 start/end 参数生成。

设计约束：
  - 默认 24 小时窗口（从当前时间向前追溯）
  - 支持 InfluxDB range 格式（如 "-24h"）和 ISO 8601 格式
  - 保留未来扩展（如班次窗口、自定义日历）
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple


def get_default_window() -> Tuple[str, str]:
    """获取默认 24 小时查询窗口。

    Returns:
        (start, end) 元组，均为 ISO 8601 UTC 格式。
    """
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=24)
    return (
        start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def get_window(
    hours: Optional[int] = None,
    minutes: Optional[int] = None,
    days: Optional[int] = None,
) -> Tuple[str, str]:
    """获取自定义时间窗口。

    Args:
        hours: 回溯小时数
        minutes: 回溯分钟数
        days: 回溯天数

    Returns:
        (start_iso, end_iso)
    """
    now = datetime.now(timezone.utc)
    delta = timedelta(
        hours=hours or 0,
        minutes=minutes or 0,
        days=days or 0,
    )
    if delta.total_seconds() == 0:
        delta = timedelta(hours=24)  # 默认 24 小时

    start = now - delta
    return (
        start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def to_influx_range(start: str, end: Optional[str] = None) -> str:
    """生成 InfluxDB range() 的 start/stop 参数。

    Args:
        start: 起始时间（ISO 8601 或 InfluxDB 相对时间如 "-24h"）
        end: 结束时间（None = now）

    Returns:
        可直接嵌入 Flux 查询的 range 参数字符串。
    """
    if end:
        return f'start: {start}, stop: {end}'
    return f"start: {start}"


def format_window_display(start: str, end: str) -> str:
    """将时间窗口格式化为用户可读文本。"""
    try:
        s = datetime.fromisoformat(start.replace("Z", "+00:00"))
        e = datetime.fromisoformat(end.replace("Z", "+00:00"))
        duration = e - s
        hours = duration.total_seconds() / 3600
        return f"{start} ~ {end} (跨度 {hours:.1f} 小时)"
    except Exception:
        return f"{start} ~ {end}"


# ── 简易测试 ──
if __name__ == "__main__":
    print("默认 24h 窗口:", get_default_window())
    print("6h 窗口:", get_window(hours=6))
    print("30min 窗口:", get_window(minutes=30))
    print("3d 窗口:", get_window(days=3))
    print()
    print("显示格式:")
    s, e = get_default_window()
    print(" ", format_window_display(s, e))
