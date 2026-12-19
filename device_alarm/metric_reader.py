# -*- coding: utf-8 -*-
"""
设备指标阈值告警 — 时序取值 (L1)
==================================
复用 skills/seat-device-query/scripts/seat_device_query.py 的
SeatDeviceQuery 从 InfluxDB 读取指标当前值。

查询约定：
  - agg_fn=last → query_device_latest（回溯 window_sec 秒内最新值）
  - agg_fn=mean/max/min → query_device_aggregate（同窗口聚合）
  - SeatDeviceQuery 出错时返回 [{"error": ...}] 记录，此处转 RuntimeError，
    由调度器计入该规则的 error_count（单规则错误不拖垮整轮）。

性能约定：
  - fetch_device_fields 按 (device_id, agg_fn, window_sec) 分组后一次查询
    多个字段，供调度器合并轮询使用。
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger("deepagent_plc.metric_reader")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 技能层依赖：统一经 core.skill_bridge（P1-5）
from core.skill_bridge import (  # noqa: E402
    DEFAULT_BUCKET,
    LINE_CONFIG,
    SeatDeviceQuery,
    SeatTopology,
)

_query_cache: Dict[str, SeatDeviceQuery] = {}


def _bucket_to_topology_path(bucket: str) -> str | None:
    """按 bucket 反查产线拓扑路径（无匹配产线时返回 None，使用默认拓扑）。"""
    for cfg in LINE_CONFIG.values():
        if cfg["bucket"] == bucket:
            return cfg["topology_path"]
    return None


def get_seat_query(bucket: str | None = None) -> SeatDeviceQuery:
    """获取指定 bucket 的 SeatDeviceQuery 实例（按 bucket 缓存，懒加载）。

    注意：SeatDeviceQuery 查询前会用对应产线拓扑校验 device_id，
    因此这里按 bucket 反查产线拓扑一起传入，避免新产线设备被默认
    拓扑（seat_line）校验拒绝。

    Args:
        bucket: InfluxDB bucket 名；None 时使用默认产线 bucket（seat_line_data）。
    """
    bucket = bucket or DEFAULT_BUCKET
    if bucket not in _query_cache:
        topo_path = _bucket_to_topology_path(bucket)
        topo = SeatTopology(topology_path=topo_path) if topo_path else None
        _query_cache[bucket] = SeatDeviceQuery(bucket=bucket, topo=topo)
    return _query_cache[bucket]


def _check_errors(records: List[Dict[str, Any]]) -> None:
    if records and isinstance(records[0], dict) and records[0].get("error"):
        raise RuntimeError(str(records[0]["error"]))


def fetch_metric_value(rule: Dict[str, Any]) -> Dict[str, Any]:
    """按单条规则取当前指标值。

    Returns:
        {"value": float, "time": str|None, "measurement": str}

    Raises:
        RuntimeError: InfluxDB 连接/查询失败
        ValueError:   字段缺失、非数值或设备 ID 非法
    """
    device_id = rule["device_id"]
    field = rule["metric_field"]
    agg_fn = rule.get("agg_fn", "last")
    window_sec = max(int(rule.get("window_sec", 300) or 300), 30)
    bucket = rule.get("bucket") or DEFAULT_BUCKET

    query = get_seat_query(bucket)
    lookback = f"{window_sec}s"
    if agg_fn == "last":
        records = query.query_device_latest(device_id, lookback=lookback)
    else:
        records = query.query_device_aggregate(
            device_id,
            start=f"-{lookback}",
            window=f"{window_sec}s",
            fn=agg_fn,
            fields=[field],
        )
    _check_errors(records)

    for r in records:
        if r.get("_field") == field:
            v = r.get("_value")
            if isinstance(v, (int, float)):
                return {
                    "value": float(v),
                    "time": r.get("_time"),
                    "measurement": r.get("_measurement", device_id),
                }
            raise ValueError(f"字段 {field} 值为非数值: {v!r}")
    raise ValueError(f"设备 {device_id} 在窗口 {lookback} 内无字段 {field} 的数据")


def fetch_device_fields(
    device_id: str,
    fields: List[str],
    agg_fn: str = "last",
    window_sec: int = 300,
    bucket: str | None = None,
) -> Dict[str, float]:
    """一次查询取某设备多个字段的当前值（调度器按组合并调用）。

    Args:
        device_id: 设备/工位 ID
        fields: 要取的字段列表
        agg_fn: last / mean / max / min / count / sum
        window_sec: 回溯窗口秒数
        bucket: InfluxDB bucket 名；None 时使用默认产线 bucket（seat_line_data）。

    Returns:
        {field: value}，缺失字段不包含在结果中。

    Raises:
        RuntimeError: InfluxDB 连接/查询失败
        ValueError:   设备 ID 非法
    """
    fields = [f for f in fields if f]
    if not fields:
        return {}
    window_sec = max(int(window_sec or 300), 30)
    query = get_seat_query(bucket)
    lookback = f"{window_sec}s"

    if agg_fn == "last":
        records = query.query_device_latest(device_id, lookback=lookback)
    else:
        records = query.query_device_aggregate(
            device_id,
            start=f"-{lookback}",
            window=f"{window_sec}s",
            fn=agg_fn,
            fields=fields,
        )
    _check_errors(records)

    out: Dict[str, float] = {}
    for r in records:
        f = r.get("_field")
        v = r.get("_value")
        if f in fields and isinstance(v, (int, float)):
            out[f] = float(v)
    return out
