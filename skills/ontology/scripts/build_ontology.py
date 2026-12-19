# -*- coding: utf-8 -*-
"""从 seat_line_topology.json 生成座椅产线本体 RDF 图（单一事实源）。

职责:
  1. 读取 skills/_shared/seat_line_topology.json
  2. 生成 rdflib.Graph（实体实例 + 关系三元组 + 字段语义）
  3. 序列化为 JSON-LD（seat_line_ontology.jsonld）
  4. --validate 模式: SHACL-lite 完整性校验（进程退出码非 0 表示失败）

用法:
  python build_ontology.py                 # 生成 JSON-LD + 打印统计
  python build_ontology.py --validate      # 生成 + 完整性校验
  python build_ontology.py --out /tmp/x.jsonld
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

from rdflib import Graph, Literal, RDF, XSD
from rdflib.namespace import OWL

# 依赖路径注入（保持与 skills 其他脚本一致）
_SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_SCRIPTS_DIR))

from ontology_vocab import (  # noqa: E402
    CLASSES,
    FIELD_PROPS,
    PROPERTIES,
    SEAT,
    SEATID,
    node_uri,
    property_uri,
)

# ── 路径 ──
_SHARED_DIR = _SCRIPTS_DIR.parent.parent / "_shared"
_TOPOLOGY_JSON_PATH = _SHARED_DIR / "seat_line_topology.json"
_DEFAULT_OUT = _SCRIPTS_DIR.parent / "seat_line_ontology.jsonld"


def load_topology() -> Dict[str, Any]:
    with open(_TOPOLOGY_JSON_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _to_int(v: Any) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


# ────────────────────────────────────────────────────────────────
# 图构建
# ────────────────────────────────────────────────────────────────
def build_graph(topo: Dict[str, Any]) -> Graph:
    g = Graph()
    g.bind("seat", SEAT)
    g.bind("seatid", SEATID)
    g.bind("owl", OWL)

    # 1) 声明 TransitiveProperty（传递闭包推理所需）
    g.add((SEAT.processFlowTo, RDF.type, OWL.TransitiveProperty))

    # 2) 节点实例
    nodes = topo.get("nodes", {})
    cat_map = {
        "stations": "station",
        "auxiliary": "auxiliary",
        "equipment": "equipment",
        "materials": "material",
        "products": "product",
        "errors": "defect",
    }
    for json_cat, cls_key in cat_map.items():
        for nid, info in nodes.get(json_cat, {}).items():
            uri = node_uri(nid)
            g.add((uri, RDF.type, CLASSES[cls_key]))
            g.add((uri, SEAT.hasName, Literal(info.get("name", nid), lang="zh")))
            ntype = info.get("type") or info.get("category")
            if ntype:
                g.add((uri, SEAT.nodeType, Literal(ntype)))

    # 3) 边关系
    edges = topo.get("edges", {})
    # process_flow: from → to
    for e in edges.get("process_flow", []):
        g.add((node_uri(e["from"]), PROPERTIES["process_flow"], node_uri(e["to"])))
    # equipment_mount: equipment → station
    for e in edges.get("equipment_mount", []):
        g.add((node_uri(e["equipment"]), PROPERTIES["installed_at"], node_uri(e["station"])))
    # material_supply: 辅助区 → 工位
    for e in edges.get("material_supply", []):
        g.add((node_uri(e["from"]), PROPERTIES["supplies"], node_uri(e["to"])))
    # material_input: 物料 → 工位
    for e in edges.get("material_input", []):
        g.add((node_uri(e["from"]), PROPERTIES["material_input"], node_uri(e["to"])))
    # production_output: 工位 → 产品
    for e in edges.get("production_output", []):
        g.add((node_uri(e["from"]), PROPERTIES["produces"], node_uri(e["to"])))
    # defect_flow: 工位 → 返修区
    for e in edges.get("defect_flow", []):
        g.add((node_uri(e["from"]), PROPERTIES["defect_flow"], node_uri(e["to"])))
    # defect_production: 工位 → 不良
    for e in edges.get("defect_production", []):
        g.add((node_uri(e["from"]), PROPERTIES["defect_produces"], node_uri(e["to"])))
    # rework_return: 返修区 → 工位
    for e in edges.get("rework_return", []):
        g.add((node_uri(e["from"]), PROPERTIES["rework_return"], node_uri(e["to"])))

    # 4) 节拍时间（工位 → taktTime, XSD float）
    takt = float(topo.get("_meta", {}).get("takt_time_s", 90.0))
    for nid in topo.get("valid_station_ids", []):
        g.add((node_uri(nid), PROPERTIES["takt_time"], Literal(takt, datatype=XSD.float)))

    # 5) 字段语义: 工位 → hasField → MeasurementProperty（含数据属性）
    semantics = topo.get("field_semantics", {})
    fields = semantics.get("fields", {})
    station_fields = topo.get("station_fields", {})
    for nid, info in station_fields.items():
        for field in info.get("key_fields", []):
            if field not in fields:
                continue
            prop_uri = SEATID[f"field.{field}"]
            g.add((node_uri(nid), PROPERTIES["has_field"], prop_uri))
            g.add((prop_uri, RDF.type, CLASSES["measurement"]))
            g.add((prop_uri, SEAT.hasName, Literal(field)))
            fd = fields[field]
            for key, pred in FIELD_PROPS.items():
                if key in fd:
                    g.add((prop_uri, pred, Literal(str(fd[key]))))
            # 产出标记: 该工位的累计产出字段
            if semantics.get("output_fields", {}).get(nid) == field:
                g.add((prop_uri, SEAT.isOutputField, Literal(True, datatype=XSD.boolean)))

    return g


# ────────────────────────────────────────────────────────────────
# SHACL-lite 校验
# ────────────────────────────────────────────────────────────────
def validate(topo: Dict[str, Any]) -> List[str]:
    """返回错误列表（空 = 通过）。"""
    errors: List[str] = []
    edges = topo.get("edges", {})

    # (a) FS01→FS11 单连通工艺链可达
    flow = {e["from"]: e["to"] for e in edges.get("process_flow", [])}
    seen: List[str] = []
    cur = "FS01"
    while cur in flow:
        if cur in seen:
            errors.append(f"工艺链出现环路: {' → '.join(seen + [cur])}")
            break
        seen.append(cur)
        cur = flow[cur]
    expected = [f"FS{i:02d}" for i in range(1, 12)]
    if seen + ([cur] if cur in flow else []) != expected and seen + [cur] != expected:
        errors.append(f"工艺链不完整: {seen + [cur]}，期望 {expected}")

    # (b) station_fields.key_fields 字段必须有 field_semantics 定义
    semantics = topo.get("field_semantics", {}).get("fields", {})
    for st, info in topo.get("station_fields", {}).items():
        for kf in info.get("key_fields", []):
            if kf not in semantics:
                errors.append(f"字段缺少语义定义: {st}.{kf}")

    # (c) valid_*_ids 与节点清单一致
    nodes = topo.get("nodes", {})
    json_ids = set()
    for cat_nodes in nodes.values():
        json_ids.update(cat_nodes.keys())
    valid_ids = set()
    for key in ("valid_station_ids", "valid_equipment_ids", "valid_material_ids",
                "valid_product_ids", "valid_error_ids"):
        valid_ids.update(topo.get(key, []))
    if json_ids != valid_ids:
        errors.append(f"节点清单与 valid_*_ids 不一致: json 独有={json_ids - valid_ids}, valid 独有={valid_ids - json_ids}")

    return errors


# ────────────────────────────────────────────────────────────────
# 统计
# ────────────────────────────────────────────────────────────────
def graph_stats(g: Graph) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    for cls_key, cls in CLASSES.items():
        counts[cls_key] = sum(1 for s, _, _ in g.triples((None, RDF.type, cls)))
    counts["total_triples"] = len(g)
    counts["total_entities"] = len(set(g.subjects(None, None)))
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="从 topology.json 生成座椅产线本体 RDF")
    parser.add_argument("--out", default=str(_DEFAULT_OUT), help="JSON-LD 输出路径")
    parser.add_argument("--validate", action="store_true", help="生成后执行 SHACL-lite 校验")
    args = parser.parse_args()

    topo = load_topology()
    g = build_graph(topo)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    g.serialize(destination=str(out_path), format="json-ld", indent=2)

    stats = graph_stats(g)
    print(f"✅ 本体生成: {out_path}")
    print(f"   实体总数={stats['total_entities']}  三元组={stats['total_triples']}")
    print(f"   工位={stats['station']} 辅助区={stats['auxiliary']} 设备={stats['equipment']} "
          f"物料={stats['material']} 产品={stats['product']} 不良={stats['defect']} "
          f"字段语义={stats['measurement']}")

    if args.validate:
        errors = validate(topo)
        if errors:
            print("\n❌ 校验失败:")
            for e in errors:
                print(f"   - {e}")
            return 1
        print("✅ SHACL-lite 校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
