# -*- coding: utf-8 -*-
"""jac_graph —— Neo4j 车门拧紧知识图谱查询助手。

图谱形状：
    8 类 ``Tightening*`` 节点 / 10 类关系 / **关系上无属性**。
涂装 ``Paint*`` 与旧无前缀业务域图谱已从 Neo4j 清理，本模块只统计/推荐
``Tightening*`` 标签；旧涂装辅助函数保留为兼容入口，查询已下线的 Paint
标签时返回空结果，不再作为当前知识图谱能力。

两条硬约束写进了代码：

* **只读**。``validate()`` 拒绝 ``CREATE/MERGE/DELETE/SET/...`` 等写子句，
  写库只能走 ``services.graph_sync`` 或运维重置脚本。
* **遍历深度 ≤ 5 跳**。``validate()`` 会拒绝 ``[*]``、``[*1..]`` 这类无上限模式。
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any

try:
    from . import jac_datasource
except ImportError:  # 技能脚本平铺导入
    import jac_datasource  # type: ignore[no-redef]

logger = logging.getLogger("jac_s800.skills.graph")


def _preview(cypher: str, limit: int = 500) -> str:
    text = " ".join(str(cypher or "").split())
    return text if len(text) <= limit else text[:limit] + f"…(+{len(text) - limit})"

__all__ = [
    "driver", "session", "run", "validate", "MAX_HOPS", "labels", "relationship_types",
    "trace_tool", "failure_mode_chain", "process_overview",
    "trace_vin", "batch_supplier", "batch_material", "point_equipment", "stats",
]

MAX_HOPS = 5
GRAPH_LABEL_PREFIX = "Tightening"
TIGHTENING_LABELS = frozenset({
    "TighteningProcess", "TighteningStation", "TighteningPoint", "TighteningTool",
    "TighteningProgram", "TighteningParameter", "TighteningFailureMode",
    "TighteningControl",
})
TIGHTENING_RELS = frozenset({
    "HAS_STATION", "OWNS_PROGRAM", "CONTROLS_PARAM", "HAS_POINT",
    "USES_TOOL", "USES_PROGRAM", "EQUIPPED_WITH", "AFFECTS",
    "OCCURS_IN", "MITIGATED_BY",
})

#: 只读闸：与 jac-neo4j-skill 的 _WRITE 保持一致，库级拦截一切写语句 /
#: 数据加载 / 可能写库的过程调用（``CALL db.*`` 等只读元数据过程仍放行）。
_WRITE_CLAUSE = re.compile(
    r"\b(?:CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|FOREACH|LOAD\s+CSV)\b|"
    r"\bCALL\s+\{|\bCALL\s+apoc\.(?!meta\.|coll\.|map\.|text\.|periodic\.iterate)",
    re.IGNORECASE,
)

_DRIVER = None  # 进程内单例：driver 自带连接池，反复建/关反而更慢
_DRIVER_URI = ""  # 单例对应的 uri：环境切换时据此判断要不要重建


def _neo4j_resolution() -> "jac_datasource.Resolution":
    """解析 Neo4j 连接参数（env > 环境 profile > 基础 JSON > 默认）。"""
    return jac_datasource.assert_target("neo4j")


def driver():
    """返回进程级 Neo4j driver 单例。

    Note:
        连接参数走 :mod:`jac_datasource`：历史上这里只读 ``JAC_NEO4J_URI``，
        生产环境若没注入环境变量就会**静默连上本机 127.0.0.1:7687**（空图、
        零报错）。现在与 ``jac_ts`` 共用同一套优先级，并且 ``JAC_ENV=prod``
        解析到回环地址时直接抛 :class:`jac_datasource.ConfigError`。

    Raises:
        jac_datasource.ConfigError: 生产环境目标为回环地址。
        RuntimeError: 用户名为空（无法建连）。
    """
    global _DRIVER, _DRIVER_URI
    res = _neo4j_resolution()
    uri = str(res.values.get("uri") or "")
    if _DRIVER is not None and _DRIVER_URI != uri:
        # 环境/配置变了：旧池连着别的库，必须丢弃，否则查询会打到上一个环境
        logger.info("Neo4j 目标变化，重建 driver | %s → %s", _DRIVER_URI or "(none)", uri)
        try:
            _DRIVER.close()
        except Exception:  # noqa: BLE001
            logger.debug("关闭旧 Neo4j driver 失败（忽略）", exc_info=True)
        _DRIVER = None
    if _DRIVER is None:
        from neo4j import GraphDatabase

        user = str(res.values.get("user") or "")
        if not user:
            raise RuntimeError(
                "缺少 Neo4j 用户名：请设置 JAC_NEO4J_USER，"
                f"或在 config/env/{res.env}/db_config.json 的 neo4j.user 填值"
            )
        try:
            pool_size = int(res.values.get("max_connection_pool_size") or 25)
        except (TypeError, ValueError):
            pool_size = 25
        logger.info(
            "创建图谱 Neo4j driver | uri=%s database=%s pool_size=%d env=%s source=%s",
            uri, res.values.get("database"), pool_size, res.env, res.source,
        )
        try:
            _DRIVER = GraphDatabase.driver(
                uri,
                auth=(user, str(res.values.get("password") or "")),
                max_connection_pool_size=pool_size,
            )
        except Exception:
            logger.exception("创建图谱 Neo4j driver 失败 | uri=%s env=%s", uri, res.env)
            raise
        _DRIVER_URI = uri
    return _DRIVER


def session():
    """打开一个 session（调用方用 with 管理）。"""
    return driver().session(database=str(_neo4j_resolution().values.get("database") or "neo4j"))


def validate(cypher: str) -> None:
    """只读闸 + 拦截无上限的可变长路径。

    * ``CREATE/MERGE/DELETE/DETACH/SET/REMOVE/DROP/FOREACH/LOAD CSV``、
      ``CALL { ... }`` 子查询、可能写库的 ``CALL apoc.*`` 一律拒绝 —— 本模块
      约定只读，所有写操作必须走 ``services.graph_sync`` 里的参数化 Cypher。
    * ``MATCH p=(a)-[*]-(b)`` 在 4000+ 节点的图上会指数级展开，
      要求写成 ``[*1..3]`` 这种有上限的形式。

    Raises:
        ValueError: 检测到写子句，或 ``[*]`` / ``[*n..]`` / 超过 MAX_HOPS 的路径。
    """
    hit = _WRITE_CLAUSE.search(str(cypher or ""))
    if hit:
        raise ValueError(
            f"只读图谱拒绝写操作 {hit.group(0)!r}：jac_graph 仅允许只读查询。"
        )
    for m in re.finditer(r"\[\s*\*\s*([^\]]*)\]", cypher):
        inner = m.group(1).strip()
        if not inner:  # [*] —— 完全无上限
            raise ValueError(
                "禁止无上限路径 [*]：无界遍历会打爆内存。"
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
    try:
        validate(cypher)
    except ValueError:
        logger.warning("图谱查询被安全校验拒绝")
        raise
    started = time.perf_counter()
    try:
        with session() as s:
            result = s.run(cypher, **params)
            rows = [dict(rec) for rec in result]
    except Exception:
        logger.error("图谱查询失败 | params=%d elapsed_ms=%.1f",
                     len(params), (time.perf_counter() - started) * 1000)
        raise
    logger.debug("图谱查询完成 | rows=%d elapsed_ms=%.1f",
                 len(rows), (time.perf_counter() - started) * 1000)
    return rows


def labels() -> dict[str, int]:
    """车门拧紧各标签的节点数（只统计 Tightening*，不把旧域算进来）。"""
    with session() as s:
        names = [r["label"] for r in s.run("CALL db.labels() YIELD label RETURN label")
                 if str(r["label"]).startswith(GRAPH_LABEL_PREFIX)]
        out: dict[str, int] = {}
        for name in names:
            row = s.run(f"MATCH (n:`{name}`) RETURN count(n) AS c").single()
            out[name] = int(row["c"]) if row else 0
        return dict(sorted(out.items()))


def relationship_types() -> dict[str, int]:
    """车门拧紧各关系类型的边数（只统计白名单内的 Tightening 关系）。"""
    with session() as s:
        names = [r["t"] for r in s.run(
            "CALL db.relationshipTypes() YIELD relationshipType AS t RETURN t")
            if str(r["t"]) in TIGHTENING_RELS]
        out: dict[str, int] = {}
        for name in names:
            row = s.run(f"MATCH ()-[r:`{name}`]->() RETURN count(r) AS c").single()
            out[name] = int(row["c"]) if row else 0
        return dict(sorted(out.items()))


def stats() -> dict[str, Any]:
    """车门拧紧图谱规模摘要，供数据质量闸门与问答工具使用。"""
    return {
        "labels": labels(),
        "relationships": relationship_types(),
        "scope": "Tightening* 车门拧紧图谱",
    }


def trace_tool(serial: str) -> dict[str, Any]:
    """按拧紧枪序列号查关联的拧紧点、程序、工序与失效模式。"""
    key = str(serial or "").strip()
    if not key:
        raise ValueError("serial 不能为空")
    with session() as s:
        row = s.run(
            "MATCH (t:TighteningTool {serial: $serial}) "
            "RETURN t.id AS id, t.serial AS serial, t.name AS name, "
            "t.model AS model, t.maxTorque AS maxTorque", serial=key,
        ).single()
        if row is None:
            return {"serial": key, "found": False}
        links = [dict(r) for r in s.run(
            "MATCH (t:TighteningTool {serial: $serial})-[r]-(n) "
            "WHERE any(l IN labels(n) WHERE l STARTS WITH 'Tightening') "
            "RETURN DISTINCT labels(n)[0] AS label, n.id AS id, "
            "n.name AS name, type(r) AS relationship "
            "ORDER BY label, id", serial=key,
        )]
        modes = [dict(r) for r in s.run(
            "MATCH (fm:TighteningFailureMode)-[:AFFECTS]->(t:TighteningTool {serial: $serial}) "
            "OPTIONAL MATCH (fm)-[:OCCURS_IN]->(p:TighteningProcess) "
            "OPTIONAL MATCH (fm)-[:MITIGATED_BY]->(c:TighteningControl) "
            "RETURN DISTINCT fm.id AS fm_id, fm.mode AS mode, fm.dim AS dim, "
            "fm.rpn AS rpn, p.name AS process, collect(DISTINCT c.name) AS controls "
            "ORDER BY fm.rpn DESC", serial=key,
        )]
        return {"serial": key, "found": True, "tool": dict(row),
                "links": links, "failure_modes": modes}


def failure_mode_chain(fm_id: str) -> dict[str, Any]:
    """按失效模式 ID 查工序、拧紧枪与控制措施。"""
    key = str(fm_id or "").strip()
    if not key:
        raise ValueError("failure_mode 不能为空")
    with session() as s:
        row = s.run(
            "MATCH (fm:TighteningFailureMode {id: $id}) "
            "OPTIONAL MATCH (fm)-[:OCCURS_IN]->(p:TighteningProcess) "
            "OPTIONAL MATCH (fm)-[:AFFECTS]->(t:TighteningTool) "
            "OPTIONAL MATCH (fm)-[:MITIGATED_BY]->(c:TighteningControl) "
            "RETURN fm.id AS id, fm.mode AS mode, fm.dim AS dim, fm.rpn AS rpn, "
            "fm.origin AS origin, p.code AS process_code, p.name AS process_name, "
            "collect(DISTINCT t.serial) AS tool_serials, "
            "collect(DISTINCT c.name) AS controls", id=key,
        ).single()
        if row is None:
            return {"failure_mode": key, "found": False}
        return {"failure_mode": key, "found": True, **dict(row)}


def process_overview(process_code: str) -> dict[str, Any]:
    """按工序编码查工位、拧紧点与失效模式。"""
    key = str(process_code or "").strip()
    if not key:
        raise ValueError("process_code 不能为空")
    with session() as s:
        row = s.run(
            "MATCH (p:TighteningProcess {code: $code}) "
            "OPTIONAL MATCH (p)-[:HAS_STATION]->(st:TighteningStation) "
            "OPTIONAL MATCH (fm:TighteningFailureMode)-[:OCCURS_IN]->(p) "
            "RETURN p.code AS process_code, p.name AS process_name, "
            "collect(DISTINCT st.code) AS stations, "
            "collect(DISTINCT fm.id) AS failure_modes", code=key,
        ).single()
        if row is None:
            return {"process_code": key, "found": False}
        return {"process_code": key, "found": True, **dict(row)}


# ── 常用查询（把易错点封装掉，技能直接调用）────────────────────────────
# 关系类型速查（dict/graph_dictionary.json 实测，**关系上无属性**）：
#   PaintVehicle  -PAINTED_WITH->     PaintBatch     (4108)
#   PaintBatch    -PRODUCED_BY->      PaintSupplier  (5)   ← 注意不是 SUPPLIED_BY
#   PaintBatch    -OF_MATERIAL->      PaintMaterial  (5)
#   PaintMaterial -SUPPLIED_BY->      PaintSupplier  (56)
#   PaintMaterial -CHILD_OF->         PaintMaterial  (55)
#   PaintPoint    -MONITORED_BY->     PaintEquipment (49)
#   PaintPoint    -MEASURED_AT->      PaintStation   (56)
#   PaintArea     -HAS_SYSTEM->       PaintSystem    (40)
#   PaintSystem   -HAS_EQUIPMENT->    PaintEquipment (100)
#   PaintEquipment- SUPPORTS_PROCESS->PaintProcess  (100)
#   PaintProcess  -HAS_STATION->      PaintStation   (13)
#   PaintFailureMode -AFFECTS->       PaintEquipment (12)
#   PaintDefect   -OCCURRED_ON->      PaintVehicle   (190)
# 把 SUPPLIED_BY 当"批次→供应商"是最常见的错误，会静默返回 0 行。

def trace_vin(vin: str, *, hops: int = 2) -> dict[str, Any]:
    """按 VIN 正查全链路（**显式指定关系类型**，不用通配路径）。

    为什么不用 ``[*1..n]``：``PaintVehicle`` 有 4108 个节点且共用 5 个批次，
    2 跳通配会把同一批次下的几百台车一起拉出来，把真正的链路信息淹没。

    Args:
        hops: 1=仅批次；2=批次+供应商/物料；3=再展开物料 BOM 与工位。

    Returns:
        ``{vin, hops, vehicle, batches, suppliers, materials, stations, defects}``
    """
    hops = max(1, min(hops, 4))
    with session() as s:
        vehicle = s.run(
            "MATCH (v:PaintVehicle {vin: $vin}) "
            "RETURN v.vin AS vin, v.model AS model, v.color AS color, "
            "v.config AS config, v.produce_date AS produce_date", vin=vin).single()
        if vehicle is None:
            return {"vin": vin, "found": False,
                    "hint": "该 VIN 不在图谱中；改用 MySQL mes_vehicle 核对拼写"}

        batches = [dict(r) for r in s.run(
            "MATCH (v:PaintVehicle {vin: $vin})-[:PAINTED_WITH]->(b:PaintBatch) "
            "RETURN b.lot AS lot, b.material_no AS material_no, "
            "b.supplier_code AS supplier_code, b.quality_flag AS quality_flag", vin=vin)]

        out: dict[str, Any] = {
            "vin": vin, "found": True, "hops": hops,
            "vehicle": dict(vehicle), "batches": batches,
        }
        if hops >= 2:
            out["batch_suppliers"] = [dict(r) for r in s.run(
                "MATCH (v:PaintVehicle {vin: $vin})-[:PAINTED_WITH]->(b:PaintBatch)"
                "-[:PRODUCED_BY]->(s:PaintSupplier) "
                "RETURN b.lot AS lot, s.code AS code, s.name AS name, s.level AS level",
                vin=vin)]
            out["materials"] = [dict(r) for r in s.run(
                "MATCH (v:PaintVehicle {vin: $vin})-[:PAINTED_WITH]->(:PaintBatch)"
                "-[:OF_MATERIAL]->(m:PaintMaterial) "
                "RETURN m.no AS no, m.name AS name, m.level AS level", vin=vin)]
        if hops >= 3:
            out["material_suppliers"] = [dict(r) for r in s.run(
                "MATCH (v:PaintVehicle {vin: $vin})-[:PAINTED_WITH]->(:PaintBatch)"
                "-[:OF_MATERIAL]->(:PaintMaterial)-[:SUPPLIED_BY]->(s:PaintSupplier) "
                "RETURN DISTINCT s.code AS code, s.name AS name, s.level AS level",
                vin=vin)]
        out["defects"] = [dict(r) for r in s.run(
            "MATCH (d:PaintDefect)-[:OCCURRED_ON]->(v:PaintVehicle {vin: $vin}) "
            "RETURN d.id AS defect_id, d.code AS code, d.desc AS desc, "
            "d.severity AS severity", vin=vin)]
        return out


def batch_supplier(lot: str) -> list[dict[str, Any]]:
    """批次 → 供应商（``PRODUCED_BY``，不是 ``SUPPLIED_BY``）。"""
    return run(
        "MATCH (b:PaintBatch {lot: $lot})-[:PRODUCED_BY]->(s:PaintSupplier) "
        "RETURN b.lot AS lot, b.material_no AS material_no, "
        "b.supplier_code AS declared_supplier, b.quality_flag AS quality_flag, "
        "s.code AS supplier_code, s.name AS supplier_name, s.level AS level",
        lot=lot,
    )


def batch_material(lot: str) -> list[dict[str, Any]]:
    """批次 → 物料（``OF_MATERIAL``，仅 5 条，只覆盖关键件）。"""
    return run(
        "MATCH (b:PaintBatch {lot: $lot})-[:OF_MATERIAL]->(m:PaintMaterial) "
        "RETURN b.lot AS lot, m.no AS material_no, m.name AS material_name, "
        "m.level AS level",
        lot=lot,
    )


def point_equipment(point_id: str) -> list[dict[str, Any]]:
    """参数点 → 责任设备 / 所在工位。"""
    return run(
        "MATCH (p:PaintPoint {id: $pid}) "
        "OPTIONAL MATCH (p)-[:MONITORED_BY]->(e:PaintEquipment) "
        "OPTIONAL MATCH (p)-[:MEASURED_AT]->(st:PaintStation) "
        "RETURN p.id AS point_id, p.param AS param, p.unit AS unit, "
        "p.target AS target, p.lsl AS lsl, p.usl AS usl, p.criticality AS criticality, "
        "e.uid AS equipment_uid, e.code AS equipment_code, e.name AS equipment_name, "
        "st.code AS station_code, st.name AS station_name, st.process_code AS process_code",
        pid=point_id,
    )


def equipment_failure_modes(equipment_uid: str) -> list[dict[str, Any]]:
    """设备 → 可能失效模式（FMEA，``PaintFailureMode -AFFECTS-> PaintEquipment``）。"""
    return run(
        "MATCH (f:PaintFailureMode)-[:AFFECTS]->(e:PaintEquipment {uid: $uid}) "
        "RETURN f.id AS fmea_id, f.mode AS mode, f.dim AS dim, f.rpn AS rpn "
        "ORDER BY toInteger(f.rpn) DESC",
        uid=equipment_uid,
    )


def defect_summary_by_vin(limit: int = 50) -> list[dict[str, Any]]:
    """按 VIN 聚合缺陷数（图谱侧口径，用于与 MySQL 交叉验证）。"""
    return run(
        "MATCH (d:PaintDefect)-[:OCCURRED_ON]->(v:PaintVehicle) "
        "WITH v, count(d) AS n_defect, collect(d.code) AS codes "
        "RETURN v.vin AS vin, n_defect, codes ORDER BY n_defect DESC LIMIT $limit",
        limit=int(limit),
    )


def stations_in_graph() -> dict[str, Any]:
    """图谱里的工位及挂载设备数。

    ⚠ **键名陷阱**：MySQL ``mes_equipment`` 的设备行用
    ``equipment_id = 区域/系统/设备`` 标识，图谱 ``PaintEquipment`` 也用 ``uid``；
    工位行与图谱 ``PaintStation`` 都用 ``code``（如 ``MQ-BOOTH-01``）。
    不能拿 ``device_code`` 查 —— 手册 2.6 明确 15 个设备码跨区域复用。

    真实数量：MySQL 113 个资源 = 100 台设备 + 13 个工位；
    图谱 ``PaintEquipment`` 100 个 + ``PaintStation`` 13 个，分类一一对应。
    """
    rows = run("MATCH (st:PaintStation) "
               "OPTIONAL MATCH (p:PaintPoint)-[:MEASURED_AT]->(st) "
               "RETURN st.code AS code, st.name AS name, st.process_code AS process_code, "
               "count(p) AS n_points ORDER BY st.code")
    return {
        "stations": rows,
        "in_graph": len(rows),
        "equipment_in_graph": 100,
        "key_mapping": {
            "graph": "PaintStation.code / PaintEquipment.uid",
            "mysql": "mes_equipment.equipment_id / mes_paint_process_spec.station_code",
            "not": "mes_equipment.device_code（跨区域复用，不是唯一键）",
        },
        "note": "涂装图谱 13 个工艺工位 + 100 台旋转设备；设备以 区域/系统/设备 三元组为主键。",
    }
