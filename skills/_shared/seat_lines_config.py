#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
座椅产线配置注册表（L0 共享层）
================================
统一维护「产线名 → InfluxDB bucket + 拓扑 JSON 文件」的映射，
供 seat_line_routes / threshold_routes / 各 skill 脚本引用，
避免多处硬编码导致遗漏。

使用方式：
    from seat_lines_config import LINE_CONFIG, resolve_line

    cfg = LINE_CONFIG["seat_rail"]
    # cfg = {"bucket": "seat_rail_line_data", "topology_path": "...", "description": "..."}

    bucket, topo_path = resolve_line("seat_rail")
    # → ("seat_rail_line_data", "/abs/path/seat_rail_topology.json")

    resolve_line("unknown")   # → 抛出 KeyError（路由层转 400）
"""

from __future__ import annotations

import os
import sys
from typing import Dict

# 本文件所在目录（skills/_shared/）
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
# db_schema 已迁至项目顶层（P1-5）：不再依赖调用方注入 skills/_shared
_PROJECT_ROOT = os.path.dirname(os.path.dirname(_THIS_DIR))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

# bucket / 描述来自 schema 真相源（skills/influxdb-skill/schema/*.json），
# 拓扑文件仍在本地目录。修改产线定义 → 改 schema JSON，不成本文件。
from db_schema import (  # noqa: E402
    default_bucket,
    get_line_bucket,
    list_lines,
    load_influx_schema,
)

# 默认产线（向后兼容：不带 line 参数时行为与历史版本完全一致）
DEFAULT_LINE = "seat_line"
DEFAULT_BUCKET = default_bucket()

# 事件流域（scm_events）不是物理产线，不进 LINE_CONFIG
_NON_BUSINESS_LINES = {"scm_events"}


def _business_lines():
    """业务产线清单 = schema 真相源里的全部产线 − 事件流域。

    新业务线只要把 {line}.json 放进 skills/influxdb-skill/schema/，
    这里就会自动注册（onboard_line.py 一键接入后无需改任何代码）。
    """
    try:
        return sorted(
            n for n in list_lines() if n not in _NON_BUSINESS_LINES
        )
    except Exception:  # noqa: BLE001 — schema 目录不可用时退回存量清单
        return ["seat_line", "seat_rail", "foam_line"]


def _line_cfg(name: str) -> Dict[str, str]:
    schema = load_influx_schema(name)
    return {
        "bucket": get_line_bucket(name),
        "topology_path": os.path.join(_THIS_DIR, f"{name}_topology.json"),
        "description": schema.get("description", ""),
    }


# ── 产线注册表（动态：随 schema JSON 自动扩展）──
LINE_CONFIG: Dict[str, Dict[str, str]] = {
    name: _line_cfg(name) for name in _business_lines()
}


def resolve_line(line: str) -> Dict[str, str]:
    """解析产线名 → 配置字典（bucket / topology_path / description）。

    Raises:
        KeyError: 未知产线名（附带可用列表提示）。
    """
    if line not in LINE_CONFIG:
        raise KeyError(
            f"未知产线: '{line}'，可选: {sorted(LINE_CONFIG)}"
        )
    return LINE_CONFIG[line]
