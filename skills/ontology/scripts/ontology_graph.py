# -*- coding: utf-8 -*-
"""座椅产线本体图查询层（L2 语义层）。

基于 build_ontology.py 生成的 rdflib.Graph，提供:

  - query_sparql(q)               SELECT-only SPARQL 查询（安全护栏）
  - impact_propagation(dev, lb)   设备故障影响传播（下游链 + 预估产能损失）
  - field_semantics(field)        字段语义字典查询
  - station_output_field(station) 工位累计产出字段（供 seat_stats 集成）
  - graph_stats()                 图统计（/graph 端点）

影响传播逻辑:
  设备(EQxx) → installedAt 工位 → processFlowTo+ 传递闭包下游
  downtime_min = 窗口内非 RUNNING 记录占比 × 窗口分钟数
  lost_output_est = downtime_min / takt_min（标记 est=true，仅为估算）
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# ── 路径注入 ──
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SKILL_DIR = os.path.dirname(_THIS_DIR)                 # skills/ontology/
_SKILLS_DIR = os.path.dirname(_SKILL_DIR)                # skills/
_SHARED_DIR = os.path.join(_SKILLS_DIR, "_shared")
_PROJECT_ROOT = os.path.dirname(_SKILLS_DIR)
_QUERY_SCRIPTS = os.path.join(_SKILLS_DIR, "seat-device-query", "scripts")
_INFLUX_SCRIPTS = os.path.join(_SKILLS_DIR, "influxdb-skill", "scripts")

for p in [_THIS_DIR, _SHARED_DIR, _QUERY_SCRIPTS, _INFLUX_SCRIPTS, _PROJECT_ROOT]:
    if p not in sys.path:
        sys.path.insert(0, p)

from rdflib import Graph, Literal, URIRef  # noqa: E402
from rdflib.namespace import RDF  # noqa: E402

from build_ontology import build_graph, graph_stats as _build_stats, load_topology  # noqa: E402
from ontology_vocab import (  # noqa: E402
    CLASSES,
    PROPERTIES,
    SEAT,
    SEATID,
    node_uri,
)
from seat_topology import SeatTopology  # noqa: E402
from seat_device_query import SeatDeviceQuery  # noqa: E402

# ── 护栏 ──
_DEFAULT_LIMIT = 100
_MAX_LIMIT = 500
_SPARQL_BLOCK_RE = re.compile(
    r"\b(insert|delete|drop|clear|load|copy|move|create|construct|describe|ask|update)\b",
    re.IGNORECASE,
)
_SPARQL_UPDATE_RE = re.compile(r"\b(insert data|delete data|with\b|using\b)", re.IGNORECASE)


def _lookback_minutes(lookback: str) -> float:
    """把 '-1h'/'30m'/'1d' 换算为分钟。"""
    s = str(lookback).strip().lstrip("-")
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(s|m|h|d)?$", s, re.IGNORECASE)
    if not m:
        return 60.0
    val = float(m.group(1))
    unit = (m.group(2) or "h").lower()
    return {"s": val / 60.0, "m": val, "h": val * 60, "d": val * 1440}[unit]


def _records_ok(records: List[Dict[str, Any]]) -> bool:
    return not (records and any("error" in r for r in records))


class OntologyGraph:
    """本体图单例：惰性加载 rdflib.Graph + SeatTopology + SeatDeviceQuery。"""

    def __init__(self):
        self._graph: Optional[Graph] = None
        self._topo = SeatTopology()
        self._query = SeatDeviceQuery()
        self._topology_data = None
        self._built_at = None

    # ── 图加载 ──
    @property
    def graph(self) -> Graph:
        if self._graph is None:
            self._topology_data = load_topology()
            self._graph = build_graph(self._topology_data)
            self._built_at = datetime.now(timezone.utc).isoformat()
        return self._graph

    @property
    def topo_data(self) -> Dict[str, Any]:
        self.graph  # 触发加载
        return self._topology_data

    # ------------------------------------------------------------------
    # 1) SPARQL 查询（SELECT-only + limit 护栏）
    # ------------------------------------------------------------------
    def query_sparql(self, q: str, limit: int = _DEFAULT_LIMIT) -> Dict[str, Any]:
        q = (q or "").strip()
        if not q:
            return {"error": "SPARQL 查询为空"}
        q = q.rstrip(";").strip()
        # 护栏：仅允许 SELECT 查询
        if _SPARQL_UPDATE_RE.search(q):
            return {"error": "仅允许 SELECT 查询（禁止 update/insert/delete）"}
        # 主动注入 LIMIT（若用户未提供）
        if not re.search(r"\blimit\b\s+\d+", q, re.IGNORECASE):
            safe_limit = min(int(limit), _MAX_LIMIT)
            q = f"{q} LIMIT {safe_limit}"

        try:
            res = self.graph.query(q)
        except Exception as e:
            return {"error": f"SPARQL 执行失败: {e}", "query": q[:200]}

        rows = []
        for row in res:
            row_dict = {}
            for var in res.vars:
                val = row[var]
                if isinstance(val, URIRef):
                    row_dict[str(var)] = {"type": "uri", "value": str(val)}
                elif isinstance(val, Literal):
                    row_dict[str(var)] = {
                        "type": "literal",
                        "value": str(val),
                        "lang": val.language,
                        "datatype": str(val.datatype) if val.datatype else None,
                    }
                elif val is None:
                    row_dict[str(var)] = None
                else:
                    row_dict[str(var)] = {"type": "uri", "value": str(val)}
            rows.append(row_dict)
            if len(rows) >= _MAX_LIMIT:
                break
        return {"vars": [str(v) for v in res.vars], "rows": rows, "count": len(rows)}

    # ------------------------------------------------------------------
    # 2) 影响传播
    # ------------------------------------------------------------------
    def impact_propagation(self, device_id: str, lookback: str = "1h") -> Dict[str, Any]:
        nid = self._topo.normalize_device_id(device_id)
        if not nid:
            return {"error": f"未知设备: {device_id}"}
        window_min = _lookback_minutes(lookback)
        takt_s = float(self.topo_data.get("_meta", {}).get("takt_time_s", 90.0))
        takt_min = takt_s / 60.0

        # (a) 设备 → 工位（installedAt）；工位则直接用自身
        affected: List[str] = []
        if nid.upper().startswith("EQ"):
            sts = self._topo.get_station_for_eq(nid)
            affected = sts or []
            source = {"type": "equipment", "device": nid, "stations": affected}
        else:
            affected = [nid]
            source = {"type": "station", "device": nid, "stations": affected}

        if not affected:
            return {"error": f"{nid} 未关联任何工位", "source": source}

        # (b) 各工位停机时长估算（status/alarm_code 为 Tag 列）
        station_downtime: Dict[str, Dict[str, Any]] = {}
        for st in affected:
            records = self._query.query_device_timerange(
                st, f"-{lookback}", None, fields=None, limit=50000
            )
            if not _records_ok(records):
                station_downtime[st] = {"downtime_min": None, "note": "查询失败"}
                continue
            total = 0
            down = 0
            for r in records:
                status_val = r.get("status")
                alarm_val = r.get("alarm_code")
                if status_val is not None:
                    total += 1
                    if str(status_val).strip().upper() != "RUNNING":
                        down += 1
                elif alarm_val is not None:
                    total += 1
                    if int(float(alarm_val)) != 0:
                        down += 1
            if total == 0:
                station_downtime[st] = {"downtime_min": 0.0, "note": "窗口内无记录"}
            else:
                station_downtime[st] = {
                    "downtime_min": round(down / total * window_min, 2),
                    "sample_count": total,
                }

        # (c) 下游链（processFlowTo+ 传递闭包 + 深度，BFS 实现等价）
        downstream: List[Dict[str, Any]] = []
        frontier = list(affected)
        visited = set(affected)
        depth = 0
        while frontier and depth < 20:
            nxt = []
            for cur in frontier:
                for _, _, to in self.graph.triples((node_uri(cur), PROPERTIES["process_flow"], None)):
                    tgt = str(to).replace(str(SEATID), "")
                    if tgt in visited:
                        continue
                    visited.add(tgt)
                    downstream.append({"station": tgt, "depth": depth + 1})
                    nxt.append(tgt)
            frontier = nxt
            depth += 1
        downstream.sort(key=lambda x: (x["depth"], x["station"]))

        # (d) 产能损失估算（总停机 × 节拍吞吐）
        total_downtime = sum(
            v["downtime_min"] for v in station_downtime.values()
            if v.get("downtime_min") is not None
        )
        lost_output_est = round(total_downtime / takt_min, 2) if takt_min > 0 else None

        return {
            "source": source,
            "lookback": lookback,
            "affected_stations": affected,
            "station_downtime_min": station_downtime,
            "downstream_chain": downstream,
            "affected_chain": affected + [d["station"] for d in downstream],
            "takt_time_s": takt_s,
            "lost_output_est": lost_output_est,  # 估算值，前端需标注 est
            "est": True,
        }

    # ------------------------------------------------------------------
    # 3) 字段语义
    # ------------------------------------------------------------------
    def field_semantics(self, field: str) -> Optional[Dict[str, Any]]:
        fields = self.topo_data.get("field_semantics", {}).get("fields", {})
        fd = fields.get(field)
        if fd is None:
            return None
        return {**fd, "field": field}

    def all_fields(self) -> List[Dict[str, Any]]:
        out = []
        for f in self.topo_data.get("field_semantics", {}).get("fields", {}):
            out.append(self.field_semantics(f))
        return out

    # ------------------------------------------------------------------
    # 4) 工位累计产出字段（供 seat_stats 集成；ok+ng 特殊场景在调用方处理）
    # ------------------------------------------------------------------
    def station_output_field(self, station: str) -> Optional[str]:
        nid = self._topo.normalize_device_id(station)
        if not nid:
            return None
        return self.topo_data.get("field_semantics", {}).get("output_fields", {}).get(nid)

    # ------------------------------------------------------------------
    # 5) 图统计 / 导出
    # ------------------------------------------------------------------
    def graph_stats(self) -> Dict[str, Any]:
        g = self.graph
        stats = _build_stats(g)
        stats["built_at"] = self._built_at
        stats["namespaces"] = {
            "seat": str(SEAT),
            "seatid": str(SEATID),
        }
        return stats

    def graph_jsonld(self) -> str:
        return self.graph.serialize(format="json-ld", indent=2)

    def graph_jsonld_dict(self) -> Dict[str, Any]:
        import json

        return json.loads(self.graph_jsonld())


# ── 模块级单例（懒加载） ──
_ontology: Optional[OntologyGraph] = None


def get_ontology() -> OntologyGraph:
    global _ontology
    if _ontology is None:
        _ontology = OntologyGraph()
    return _ontology


# ── CLI ──
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="本体图查询 CLI")
    parser.add_argument("--stats", action="store_true", help="图统计")
    parser.add_argument("--impact", default=None, metavar="DEVICE", help="影响传播（如 EQ01/FS02）")
    parser.add_argument("--lookback", default="1h", help="影响传播回溯窗口")
    parser.add_argument("--sparql", default=None, metavar="QUERY", help="SPARQL 查询")
    args = parser.parse_args()

    og = get_ontology()
    if args.stats:
        import json

        print(json.dumps(og.graph_stats(), ensure_ascii=False, indent=2))
    elif args.impact:
        import json

        print(json.dumps(og.impact_propagation(args.impact, args.lookback), ensure_ascii=False, indent=2))
    elif args.sparql:
        import json

        print(json.dumps(og.query_sparql(args.sparql), ensure_ascii=False, indent=2))
    else:
        parser.print_help()
