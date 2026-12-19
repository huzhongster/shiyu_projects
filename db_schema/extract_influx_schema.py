#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""extract_influx_schema.py — 生成 InfluxDB schema JSON（一次性引导脚本）

数据源（三层合并，优先级从高到低）：
  1. mqtt_project 各消费者的 *_influxdb_schema.md —— 人读字段字典（含义/示例/范围）
  2. skills/_shared/*_topology.json —— 字段语义（semantics/storage_class/unit/aggregation）
     + 工位清单 + MQTT topic + 上下游
  3. 消费者源码中的 STATION_TAG_FIELDS / DEVICE_TAG_FIELDS —— tag 归属清单

产出：skills/influxdb-skill/schema/{seat_line,seat_rail,foam_line}.json
（scm_events 无 topology，手工定义在 SCM_EVENTS_SEED 后由本脚本合并写出）

用法：
  python db_schema/extract_influx_schema.py \
      --topology-dir skills/_shared \
      --md-dir /root/projects/shiyu_project/mqtt_project \
      --out skills/influxdb-skill/schema
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loader import clear_cache, load_all_influx_schemas  # noqa: E402

# ---------------------------------------------------------------------------
# 产线注册：schema 名 -> 提取参数
# ---------------------------------------------------------------------------

LINES = {
    "seat_line": {
        "topology": "seat_line_topology.json",
        "node_groups": ["stations", "auxiliary"],
        "md": [
            "consumer_yanfeng/seat_line_influxdb_schema.md",
        ],
        "common_tags": [
            "station_id", "station_name", "status", "equipment_id",
            "alarm_code", "operator_id", "product", "shift", "mqtt_topic",
        ],
        "measurement_id": "station_id",
        "bucket": "seat_line_data",
        "retention_days": 90,
        "default": True,
        "aliases": ["seat", "yanfeng", "焊装线"],
        "description": "汽车座椅焊装产线（延锋）：FS01~FS11 焊装工位 + A01~A03 辅助区",
    },
    "seat_rail": {
        "topology": "seat_rail_topology.json",
        "node_groups": ["stations", "auxiliary"],
        "md": [
            "consumer_seatrail/seat_rail_influxdb_schema.md",
        ],
        "common_tags": [
            "station_id", "station_name", "status", "equipment_id",
            "alarm_code", "operator_id", "product", "shift", "mqtt_topic",
        ],
        "measurement_id": "station_id",
        "bucket": "seat_rail_line_data",
        "retention_days": 90,
        "default": False,
        "aliases": ["seatrail", "滑轨线", "骨架线"],
        "description": "座椅滑轨/骨架装配产线：ST00~ST90 装配检测工位 + RA01 返修区",
    },
    "foam_line": {
        "topology": "foam_line_topology.json",
        "node_groups": ["stations", "equipment"],  # LOOP 在 stations，HK1/HK2 在 equipment
        "md": [
            "consumer_foam/foam_line_influxdb_schema.md",
        ],
        "common_tags": [
            "device_id", "device_name", "status", "alarm_code",
            "shift_no", "part_no", "ip_address", "mqtt_topic",
        ],
        "measurement_id": "device_id",
        "bucket": "foam_line_data",
        "retention_days": 90,
        "default": False,
        "aliases": ["foam", "发泡线"],
        "description": "延锋座椅发泡产线：HK1/HK2 高压发泡机 + LOOP 干部环形线",
    },
}

# 消费者源码中的 tag 清单（写入侧事实，作为 tag 归属校验基准）
CONSUMER_TAG_FIELDS = {
    "seat_line": {
        "_common": ["station_id", "station_name", "status", "equipment_id",
                    "alarm_code", "operator_id", "product", "shift"],
        "FS01": ["output_to", "input_from"],
        "FS02": ["output_to", "input_from", "product"],
        "FS03": ["input_from", "output_to_ok", "output_to_ng",
                 "inspection_result", "defect_type", "defect_severity"],
        "FS04": ["input_from", "output_to", "part_type"],
        "FS05": ["input_from", "output_to", "product"],
        "FS06": ["equipment_id", "output_to", "product"],
        "FS07": ["equipment_id", "output_to", "product"],
        "FS08": ["input_from", "output_to"],
        "FS09": ["equipment_id", "input_from", "output_to_ok",
                 "output_to_ng", "inspection_result", "max_deviation_point"],
        "FS10": ["equipment_id", "input_from", "output_to_ok",
                 "output_to_ng", "inspection_result", "defect_type"],
        "FS11": ["equipment_id", "input_from", "output_to", "product",
                 "serial_number", "part_number", "shift"],
        "A01": ["output_to", "product"],
        "A02": ["input_from", "output_to", "defect_type",
                "received_from_station", "rework_status"],
        "A03": ["supply_to"],
    },
    "seat_rail": {
        "_common": ["station_id", "station_name", "status", "equipment_id",
                    "alarm_code", "operator_id", "product", "shift"],
        "ST00": ["input_from", "output_to", "product"],
        "ST10": ["equipment_id", "input_from", "output_to", "product"],
        "ST20": ["equipment_id", "input_from", "output_to", "product"],
        "ST30": ["equipment_id", "input_from", "output_to", "product"],
        "ST40": ["equipment_id", "input_from", "output_to", "product"],
        "ST50": ["equipment_id", "input_from", "output_to_ok",
                 "output_to_ng", "inspection_result"],
        "ST60": ["equipment_id", "input_from", "output_to_ok",
                 "output_to_ng", "inspection_result"],
        "ST70": ["equipment_id", "input_from", "output_to_ok",
                 "output_to_ng", "inspection_result"],
        "ST80": ["equipment_id", "input_from", "output_to_ok",
                 "output_to_ng", "inspection_result"],
        "ST90": ["equipment_id", "input_from", "output_to", "product",
                 "serial_number", "part_number", "shift"],
    },
    "foam_line": {
        "_common": ["device_id", "device_name", "status", "alarm_code",
                    "shift_no", "part_no", "ip_address"],
        "HK1": [],
        "HK2": [],
        "LOOP": ["run_indicator"],
    },
}

# scm_events：无 topology，按 consumer_scm 语义手工种子
SCM_EVENTS_SEED: Dict[str, Any] = {
    "line": "scm_events",
    "bucket": "scm_events",
    "retention_days": 90,
    "default": False,
    "aliases": ["scm", "供应链"],
    "description": "供应链事件流：measurement=事件域（purchase/inventory/logistics/quality…）",
    "measurement_model": "measurement = domain（供应链事件域），时间戳取 payload ts",
    "measurement_prefix": None,
    "takt_time_s": None,
    "common_tags": [
        {"name": "domain", "type": "string", "meaning": "供应链事件域（measurement 同名）"},
        {"name": "event_type", "type": "string", "meaning": "事件类型"},
        {"name": "event_key", "type": "string", "meaning": "事件主键（单号/物料号等）"},
        {"name": "mqtt_topic", "type": "string", "meaning": "消息来源 MQTT 主题"},
    ],
    "common_fields": [
        {"name": "ts", "type": "float", "unit": "s", "semantics": "instant",
         "aggregation": "last", "meaning": "事件时间戳（Unix 秒，同时作为点时间）"},
    ],
    "field_semantics": {},
    "measurements": {
        "purchase": {
            "name": "采购事件域",
            "mqtt_topic": "scm/purchase/#",
            "tags": [],
            "fields": [
                {"name": "payload", "type": "string", "semantics": "instant",
                 "aggregation": "last", "meaning": "事件原始 JSON（扁平化后逐键写入）"},
            ],
        },
        "inventory": {
            "name": "库存事件域",
            "mqtt_topic": "scm/inventory/#",
            "tags": [],
            "fields": [
                {"name": "payload", "type": "string", "semantics": "instant",
                 "aggregation": "last", "meaning": "事件原始 JSON（扁平化后逐键写入）"},
            ],
        },
        "logistics": {
            "name": "物流事件域",
            "mqtt_topic": "scm/logistics/#",
            "tags": [],
            "fields": [
                {"name": "payload", "type": "string", "semantics": "instant",
                 "aggregation": "last", "meaning": "事件原始 JSON（扁平化后逐键写入）"},
            ],
        },
        "quality": {
            "name": "质量事件域",
            "mqtt_topic": "scm/quality/#",
            "tags": [],
            "fields": [
                {"name": "payload", "type": "string", "semantics": "instant",
                 "aggregation": "last", "meaning": "事件原始 JSON（扁平化后逐键写入）"},
            ],
        },
    },
}


# ---------------------------------------------------------------------------
# Markdown 字段字典解析
# ---------------------------------------------------------------------------

def parse_schema_md(path: Path) -> Dict[str, Dict[str, Dict[str, str]]]:
    """解析 *_influxdb_schema.md，返回 {measurement: {field: {col: val}}}。

    识别结构：## N. <ID> — 标题 节内 `### Tag 字段` / `### Field 字段` 的
    Markdown 表格（列头：字段名/类型/含义/示例值 或 取值范围）。
    """
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    result: Dict[str, Dict[str, Dict[str, str]]] = {}
    # 章节切分：## 数字. 开头
    sections = re.split(r"\n(?=## )", text)
    for sec in sections:
        m = re.match(r"##\s+\d+\.\s+(\S+)", sec)
        if not m:
            continue
        sec_id = m.group(1)
        # 通用字段章节特殊：字段归属所有 measurement，key 用 "_common"
        key = "_common" if "通用字段" in sec.split("\n", 1)[0] else sec_id
        fields: Dict[str, Dict[str, str]] = result.setdefault(key, {})
        # 表格行：| `name` | Type | 含义 | ... |
        for row in re.finditer(
            r"^\|\s*`([^`]+)`\s*\|([^|]*)\|([^|]*)\|([^|]*)\|?\s*$", sec, re.M
        ):
            name, ftype, meaning, sample = (g.strip() for g in row.groups())
            for expanded in _expand_slash(name):
                fields[expanded] = {
                    "type": ftype,
                    "meaning": meaning,
                    "sample": sample,
                }
    return result


def _expand_slash(name: str) -> List[str]:
    """展开斜杠记法（成对字段，字母基座相同）：
      `iso1/iso2_X`                  -> iso1_X, iso2_X
      `pour_pressure_iso1/iso2_bar`  -> pour_pressure_iso1_bar, pour_pressure_iso2_bar
    第二个 token 的字母部分与 base 尾部同源，仅取其编号重组。
    """
    m = re.match(
        r"^(?P<base>[A-Za-z_]*[A-Za-z])(?P<lo>\d+)/(?P<tok2>[A-Za-z]+\d+)(?P<suf>_.+)$",
        name,
    )
    if not m:
        return [name]
    base, lo, suf = m.group("base"), m.group("lo"), m.group("suf")
    hi = re.search(r"(\d+)$", m.group("tok2")).group(1)
    return [f"{base}{lo}{suf}", f"{base}{hi}{suf}"]


def md_value(fields: Dict[str, Dict[str, str]], name: str, col: str) -> Optional[str]:
    """从 md 解析结果取字段属性，容忍展开记号（mold01~40_ → mold01_ / mold40_）。"""
    if name in fields:
        return fields[name].get(col) or None
    # 展开记号：poly1~4_set_flow_kg_min
    m = re.match(r"^([A-Za-z]+)(\d+)~(\d+)(_.*)$", name)
    if m:
        prefix, lo, hi, suffix = m.groups()
        first = f"{prefix}{lo}{suffix}"
        if first in fields:
            return fields[first].get(col) or None
    return None


# ---------------------------------------------------------------------------
# 单产线 schema 组装
# ---------------------------------------------------------------------------

def build_line_schema(line: str, cfg: Dict[str, Any],
                      topology_dir: Path, md_dir: Path) -> Dict[str, Any]:
    topo = json.loads((topology_dir / cfg["topology"]).read_text(encoding="utf-8"))
    meta = topo.get("_meta", {})

    # md 字段字典（可能多份，逐个合并）
    md_fields: Dict[str, Dict[str, Dict[str, str]]] = {}
    for rel in cfg["md"]:
        for k, v in parse_schema_md(md_dir / rel).items():
            md_fields.setdefault(k, {}).update(v)

    semantics: Dict[str, Dict[str, Any]] = \
        (topo.get("field_semantics") or {}).get("fields", {})
    station_fields: Dict[str, List[str]] = topo.get("station_fields", {})
    tag_defs = CONSUMER_TAG_FIELDS[line]

    # 上下游（process_flow 边）
    upstream: Dict[str, List[str]] = {}
    downstream: Dict[str, List[str]] = {}
    for e in (topo.get("edges", {}) or {}).get("process_flow", []):
        downstream.setdefault(e["from"], []).append(e["to"])
        upstream.setdefault(e["to"], []).append(e["from"])

    # 节点表：按配置的节点组（stations/auxiliary/equipment…）提取全部带 measurement 的节点
    node_groups: List[tuple] = [
        (g, topo.get("nodes", {}).get(g, {})) for g in cfg.get("node_groups", ["stations"])
    ]

    measurements: Dict[str, Dict[str, Any]] = {}
    # 通用字段（timestamp/datetime/sequence 等）：提升到 schema 级 common_fields
    common_md = md_fields.get("_common", {})
    common_field_names: set = set()
    common_fields: List[Dict[str, Any]] = []
    for fname, info in common_md.items():
        if "tag" in (info.get("type") or "").lower():
            continue
        if semantics.get(fname, {}).get("storage_class") == "tag":
            continue
        common_field_names.add(fname)
        common_fields.append(_mk_field(fname, "field", semantics, common_md, {}))

    for _group, nodes in node_groups:
        for mid, node in nodes.items():
            # 只收录显式声明了 measurement 的节点（POUR1/WAX1 等挂载设备无独立数据流）
            if not node.get("measurement"):
                continue
            measurement = node["measurement"]
            md_m = md_fields.get(mid, md_fields.get(measurement, {}))

            # tags：common + 工位特有（来自消费者清单，权威）
            tags: List[Dict[str, Any]] = []
            seen: set = set()
            for t in cfg["common_tags"] + tag_defs.get(mid, []):
                if t in seen:
                    continue
                seen.add(t)
                tags.append(_mk_field(t, "tag", semantics, common_md, md_m))

            # fields：topology key_fields（权威）+ md 中该 measurement 独有 field
            # 跳过规则：已在消费者 tag 清单（seen）或 schema 级通用字段
            # 注意：不参考 md 的 Tag 标注（可能过时），tag 归属以消费者清单为唯一权威
            fields: List[Dict[str, Any]] = []
            fseen: set = set()
            for fname in station_fields.get(mid, {}).get("key_fields", []):
                if fname in seen or fname in common_field_names:
                    continue
                fseen.add(fname)
                fields.append(_mk_field(fname, "field", semantics, common_md, md_m))
            for fname, _info in md_m.items():
                if fname in fseen or fname in seen or fname in common_field_names:
                    continue
                ftype = (_info.get("type") or "").lower()
                if "tag" in ftype:
                    continue
                if semantics.get(fname, {}).get("storage_class") == "tag":
                    continue
                fseen.add(fname)
                fields.append(_mk_field(fname, "field", semantics, common_md, md_m))

            measurements[measurement] = {
                "name": node.get("name", mid),
                "type": node.get("type") or node.get("category"),
                "mqtt_topic": node.get("mqtt_topic"),
                "upstream": upstream.get(mid, []),
                "downstream": downstream.get(mid, []),
                "tags": tags,
                "fields": fields,
            }

    # 输出 field_semantics（收敛自 topology，供运行时快速查询）
    return {
        "line": line,
        "bucket": cfg["bucket"],
        "aliases": cfg["aliases"],
        "default": cfg["default"],
        "retention_days": cfg["retention_days"],
        "description": cfg["description"],
        "measurement_model": "measurement = 工位/设备 ID（拓扑节点 normalize 后直通）",
        "measurement_prefix": meta.get("measurement_prefix"),
        "takt_time_s": meta.get("takt_time_s"),
        "common_tags": [],
        "common_fields": common_fields,
        "field_semantics": {k: dict(v) for k, v in semantics.items()},
        "measurements": measurements,
        "_meta": {
            "description": "InfluxDB schema 真相源：tags/fields 语义、单位、聚合方式。"
                           "由 extract_influx_schema.py 生成基线，人工可增补 meaning。",
            "generated_from": [
                f"skills/_shared/{cfg['topology']}",
                *[f"mqtt_project/{rel}" for rel in cfg["md"]],
            ],
        },
    }


def _mk_field(name: str, storage_class: str,
              semantics: Dict[str, Dict[str, Any]],
              common_md: Dict[str, Dict[str, str]],
              md_m: Dict[str, Dict[str, str]]) -> Dict[str, Any]:
    """组装单个字段定义：语义（topology）+ 含义/示例。"""
    sem = semantics.get(name, {})
    md_src = md_m if name in md_m else common_md
    out: Dict[str, Any] = {
        "name": name,
        "storage_class": storage_class,
    }
    if sem:
        out["semantics"] = sem.get("semantics", "instant")
        out["aggregation"] = sem.get("aggregation", "last")
        if sem.get("unit"):
            out["unit"] = sem["unit"]
        if sem.get("note"):
            out["note"] = sem["note"]
    else:
        out["semantics"] = "instant"
        out["aggregation"] = "last"
    # 类型：优先 md（Tag/Field(float)/Field(str)），其次 unit 推断
    md_type = md_value(md_src, name, "type") if md_src else None
    if md_type:
        out["type"] = _norm_type(md_type)
    elif storage_class == "tag":
        out["type"] = "string"
    else:
        out["type"] = _infer_type(sem.get("unit"), name)
    meaning = md_value(md_src, name, "meaning") if md_src else None
    if meaning:
        out["meaning"] = meaning
    sample = md_value(md_src, name, "sample") if md_src else None
    if sample:
        out["example"] = sample
    # 展开记号（mold01~40_actual_temp_c）：标注展开语义，避免 LLM 直接照抄进 Flux
    if "~" in name:
        m = re.match(r"^([A-Za-z_]+)(\d+)~(\d+)(_.*)?$", name)
        if m:
            prefix, lo, hi, suffix = m.group(1), m.group(2), m.group(3), m.group(4) or ""
            out["expands_to"] = (
                f"{prefix}{lo}…{prefix}{hi}{suffix}（共 {int(hi) - int(lo) + 1} 个字段）"
            )
    return out


def _norm_type(md_type: str) -> str:
    t = md_type.strip().lower()
    if "tag" in t:
        return "string"
    if "float" in t:
        return "float"
    if "str" in t:
        return "string"
    if "int" in t:
        return "int"
    if "bool" in t:
        return "bool"
    return "string"


def _infer_type(unit: Optional[str], name: str) -> str:
    if unit == "bool":
        return "bool"
    if unit in ("string", "enum", "code"):
        return "string"
    if name in ("serial_number", "part_number", "production_date", "datetime"):
        return "string"
    return "float"


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="生成 InfluxDB schema JSON")
    ap.add_argument("--topology-dir", default="skills/_shared")
    ap.add_argument("--md-dir", default="/root/projects/shiyu_project/mqtt_project")
    ap.add_argument("--out", default="skills/influxdb-skill/schema")
    ap.add_argument("--line", choices=list(LINES.keys()), help="只处理指定产线")
    args = ap.parse_args()

    topology_dir, md_dir, out_dir = (Path(p) for p in
                                     (args.topology_dir, args.md_dir, args.out))
    out_dir.mkdir(parents=True, exist_ok=True)

    targets = {args.line: LINES[args.line]} if args.line else LINES
    for line, cfg in targets.items():
        schema = build_line_schema(line, cfg, topology_dir, md_dir)
        _write(out_dir / f"{line}.json", schema)
        print(f"[OK] {line}: bucket={schema['bucket']} "
              f"measurements={len(schema['measurements'])}")

    _write(out_dir / "scm_events.json", SCM_EVENTS_SEED)
    print(f"[OK] scm_events: bucket={SCM_EVENTS_SEED['bucket']} "
          f"measurements={len(SCM_EVENTS_SEED['measurements'])}（种子）")

    clear_cache()
    return 0


def _write(path: Path, data: Dict[str, Any]) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    raise SystemExit(main())
