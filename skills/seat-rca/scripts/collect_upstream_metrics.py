#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
上游指标收集器 (RCA 数据采集层)
================================
根据拓扑关系自动收集目标工位及其上游所有工位的时序数据，
为根因分析提供完整数据上下文。

流程：
  1. 通过 seat_topology 获取目标工位的所有上游工位
  2. 对每个上游工位，查询 InfluxDB 中的关键字段
  3. 同时查询当前工位自身的数据
  4. 返回结构化数据集
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional

# 路径设置
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SKILL_DIR = os.path.dirname(_THIS_DIR)              # seat-rca/
_SKILLS_DIR = os.path.dirname(_SKILL_DIR)             # skills/
_SHARED_DIR = os.path.join(_SKILLS_DIR, "_shared")    # skills/_shared/
_DEVICE_QUERY_DIR = os.path.join(_SKILLS_DIR, "seat-device-query", "scripts")

for p in [_SHARED_DIR, _DEVICE_QUERY_DIR]:
    if p not in sys.path:
        sys.path.insert(0, p)

from seat_topology import SeatTopology  # noqa: E402
from seat_device_query import SeatDeviceQuery  # noqa: E402
from time_window import get_default_window, format_window_display  # noqa: E402


class UpstreamMetricsCollector:
    """上游指标收集器。

    负责收集目标工位及其上游链路中所有设备在时间窗口内的数据。
    """

    def __init__(self, bucket: str = "seat_line_data"):
        self._topo = SeatTopology()
        self._query = SeatDeviceQuery(bucket=bucket)

    def collect(
        self,
        device_id: str,
        start: Optional[str] = None,
        end: Optional[str] = None,
        upstream_depth: int = -1,
        include_aux: bool = True,
        include_defect_sources: bool = True,
    ) -> Dict[str, Any]:
        """收集目标工位及其上游的完整数据。

        Args:
            device_id: 目标工位 ID（如 FS07）
            start: 起始时间（None=24h前）
            end: 结束时间（None=now）
            upstream_depth: 上游追溯深度（-1=全部上游）
            include_aux: 是否包含辅助区（A01/A03 等物料来源）
            include_defect_sources: 是否包含返修来源（A02）

        Returns:
            {
                "target": {
                    "device_id": "FS07",
                    "device_name": "...",
                    "topology": {...}
                },
                "time_window": {"start": "...", "end": "...", "display": "..."},
                "upstream_chain": ["FS06", "FS05", ...],
                "devices_data": {
                    "FS07": [...records...],
                    "FS06": [...records...],
                    ...
                },
                "errors": [...],
            }
        """
        if start is None or end is None:
            start, end = get_default_window()

        nid = self._topo.normalize_device_id(device_id)

        # 获取上游链路
        if self._topo.is_equipment(nid):
            # 设备 → 先查所在工位
            stations = self._topo.get_station_for_eq(nid)
            if not stations:
                raise ValueError(f"设备 {nid} 未安装在任何工位")
            primary_station = stations[0]
            upstream_chain = self._topo.get_all_upstream_chain(
                primary_station, include_aux=include_aux
            )
            all_devices = [primary_station] + upstream_chain
        else:
            upstream_chain = self._topo.get_all_upstream_chain(
                nid, include_aux=include_aux
            )
            all_devices = [nid] + upstream_chain

        # 添加返修来源
        if include_defect_sources:
            rework_sources = self._topo.get_rework_sources(nid)
            for rs in rework_sources:
                if rs not in all_devices:
                    all_devices.append(rs)

        # 收集每个设备的数据
        devices_data: Dict[str, Any] = {}
        errors: List[str] = []

        for did in all_devices:
            try:
                key_fields = self._topo.get_station_key_fields(did)
                records = self._query.query_device_timerange(
                    did, start, end, fields=key_fields if key_fields else None
                )
                devices_data[did] = records
            except Exception as e:
                errors.append(f"{did}: {e}")
                devices_data[did] = []

        return {
            "target": {
                "device_id": nid,
                "device_name": self._topo.get_name(nid),
                "topology": self._topo.summary(nid),
            },
            "time_window": {
                "start": start,
                "end": end,
                "display": format_window_display(start, end),
            },
            "upstream_chain": upstream_chain,
            "all_devices_queried": all_devices,
            "devices_data": devices_data,
            "errors": errors,
        }

    def collect_summary(
        self, device_id: str, start: Optional[str] = None, end: Optional[str] = None
    ) -> Dict[str, Any]:
        """收集上游设备的统计摘要（而非原始数据）。

        对每个设备取其聚合值，适合快速概览。
        """
        if start is None or end is None:
            start, end = get_default_window()

        nid = self._topo.normalize_device_id(device_id)

        # 上游
        if self._topo.is_equipment(nid):
            stations = self._topo.get_station_for_eq(nid)
            primary = stations[0] if stations else nid
        else:
            primary = nid

        upstream_chain = self._topo.get_all_upstream_chain(primary, include_aux=True)
        all_devices = [primary] + upstream_chain

        summaries = {}
        for did in all_devices:
            try:
                key_fields = self._topo.get_station_key_fields(did)
                if not key_fields:
                    key_fields = None

                # 窗口聚合：按 30min 取均值
                records = self._query.query_device_aggregate(
                    did, start, end, window="30m", fn="mean", fields=key_fields
                )

                # 按字段汇总均值
                field_summary: Dict[str, Dict] = {}
                for r in records:
                    field = r.get("_field", "")
                    val = r.get("_value")
                    if field not in field_summary:
                        field_summary[field] = {"values": [], "mean": None, "min": None, "max": None}
                    if isinstance(val, (int, float)):
                        field_summary[field]["values"].append(val)

                for field, stats in field_summary.items():
                    vals = stats["values"]
                    if vals:
                        stats["mean"] = round(sum(vals) / len(vals), 2)
                        stats["min"] = round(min(vals), 2)
                        stats["max"] = round(max(vals), 2)
                        stats["count"] = len(vals)
                    del stats["values"]

                summaries[did] = {
                    "name": self._topo.get_name(did),
                    "fields": field_summary,
                    "record_count": len(records),
                }
            except Exception as e:
                summaries[did] = {"name": self._topo.get_name(did), "error": str(e)}

        return {
            "target": {"device_id": nid, "device_name": self._topo.get_name(nid)},
            "time_window": format_window_display(start, end),
            "upstream_chain": upstream_chain,
            "summaries": summaries,
        }


# ── CLI ──
if __name__ == "__main__":
    import argparse
    import json as _json

    parser = argparse.ArgumentParser(description="上游指标收集器")
    parser.add_argument("device_id", help="目标设备/工位 ID")
    parser.add_argument("--start", default=None, help="起始时间")
    parser.add_argument("--end", default=None, help="结束时间")
    parser.add_argument("--depth", type=int, default=-1, help="上游追溯深度")
    parser.add_argument("--summary", action="store_true", help="仅输出统计摘要")
    parser.add_argument("--json", action="store_true", help="JSON 输出")

    args = parser.parse_args()
    collector = UpstreamMetricsCollector()

    if args.summary:
        result = collector.collect_summary(args.device_id, args.start, args.end)
    else:
        result = collector.collect(args.device_id, args.start, args.end, args.depth)

    if args.json:
        print(_json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"\n📊 上游数据收集: {result['target']['device_id']} ({result['target']['device_name']})")
        print(f"   时间窗口: {result['time_window'].get('display', str(result['time_window']))}")
        print(f"   上游链路: {' ← '.join(reversed(result['upstream_chain']))}")
        print(f"   查询设备数: {len(result.get('all_devices_queried', result.get('summaries', {})))}")
        if result.get("errors"):
            print(f"   ⚠️ 错误: {result['errors']}")

        if "summaries" in result:
            for did, info in result["summaries"].items():
                print(f"\n  [{did}] {info.get('name', did)}")
                if "error" in info:
                    print(f"    ❌ {info['error']}")
                elif "fields" in info:
                    for field, stats in info["fields"].items():
                        print(f"    {field:25s} mean={stats.get('mean'):>10} min={stats.get('min'):>10} max={stats.get('max'):>10}")
