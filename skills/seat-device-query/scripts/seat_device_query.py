#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
座椅产线设备时序数据查询客户端 (L1 数据层)
==========================================
封装 InfluxDB 查询逻辑，提供标准化的设备数据查询接口。

功能：
  - query_device_latest(device_id)         获取设备最新状态
  - query_device_timerange(device_id, start, end)  获取时间范围内的数据
  - query_device_aggregate(device_id, start, end, window)  窗口聚合
  - query_material_stock(aux_id)           获取物料库存状态
  - format_for_display(records, device_name)  格式化查询结果为可读文本

依赖：
  - ../_shared/seat_topology.py   拓扑工具（获取 device_name、key_fields）
  - influxdb-skill/scripts/influx_client.py  InfluxDB 连接
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# 项目路径
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SKILL_DIR = os.path.dirname(_THIS_DIR)            # seat-device-query/
_SKILLS_DIR = os.path.dirname(_SKILL_DIR)           # skills/
_SHARED_DIR = os.path.join(_SKILLS_DIR, "_shared")   # skills/_shared/
_PROJECT_ROOT = os.path.dirname(_SKILLS_DIR)          # deepagent_plc/
_INFLUX_SCRIPTS = os.path.join(_PROJECT_ROOT, "skills", "influxdb-skill", "scripts")

# 添加依赖路径
for p in [_SHARED_DIR, _PROJECT_ROOT, _INFLUX_SCRIPTS]:
    if p not in sys.path:
        sys.path.insert(0, p)

from seat_topology import SeatTopology  # noqa: E402
from db_schema import default_bucket  # noqa: E402
from influx_client import get_client, INFLUXDB_ORG, INFLUXDB_BUCKET  # noqa: E402

# ── 默认配置 ──
# 默认 bucket 来自 schema 真相源（可用 SEAT_BUCKET 环境变量覆盖）
DEFAULT_BUCKET = os.getenv("SEAT_BUCKET") or default_bucket()
DEFAULT_ORG = os.getenv("INFLUXDB_ORG", "shiyu")


def _norm_time(value: Optional[str], default: str = "-24h") -> Optional[str]:
    """归一化时间参数：空字符串 / 纯空白 → None（end）或默认值（start）。

    前端常以 `start=&end=` 传空字符串，FastAPI 的 Query 默认值对
    显式空串不生效，导致拼出 `range(start: )` 的非法 Flux（InfluxDB 400）。
    同时将 `YYYY-MM-DD HH:MM:SS`（前端常见格式，空格在 URL 中编码为 +）
    转换为 Flux 严格要求的 ISO8601 时间字面量 `YYYY-MM-DDTHH:MM:SSZ`。
    """
    if value is None:
        return None
    s = value.strip()
    if not s:
        return default
    # 处理前端 `YYYY-MM-DD HH:MM:SS` / `YYYY-MM-DD HH:MM` 格式（含 URL 解码后的 +）
    if " " in s or "+" in s:
        t = s.replace("+", " ").strip()
        # 只转换纯日期时间格式，避免误伤 -1h / -24h 等相对时间
        if re.match(r"^\d{4}-\d{2}-\d{2}(\s+\d{2}:\d{2}(:\d{2})?)?$", t):
            s = t.replace(" ", "T")
            if "T" in s and not s.endswith("Z"):
                s += "Z"
    return s


def _stop_clause(end: Optional[str]) -> str:
    """构造 range() 的 stop 子句。

    end 为 None / 空串 / "now"（不区分大小写）时省略 stop 子句——
    Flux 中 range() 默认 stop=now()；若直接拼 `stop: now`，
    Flux 会把函数对象 now（类型 () => time）传给 range，
    报错 "value is not a time, got () => time"（InfluxDB 400）。
    """
    end = _norm_time(end, default=None)
    if end and end.lower() != "now":
        return f", stop: {end}"
    return ""


class SeatDeviceQuery:
    """座椅产线设备时序数据查询器。

    Args:
        bucket: InfluxDB bucket 名（默认 seat_line_data，可用 SEAT_BUCKET 环境变量覆盖）。
        org: InfluxDB organization。
        topo: 可选 SeatTopology 实例；不传时加载默认产线拓扑。
              查询前会对 device_id 做拓扑合法性校验（normalize_device_id），
              因此查询新产线（如 seat_rail_line_data）时必须传入对应产线拓扑。
    """

    def __init__(
        self,
        bucket: str = DEFAULT_BUCKET,
        org: str = DEFAULT_ORG,
        topo: Optional[SeatTopology] = None,
    ):
        self.bucket = bucket
        self.org = org
        self._topo = topo if topo is not None else SeatTopology()
        self._client = None

    @property
    def client(self):
        if self._client is None:
            self._client = get_client()
        return self._client

    # ------------------------------------------------------------------
    # 核心查询方法
    # ------------------------------------------------------------------
    def query_device_latest(
        self, device_id: str, lookback: str = "5m"
    ) -> List[Dict[str, Any]]:
        """获取设备最新一条数据。

        Args:
            device_id: 设备/工位 ID（如 FS02、EQ01、A01）
            lookback: 回溯窗口（默认 5 分钟）

        Returns:
            [{_time, _measurement, _field, _value, station_id, ...}, ...]
        """
        nid = self._topo.normalize_device_id(device_id)
        measurement = self._get_measurement(nid)

        query = f"""
from(bucket: "{self.bucket}")
  |> range(start: -{lookback})
  |> filter(fn: (r) => r._measurement == "{measurement}")
  |> last()
"""
        return self._execute(query)

    def query_device_timerange(
        self,
        device_id: str,
        start: str,
        end: Optional[str] = None,
        fields: Optional[List[str]] = None,
        limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        """按时间范围查询设备数据。

        Args:
            device_id: 设备/工位 ID
            start: 起始时间（InfluxDB 格式，如 "-24h", "2026-07-31T00:00:00Z"）
            end: 结束时间（None=now）
            fields: 限定返回字段（None=全部）
            limit: 最大记录数

        Returns:
            [{_time, _field, _value, ...}, ...]
        """
        nid = self._topo.normalize_device_id(device_id)
        measurement = self._get_measurement(nid)
        # 空字符串归一化：start=""→-24h, end=""→None（前端常传空串）
        start = _norm_time(start, default="-24h") or "-24h"
        end = _norm_time(end, default=None)
        stop_clause = _stop_clause(end)

        # 字段过滤
        field_filter = ""
        if fields:
            field_conditions = " or ".join(
                f'r._field == "{f}"' for f in fields
            )
            field_filter = f"  |> filter(fn: (r) => {field_conditions})\n"

        query = f"""
from(bucket: "{self.bucket}")
  |> range(start: {start}{stop_clause})
  |> filter(fn: (r) => r._measurement == "{measurement}")
{field_filter}  |> limit(n: {limit})
"""
        return self._execute(query)

    def query_device_aggregate(
        self,
        device_id: str,
        start: str,
        end: Optional[str] = None,
        window: str = "5m",
        fn: str = "mean",
        fields: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """窗口聚合查询。

        Args:
            device_id: 设备/工位 ID
            start/end: 时间范围
            window: 聚合窗口（如 "5m", "1h"）
            fn: 聚合函数（mean/sum/min/max/count/last）
            fields: 限定字段

        Returns:
            [{_time, _field, _value, _measurement, ...}, ...]
        """
        nid = self._topo.normalize_device_id(device_id)
        measurement = self._get_measurement(nid)
        # 空字符串归一化：start=""→-24h, end=""→None（前端常传空串）
        start = _norm_time(start, default="-24h") or "-24h"
        end = _norm_time(end, default=None)
        stop_clause = _stop_clause(end)

        field_filter = ""
        if fields:
            field_conditions = " or ".join(
                f'r._field == "{f}"' for f in fields
            )
            field_filter = f"  |> filter(fn: (r) => {field_conditions})\n"

        query = f"""
from(bucket: "{self.bucket}")
  |> range(start: {start}{stop_clause})
  |> filter(fn: (r) => r._measurement == "{measurement}")
{field_filter}  |> aggregateWindow(every: {window}, fn: {fn}, createEmpty: false)
"""
        return self._execute(query)

    def query_material_stock(self, aux_id: str = "A03") -> Dict[str, Any]:
        """查询物料库存当前状态。

        Args:
            aux_id: 辅助区 ID（默认 A03 原料料架仓储区）

        Returns:
            {material_id: stock_level, ...}
        """
        records = self.query_device_latest(aux_id, lookback="10m")
        stock = {}
        for r in records:
            field = r.get("_field", "")
            if "_stock" in field:
                stock[field] = r.get("_value")
        return stock

    def query_station_summary(
        self, device_id: str, lookback: str = "1h"
    ) -> Dict[str, Any]:
        """获取工位综合摘要（最新值 + 统计）。

        Returns:
            {
                "device_id": "FS02",
                "device_name": "坐垫机器人焊接工作站",
                "latest": {...},       # 最新各字段值
                "count_1h": N,         # 1小时内数据点数量
                "topology": {...}      # 拓扑信息
            }
        """
        records = self.query_device_timerange(device_id, f"-{lookback}")
        latest = {}
        fields_seen = set()
        for r in sorted(records, key=lambda x: str(x.get("_time", "")), reverse=True):
            field = r.get("_field", "")
            if field not in fields_seen:
                latest[field] = r.get("_value")
                fields_seen.add(field)

        return {
            "device_id": self._topo.normalize_device_id(device_id),
            "device_name": self._topo.get_name(device_id),
            "latest": latest,
            "count_1h": len(records),
            "topology": self._topo.summary(device_id),
        }

    # ------------------------------------------------------------------
    # 查询多个设备（用于 RCA 上游数据收集）
    # ------------------------------------------------------------------
    def query_multi_devices(
        self,
        device_ids: List[str],
        start: str,
        end: Optional[str] = None,
        fields: Optional[List[str]] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """批量查询多个设备。

        Returns:
            {device_id: [records], ...}
        """
        result = {}
        for did in device_ids:
            try:
                result[did] = self.query_device_timerange(did, start, end, fields)
            except Exception as e:
                result[did] = {"error": str(e)}
        return result

    # ------------------------------------------------------------------
    # 格式化输出
    # ------------------------------------------------------------------
    def format_for_display(
        self,
        records: List[Dict[str, Any]],
        device_id: str,
        max_lines: int = 40,
    ) -> str:
        """将查询结果格式化为可读文本。"""
        device_name = self._topo.get_name(device_id)
        lines = [
            f"📊 设备: {device_id} ({device_name})",
            f"   记录数: {len(records)}",
            "-" * 60,
        ]

        # 按字段分组展示
        by_field: Dict[str, List] = {}
        for r in records:
            field = r.get("_field", "unknown")
            by_field.setdefault(field, []).append(r)

        for field, field_records in sorted(by_field.items()):
            if len(lines) >= max_lines:
                lines.append(f"... 更多字段已省略 ({len(by_field) - len(lines)} 个)")
                break
            values = [r.get("_value") for r in field_records[:10]]
            latest = values[0] if values else None
            avg = sum(v for v in values if isinstance(v, (int, float))) / max(
                sum(1 for v in values if isinstance(v, (int, float))), 1
            )
            lines.append(f"  {field:25s} | 最新={latest}, 平均≈{avg:.2f}")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------
    def _get_measurement(self, device_id: str) -> str:
        """获取设备对应的 InfluxDB measurement 名称。"""
        # 工位/辅助区直接存储在对应 measurement 中
        return device_id

    def _execute(self, query: str) -> List[Dict[str, Any]]:
        """执行 Flux 查询并返回 list-of-dict。

        异常时返回包含错误标记的列表，而非静默吞掉异常。
        调用方可通过检查 'error' 键来判断查询是否成功。
        """
        try:
            query_api = self.client.query_api()
        except Exception as e:
            return [{"error": f"InfluxDB 连接失败: {e}"}]

        records = []
        try:
            for table in query_api.query(query, org=self.org):
                for rec in table.records:
                    row = dict(rec.values)
                    records.append(row)
        except Exception as e:
            return [{"error": f"查询执行失败: {e}", "query": query[:200]}]
        return records


# ── CLI ──
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="座椅产线设备时序数据查询")
    parser.add_argument("device_id", help="设备/工位 ID（如 FS02, EQ01, A03）")
    parser.add_argument("--start", default="-24h", help="起始时间（默认 -24h）")
    parser.add_argument("--end", default=None, help="结束时间（默认 now）")
    parser.add_argument("--fields", nargs="*", help="限定查询字段")
    parser.add_argument("--window", default=None, help="聚合窗口（如 5m, 1h）")
    parser.add_argument("--fn", default="mean", help="聚合函数（mean/sum/max/min）")
    parser.add_argument("--latest", action="store_true", help="仅查询最新值")
    parser.add_argument("--summary", action="store_true", help="显示设备综合摘要")
    parser.add_argument("--stock", action="store_true", help="查询物料库存（仅 A03）")
    parser.add_argument("--bucket", default=DEFAULT_BUCKET)
    parser.add_argument(
        "--topo",
        default=None,
        help="拓扑 JSON 路径（默认 seat_line_topology.json；查第二排骨架线用 seat_rail_topology.json）",
    )

    args = parser.parse_args()
    sq = SeatDeviceQuery(
        bucket=args.bucket,
        topo=SeatTopology(topology_path=args.topo) if args.topo else None,
    )

    if args.stock:
        stock = sq.query_material_stock(args.device_id)
        print(f"📦 {args.device_id} 物料库存:")
        for k, v in sorted(stock.items()):
            print(f"  {k}: {v}")
    elif args.summary:
        summary = sq.query_station_summary(args.device_id)
        import json as _json

        print(_json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    elif args.latest:
        records = sq.query_device_latest(args.device_id)
        print(sq.format_for_display(records, args.device_id))
    elif args.window:
        records = sq.query_device_aggregate(
            args.device_id, args.start, args.end, args.window, args.fn, args.fields
        )
        print(f"聚合结果: {len(records)} 条")
        for r in records[:20]:
            print(f"  {r.get('_time')} | {r.get('_field')} = {r.get('_value')}")
    else:
        records = sq.query_device_timerange(
            args.device_id, args.start, args.end, args.fields
        )
        print(sq.format_for_display(records, args.device_id))
