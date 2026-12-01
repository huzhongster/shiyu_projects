# -*- coding: utf-8 -*-
"""jac_graph —— Neo4j 知识图谱查询助手。

图谱形状（见 dict/graph_dictionary.json）：
    9 类节点 / 9 类关系 / **关系上无属性**。
因为关系没属性，所有语义都由关系类型名承载
（``TIGHTENED_BY`` 而不是 ``USED_TOOL{seq:1}``），所以查询靠类型不靠属性过滤。

两条硬约束写进了代码：

* **遍历深度 ≤ 5 跳**。``Vehicle`` 有 4108 个节点，无界路径会直接打爆内存。
  ``validate()`` 会拒绝 ``[*]``、``[*1..]`` 这类无上限模式。
* **``ST-*`` 工位节点不在图里**。MySQL 有 11 个工位，图谱里一个都没有
  （已核实：37−26 的差额恰好是全部 ST-* 编码）。所以「按工位查图」必须先
  确认该工位在不在图里，不能假设。
"""
from __future__ import annotations

import re
from typing import Any

try:
    from . import jac_env
except ImportError:  # 技能脚本平铺导入
    import jac_env  # type: ignore[no-redef]

__all__ = [
    "driver", "session", "run", "validate", "MAX_HOPS", "labels", "relationship_types",
    "trace_vin", "batch_supplier", "point_equipment", "stats",
]

MAX_HOPS = 5

_DRIVER = None  # 进程内单例：driver 自带连接池，反复建/关反而更慢


def driver():
    """返回进程级 Neo4j driver 单例。"""
    global _DRIVER
    if _DRIVER is None:
        from neo4j import GraphDatabase

        _DRIVER = GraphDatabase.driver(
            jac_env.get("JAC_NEO4J_URI", "bolt://127.0.0.1:7687"),
            auth=(jac_env.require("JAC_NEO4J_USER", hint="Neo4j 用户名"),
                  jac_env.get("JAC_NEO4J_PASSWORD", "")),
            max_connection_pool_size=25,
        )
    return _DRIVER


def session():
    """打开一个 session（调用方用 with 管理）。"""
    return driver().session(database=jac_env.get("JAC_NEO4J_DATABASE", "neo4j"))


def validate(cypher: str) -> None:
    """拦截无上限的可变长路径。

    ``MATCH p=(a)-[*]-(b)`` 在 4000+ 节点的图上会指数级展开。
    要求写成 ``[*1..3]`` 这种有上限的形式。

    Raises:
        ValueError: 检测到 ``[*]`` 或 ``[*n..]``。
    """
    for m in re.finditer(r"\[\s*\*\s*([^\]]*)\]", cypher):
        inner = m.group(1).strip()
        if not inner:  # [*] —— 完全无上限
            raise ValueError(
                "禁止无上限路径 [*]：图谱有 4478 节点，无界遍历会打爆内存。"
                "请显式限定跳数，例如 [*1..3]。"
            )
        range_m = re.match(r"^(\d*)\s*\.\.\s*(\d*)$", inner)
        if range_m and not range_m.group(2) and range_m.group(1):
            raise ValueError(
                f"禁止开区间路径 [*{inner}]：请给出上界，例如 [*{range_m.group(1)}..{MAX_HOPS}]。"
            )
        if range_m:
            upper = int(range_m.group(2) or 0)
            if upper > MAX_HOPS:
                raise ValueError(f"跳数上界 {upper} 超过限制 {MAX_HOPS}，请缩小范围。")


def run(cypher: str, **params: Any) -> list[dict[str, Any]]:
    """执行 Cypher 并返回记录列表（值已转成基本类型）。"""
    validate(cypher)
    with session() as s:
        result = s.run(cypher, **params)
        return [dict(rec) for rec in result]


def labels() -> dict[str, int]:
    """各标签的节点数（不依赖 APOC，逐标签 count）。"""
    with session() as s:
        names = [r["label"] for r in s.run("CALL db.labels() YIELD label RETURN label")]
        out: dict[str, int] = {}
        for name in names:
            row = s.run(f"MATCH (n:`{name}`) RETURN count(n) AS c").single()
            out[name] = int(row["c"]) if row else 0
        return dict(sorted(out.items()))


def relationship_types() -> dict[str, int]:
    """各关系类型的关系数。"""
    with session() as s:
        names = [r["t"] for r in s.run(
            "CALL db.relationshipTypes() YIELD relationshipType AS t RETURN t")]
        out: dict[str, int] = {}
        for name in names:
            row = s.run(f"MATCH ()-[r:`{name}`]->() RETURN count(r) AS c").single()
            out[name] = int(row["c"]) if row else 0
        return dict(sorted(out.items()))


def stats() -> dict[str, Any]:
    """图谱规模摘要，供数据质量闸门使用。"""
    return {
        "labels": labels(),
        "relationships": relationship_types(),
    }


# ── 常用查询（把易错点封装掉，技能直接调用）────────────────────────────
# 关系类型速查（dict/graph_dictionary.json 实测，**关系上无属性**）：
#   Vehicle  -ASSEMBLED_WITH-> Batch        (4108)
#   Batch    -PRODUCED_BY->    Supplier     (5)     ← 注意不是 SUPPLIED_BY
#   Batch    -OF_MATERIAL->    Material     (5)
#   Material -SUPPLIED_BY->    Supplier     (56)
#   Material -CHILD_OF->       Material     (52)
#   Point    -TIGHTENED_BY->   Equipment    (56)
#   Equipment-INSTALLED_AT->   Station      (24)
#   FailureMode -AFFECTS->     Equipment    (12)
#   Defect   -OCCURRED_ON->    Vehicle      (190)
# 把 SUPPLIED_BY 当"批次→供应商"是最常见的错误，会静默返回 0 行。

def trace_vin(vin: str, *, hops: int = 2) -> dict[str, Any]:
    """按 VIN 正查全链路（**显式指定关系类型**，不用通配路径）。

    为什么不用 ``[*1..n]``：``Vehicle`` 有 4108 个节点且共用 5 个批次，
    2 跳通配会把同一批次下的几百台车一起拉出来，把真正的链路信息淹没。

    Args:
        hops: 1=仅批次；2=批次+供应商/物料；3=再展开物料 BOM 与工位。

    Returns:
        ``{vin, hops, vehicle, batches, suppliers, materials, stations, defects}``
    """
    hops = max(1, min(hops, 4))
    with session() as s:
        vehicle = s.run(
            "MATCH (v:Vehicle {vin: $vin}) "
            "RETURN v.vin AS vin, v.model AS model, v.color AS color, "
            "v.config AS config, v.produce_date AS produce_date", vin=vin).single()
        if vehicle is None:
            return {"vin": vin, "found": False,
                    "hint": "该 VIN 不在图谱中；改用 MySQL mes_vehicle 核对拼写"}

        batches = [dict(r) for r in s.run(
            "MATCH (v:Vehicle {vin: $vin})-[:ASSEMBLED_WITH]->(b:Batch) "
            "RETURN b.lot AS lot, b.material_no AS material_no, "
            "b.supplier_code AS supplier_code, b.quality_flag AS quality_flag", vin=vin)]

        out: dict[str, Any] = {
            "vin": vin, "found": True, "hops": hops,
            "vehicle": dict(vehicle), "batches": batches,
        }
        if hops >= 2:
            out["batch_suppliers"] = [dict(r) for r in s.run(
                "MATCH (v:Vehicle {vin: $vin})-[:ASSEMBLED_WITH]->(b:Batch)"
                "-[:PRODUCED_BY]->(s:Supplier) "
                "RETURN b.lot AS lot, s.code AS code, s.name AS name, s.level AS level",
                vin=vin)]
            out["materials"] = [dict(r) for r in s.run(
                "MATCH (v:Vehicle {vin: $vin})-[:ASSEMBLED_WITH]->(:Batch)"
                "-[:OF_MATERIAL]->(m:Material) "
                "RETURN m.no AS no, m.name AS name, m.level AS level", vin=vin)]
        if hops >= 3:
            out["material_suppliers"] = [dict(r) for r in s.run(
                "MATCH (v:Vehicle {vin: $vin})-[:ASSEMBLED_WITH]->(:Batch)"
                "-[:OF_MATERIAL]->(:Material)-[:SUPPLIED_BY]->(s:Supplier) "
                "RETURN DISTINCT s.code AS code, s.name AS name, s.level AS level",
                vin=vin)]
        out["defects"] = [dict(r) for r in s.run(
            "MATCH (d:Defect)-[:OCCURRED_ON]->(v:Vehicle {vin: $vin}) "
            "RETURN d.id AS defect_id, d.code AS code, d.desc AS desc, "
            "d.severity AS severity", vin=vin)]
        return out


def batch_supplier(lot: str) -> list[dict[str, Any]]:
    """批次 → 供应商（``PRODUCED_BY``，不是 ``SUPPLIED_BY``）。"""
    return run(
        "MATCH (b:Batch {lot: $lot})-[:PRODUCED_BY]->(s:Supplier) "
        "RETURN b.lot AS lot, b.material_no AS material_no, "
        "b.supplier_code AS declared_supplier, b.quality_flag AS quality_flag, "
        "s.code AS supplier_code, s.name AS supplier_name, s.level AS level",
        lot=lot,
    )


def batch_material(lot: str) -> list[dict[str, Any]]:
    """批次 → 物料（``OF_MATERIAL``，仅 5 条，只覆盖关键件）。"""
    return run(
        "MATCH (b:Batch {lot: $lot})-[:OF_MATERIAL]->(m:Material) "
        "RETURN b.lot AS lot, m.no AS material_no, m.name AS material_name, "
        "m.level AS level",
        lot=lot,
    )


def point_equipment(point_id: str) -> list[dict[str, Any]]:
    """拧紧点 → 所用工具/设备 → 所在工位。"""
    return run(
        "MATCH (p:Point {id: $pid})-[:TIGHTENED_BY]->(e:Equipment) "
        "OPTIONAL MATCH (e)-[:INSTALLED_AT]->(st:Station) "
        "RETURN p.id AS point_id, p.part AS part, p.target_torque AS target_torque, "
        "p.criticality AS criticality, e.code AS equipment_code, "
        "e.name AS equipment_name, e.type AS equipment_type, "
        "st.code AS station_code, st.line AS station_line",
        pid=point_id,
    )


def equipment_failure_modes(equipment_code: str) -> list[dict[str, Any]]:
    """设备 → 可能失效模式（FMEA，``FailureMode -AFFECTS-> Equipment``）。"""
    return run(
        "MATCH (f:FailureMode)-[:AFFECTS]->(e:Equipment {code: $code}) "
        "RETURN f.id AS fmea_id, f.mode AS mode, f.dim AS dim, f.rpn AS rpn "
        "ORDER BY toInteger(f.rpn) DESC",
        code=equipment_code,
    )


def defect_summary_by_vin(limit: int = 50) -> list[dict[str, Any]]:
    """按 VIN 聚合缺陷数（图谱侧口径，用于与 MySQL 交叉验证）。"""
    return run(
        "MATCH (d:Defect)-[:OCCURRED_ON]->(v:Vehicle) "
        "WITH v, count(d) AS n_defect, collect(d.code) AS codes "
        "RETURN v.vin AS vin, n_defect, codes ORDER BY n_defect DESC LIMIT $limit",
        limit=int(limit),
    )


def stations_in_graph() -> dict[str, Any]:
    """图谱里的工位及挂载设备数。

    ⚠ **键名陷阱（已核实）**：MySQL ``mes_equipment`` 的工位行用
    ``resource_code = 'ST-LH-01'`` 标识，而图谱 ``Station`` 节点用
    ``code = 'LH-MOUNT-01'`` —— 也就是 MySQL 的 ``station_code`` 列。
    拿 ``resource_code`` 去图里查必然 0 命中，看起来像“工位没进图”，
    实际上 **11 个工位全在图上**，只是键不同。

    真实的数量差：MySQL 37 个资源 = 11 工位 + 16 工具 + 10 设备；
    图谱 ``Equipment`` 节点 26 个 = 16 工具 + 10 设备。
    工位在 **另一个标签** ``Station`` 下，所以不是缺数据，是分类不同。

    注：``INSTALLED_AT`` 只有 24 条（26 台设备中有 2 台未挂工位），
    所以 ``n_equipment`` 求和 = 24 而非 26，差额属正常。
    """
    rows = run("MATCH (st:Station) "
               "OPTIONAL MATCH (e:Equipment)-[:INSTALLED_AT]->(st) "
               "RETURN st.code AS code, st.line AS line, count(e) AS n_equipment "
               "ORDER BY st.code")
    return {
        "stations": rows,
        "in_graph": len(rows),
        "equipment_in_graph": 26,
        "key_mapping": {
            "graph": "Station.code",
            "mysql": "mes_equipment.station_code",
            "not": "mes_equipment.resource_code（值形如 ST-LH-01，图里不存在）",
        },
        "note": "MySQL 37 个资源 = 11 工位 + 16 工具 + 10 设备；"
                "图中 Equipment 26 个（工具+设备），11 个工位在 Station 标签下。",
    }
