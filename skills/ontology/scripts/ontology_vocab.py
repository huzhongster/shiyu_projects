# -*- coding: utf-8 -*-
"""座椅产线本体词汇表（vocabulary）。

定义命名空间、类、对象属性，作为 build_ontology.py / ontology_graph.py
共享的唯一语义来源。所有 RDF 三元组的 predicate 均从本模块取值。

命名空间:
    seat:   http://shiyu.local/seat-line/   本体词汇（类/属性）
    seatid: http://shiyu.local/seat-line/id/ 实体实例（FS01、EQ01...）

用法:
    from ontology_vocab import SEAT, SEATID, CLASSES, PROPERTIES
"""

from rdflib import Namespace, URIRef

# ── 命名空间 ──
SEAT = Namespace("http://shiyu.local/seat-line/")
SEATID = Namespace("http://shiyu.local/seat-line/id/")

# ── 类 ──
CLASSES = {
    "station": SEAT.Station,            # 工艺工位 FS01-FS11
    "auxiliary": SEAT.Auxiliary,        # 辅助区 A01-A03
    "equipment": SEAT.Equipment,        # 设备 EQ01-EQ05
    "material": SEAT.Material,          # 物料 M01-M06
    "product": SEAT.Product,            # 半成品/成品 P01-P04
    "defect": SEAT.Defect,              # 不良类型 ERR01-ERR03
    "measurement": SEAT.MeasurementProperty,  # 测量字段语义
}

# ── 对象属性 ──
PROPERTIES = {
    # 工艺流（Transitive: processFlowTo+ 传递闭包可达）
    "process_flow": SEAT.processFlowTo,
    # 设备安装关系: 设备 → 工位
    "installed_at": SEAT.installedAt,
    # 物料供给: 辅助区 → 工位
    "supplies": SEAT.supplies,
    # 物料投入: 物料 → 工位
    "material_input": SEAT.materialInput,
    # 产出: 工位 → 产品
    "produces": SEAT.produces,
    # 不良输送: 工位 → 返修区
    "defect_flow": SEAT.defectFlowTo,
    # 不良类型: 工位 → 不良
    "defect_produces": SEAT.defectProduces,
    # 返修回流: 返修区 → 工位
    "rework_return": SEAT.reworkReturn,
    # 字段: 工位 → 测量属性（多值）
    "has_field": SEAT.hasField,
    # 节拍: 工位 → 节拍时间（数据属性，用 XSD 字面量）
    "takt_time": SEAT.taktTime,
}

# ── 数据属性（字段语义，挂载在 MeasurementProperty 上） ──
FIELD_PROPS = {
    "semantics": SEAT.fieldSemantics,        # cumulative / instant / per_cycle / per_day
    "storage_class": SEAT.fieldStorageClass, # field / tag
    "unit": SEAT.fieldUnit,
    "aggregation": SEAT.fieldAggregation,
}

# ── 关系类型标签（前端图谱着色 / 图数据导出） ──
EDGE_LABELS = {
    "process_flow": "工艺流转",
    "installed_at": "搭载设备",
    "supplies": "供给物料",
    "material_input": "投入工位",
    "produces": "产出",
    "defect_flow": "检出不良输送至",
    "defect_produces": "产生不良品类型",
    "rework_return": "返修合格后回流至",
    "has_field": "监测字段",
}

# ── 辅助函数 ──
def node_uri(nid: str) -> URIRef:
    """实体实例 URI: seatid:FS02。"""
    return SEATID[nid]


def property_uri(key: str) -> URIRef:
    """按 JSON 边类型名取对象属性 URI。"""
    if key not in PROPERTIES:
        raise KeyError(f"未知关系类型: {key}，可选: {sorted(PROPERTIES)}")
    return PROPERTIES[key]


if __name__ == "__main__":
    print("SEAT ns:", SEAT)
    print("classes:", sorted(CLASSES))
    print("properties:", sorted(PROPERTIES))
    print("node_uri('FS02'):", node_uri("FS02"))
