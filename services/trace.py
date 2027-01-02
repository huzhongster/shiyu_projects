# -*- coding: utf-8 -*-
"""services.trace —— 质量追溯（``/trace/*`` 的 ``data``）。

## 三种查询，三个粒度

| 接口 | 服务函数 | 回答的问题 |
|---|---|---|
| ``/trace/package`` | :func:`package` | 首屏：有哪些批次、关联哪些车、历史追溯链 |
| ``/trace/lot/{lot}`` | :func:`by_lot` | 这个涂料批次装到了哪些车、流过哪些设备 |
| ``/trace/{vin}`` | :func:`by_vin` | 这台车（VIN）的 56 个涂装参数点和上游批次/供应商/缺陷 |

## ``lot`` 从哪来

**``mes_paint_param_result.batch_no``** 是唯一权威来源（5 个批次：
``LOT-ED-2608-A / LOT-ZT-2609-A / LOT-MQ-2610-A / LOT-MQ-2610-B / LOT-MQ-2610-C``）。
Neo4j 的 ``(:PaintVehicle)-[:PAINTED_WITH]->(:PaintBatch)`` 只有 5 条
``PRODUCED_BY`` 关系，VIN ↔ 批次是**按物料**粗粒度连的，不能用来做单车溯源；
本模块只把 Neo4j 用在"物料 → 供应商"和"参数点 → 设备"这两层。

## ``conclusion`` 一律不出现

``mes_trace_link.conclusion`` 直接写着根因（「宁波紧固件摩擦系数偏高…」），
属于验收答案。``tools/contract_check.py`` 的 ``cross_leak`` 断言
**整包 trace 载荷里不能出现 ``conclusion`` 这个键**，所以这里只输出
``rel_abnormal``（现象）和 ``status``（处理状态），字段名也避开
``conclusion`` —— 用 ``result`` 且恒为 ``None`` + ``resultRedacted: true``。
要看原值走 ``/alarm/{id}``（带 ``X-Role: admin`` + ``include_answer=1``）。

## ``batchChain[lot]`` 的字符串格式

前端 ``split('|')`` 取 ``[名称, 说明, 可选预警]``，所以每项**至少**要有一个
``|``。第三段写 ``warn`` 时前端标红。
"""
from __future__ import annotations

from typing import Any

from core.api_errors import bad_param, not_found
from core.cache import ttl_cache
from routes.api_v1.envelope import (
    as_float,
    clamp_int,
    flag,
    fmt_time,
    nn,
    now,
    round_or_none,
)
from services import points as points_service
from skills._shared import jac_db, jac_graph

__all__ = [
    "DEFAULT_LIMIT",
    "lots",
    "batch_chain",
    "package",
    "by_vin",
    "by_lot",
]

#: ``/trace/package`` 单次最多带多少台车（前端表格一次只看得下几十行）
DEFAULT_LIMIT = 200
MAX_LIMIT = 2000

#: ``mes_material_bom`` 里与面漆参数对应的物料号（色漆）
MAIN_MATERIAL = "BOM-MQ-001"

_LOT_SQL = (
    "SELECT batch_no, equipment_id, COUNT(*) AS n, COUNT(DISTINCT vin) AS vins, "
    "       MIN(ts) AS t0, MAX(ts) AS t1 "
    "FROM mes_paint_param_result WHERE batch_no IS NOT NULL "
    "GROUP BY batch_no, equipment_id ORDER BY batch_no, n DESC"
)

#: 每个批次的**真实**车辆数。
#:
#: ``_LOT_SQL`` 按 ``(batch_no, equipment_id)`` 分组，那里的 ``COUNT(DISTINCT vin)``
#: 只是"这台设备看到的车"。旧代码把它按设备取 ``max`` 当成批次车辆数 ——
#: 本数据集里每个工具都覆盖全部 VIN，所以碰巧对；一旦有设备只打到部分车辆
#: （换线、设备停用），结果就会**少报**，而且少报得毫无征兆。
#: 正确做法是单独聚合一次：按批次 ``COUNT(DISTINCT vin)``。
_LOT_VINS_SQL = (
    "SELECT batch_no, COUNT(DISTINCT vin) AS vins "
    "FROM mes_paint_param_result WHERE batch_no IS NOT NULL "
    "GROUP BY batch_no"
)


def _lot_vins() -> dict[str, int]:
    """``{lot: 真实车辆数}``（一次全表聚合，5 个批次共用）。"""
    out: dict[str, int] = {}
    for row in jac_db.query(_LOT_VINS_SQL, limit=200):
        lot = str(nn(row.get("batch_no")) or "")
        if lot:
            out[lot] = int(row.get("vins") or 0)
    return out


def _link_rows() -> list[dict[str, Any]]:
    """``mes_trace_link`` 5 行（``t1/t2/t3_supplier`` 有前导空格，取用时 strip）。"""
    return jac_db.query("SELECT * FROM mes_trace_link ORDER BY trace_id", limit=50)


def _date_of(value: Any) -> str | None:
    """DATE 列只保留日期部分（``fmt_time`` 会补出 ``00:00:00``）。"""
    text = fmt_time(value)
    return text[:10] if text else None


def _lot_equipment() -> dict[str, list[tuple[str, int]]]:
    """``{lot: [(equipment_id, 记录数), ...]}`` —— 一次全表聚合，5 个批次共用。"""
    out: dict[str, list[tuple[str, int]]] = {}
    for row in jac_db.query(_LOT_SQL, limit=200):
        lot = str(nn(row.get("batch_no")) or "")
        if lot:
            out.setdefault(lot, []).append((str(nn(row.get("equipment_id")) or ""), int(row.get("n") or 0)))
    return out


@ttl_cache(300, name="services.trace.lots")
def lots() -> list[dict[str, Any]]:
    """批次清单（含物料、供应商、质量标记、车辆数、时间范围）。"""
    bom = jac_db.query_one(
        "SELECT material_no, material_name, level_code, supplier_code, supplier_name "
        "FROM mes_material_bom WHERE material_no = %s",
        [MAIN_MATERIAL],
    ) or {}

    grouped: dict[str, dict[str, Any]] = {}
    vins = _lot_vins()
    for row in jac_db.query(_LOT_SQL, limit=200):
        lot = str(nn(row.get("batch_no")) or "")
        if not lot:
            continue
        item = grouped.setdefault(
            lot,
            {
                "lot": lot,
                "records": 0,
                "tools": [],
                "first": None,
                "last": None,
            },
        )
        item["records"] += int(row.get("n") or 0)
        item["tools"].append(str(nn(row.get("equipment_id")) or ""))
        t0, t1 = fmt_time(row.get("t0")), fmt_time(row.get("t1"))
        item["first"] = min(filter(None, [item["first"], t0])) if (item["first"] or t0) else None
        item["last"] = max(filter(None, [item["last"], t1])) if (item["last"] or t1) else None

    # Neo4j PaintBatch 节点带着质量标记（LOT-MQ-2610-B 是唯一的 NG）、物料与供应商
    quality: dict[str, str] = {}
    batch_meta: dict[str, dict[str, Any]] = {}
    try:
        for row in jac_graph.run(
            "MATCH (b:PaintBatch) "
            "OPTIONAL MATCH (b)-[:OF_MATERIAL]->(m:PaintMaterial) "
            "OPTIONAL MATCH (b)-[:PRODUCED_BY]->(s:PaintSupplier) "
            "RETURN b.lot AS lot, b.quality_flag AS flag, "
            "       m.no AS material_no, m.name AS material_name, m.level AS material_level, "
            "       s.code AS supplier_code, s.name AS supplier_name"
        ):
            lot_key = str(row.get("lot") or "")
            quality[lot_key] = str(row.get("flag") or "OK")
            batch_meta[lot_key] = {
                "materialNo": nn(row.get("material_no")),
                "material": nn(row.get("material_name")),
                "level": nn(row.get("material_level")),
                "supplierCode": nn(row.get("supplier_code")),
                "supplier": nn(row.get("supplier_name")),
            }
    except Exception:  # pragma: no cover - 图库不可用不该拖垮追溯首屏
        quality = {}
        batch_meta = {}

    out: list[dict[str, Any]] = []
    for lot, item in sorted(grouped.items()):
        bm = batch_meta.get(lot) or {}
        out.append(
            {
                "lot": lot,
                "materialNo": bm.get("materialNo") or nn(bom.get("material_no")),
                "material": bm.get("material") or nn(bom.get("material_name")),
                "level": bm.get("level") or nn(bom.get("level_code")),
                "supplierCode": bm.get("supplierCode") or nn(bom.get("supplier_code")),
                "supplier": bm.get("supplier") or nn(bom.get("supplier_name")),
                "flag": quality.get(lot, "OK"),
                "vehicles": vins.get(lot, 0),
                "records": item["records"],
                "equipment": item["tools"][:4],
                "first": item["first"],
                "last": item["last"],
            }
        )
    return out


@ttl_cache(300, name="services.trace.batch_chain")
def batch_chain(lot: str | None = None) -> dict[str, list[str]]:
    """``{lot: ["名称|说明[|warn]", ...]}``，前端按 ``|`` 拆成链路卡片。

    Args:
        lot: 只算这一个批次；``None`` 返回全部 5 个（首屏一次拿全）。
    """
    want = (nn(lot) or "").strip()
    meta = {x["lot"]: x for x in lots()}
    equipment = _lot_equipment()
    links = {str(nn(r.get("material_lot")) or "").strip(): r for r in _link_rows()}

    chains: dict[str, list[str]] = {}
    for lot_id, info in meta.items():
        if want and lot_id != want:
            continue
        steps: list[str] = []
        flag = "" if info["flag"] == "OK" else "|warn"
        steps.append(f"{info['material'] or '色漆'}|批次 {lot_id}{flag}")
        steps.append(f"物料层级|{info['level'] or 'T1'} · 涂装物料")
        steps.append(f"一级供应商|{info['supplier'] or '—'}")
        if info["equipment"]:
            steps.append("关联设备|" + " / ".join(info["equipment"][:3]))

        link = links.get(lot_id)
        if link:
            t = lambda k: str(nn(link.get(k)) or "").strip()  # noqa: E731
            # BOM 上的供应商本来就常是二级，重复的不再单列一步
            t2 = t("t2_supplier")
            if t2 and t2 != info["supplier"]:
                steps.append(f"二级供应商|{t2}")
            t3 = t("t3_supplier")
            if t3:
                steps.append(f"T3 供应商|{t3}")
            abnormal = t("rel_abnormal")
            if abnormal:
                steps.append(f"关联异常|{abnormal}|warn")
        if info["vehicles"]:
            steps.append(f"影响范围|{info['vehicles']} 台车 · {info['records']} 条涂装记录")
        chains[lot_id] = steps
    return chains


def _vehicle_rows(limit: int, lot: str | None) -> list[dict[str, Any]]:
    where, params = [], []
    if lot:
        where.append("t.batch_no = %s")
        params.append(lot)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    # 缺陷多的排前面（首屏一眼看到问题车），但**不排除**正常车 ——
    # 只留 NOK 车会让人误以为整个批次全废
    sql = (
        "SELECT t.vin, COUNT(*) AS total, SUM(t.status_code = 'NOK') AS nok, "
        "       MAX(t.batch_no) AS lot, MAX(t.ts) AS last_ts "
        f"FROM mes_paint_param_result t{clause} "
        "GROUP BY t.vin ORDER BY nok DESC, last_ts DESC"
    )
    return jac_db.query(sql, params, limit=limit)


def _vehicle_meta(vins: list[str]) -> dict[str, dict[str, Any]]:
    if not vins:
        return {}
    marks = ",".join(["%s"] * len(vins))
    rows = jac_db.query(
        "SELECT vin, vehicle_model, config_name, color, produce_date, shift, vehicle_status "
        f"FROM mes_vehicle WHERE vin IN ({marks})",
        vins,
        limit=len(vins) + 10,
    )
    return {str(r["vin"]): r for r in rows}


def _defects_of(vins: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not vins:
        return {}
    marks = ",".join(["%s"] * len(vins))
    rows = jac_db.query(
        "SELECT vin, event_id, defect_code, defect_desc, severity, detect_time, disposition "
        f"FROM mes_defect_event WHERE vin IN ({marks}) ORDER BY detect_time",
        vins,
        limit=len(vins) * 4 + 20,
    )
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(str(r["vin"]), []).append(
            {
                "id": nn(r.get("event_id")),
                "code": nn(r.get("defect_code")),
                "desc": nn(r.get("defect_desc")),
                "severity": nn(r.get("severity")),
                "time": fmt_time(r.get("detect_time")),
                "disposition": nn(r.get("disposition")),
            }
        )
    return out


def _links_payload() -> list[dict[str, Any]]:
    """``mes_trace_link`` → 前端"追溯链路"表格（不含结论，见模块文档）。"""
    out: list[dict[str, Any]] = []
    for row in _link_rows():
        t = lambda k: str(nn(row.get(k)) or "").strip()  # noqa: E731
        out.append(
            {
                "id": t("trace_id"),
                "direction": t("direction"),
                "start": t("trace_start"),
                "part": t("part_name"),
                "lot": t("material_lot"),
                "equipment": t("rel_equipment"),
                "abnormal": t("rel_abnormal"),
                "status": t("status"),
                "suppliers": {
                    "t1": t("t1_supplier"),
                    "t2": t("t2_supplier"),
                    "t3": t("t3_supplier"),
                },
                # 结论字段：一律不返回原值（验收答案），保留键位让前端统一渲染
                "result": None,
                "resultRedacted": True,
            }
        )
    return out


def package(
    *,
    lot: str | None = None,
    line: str | None = None,
    limit: int = DEFAULT_LIMIT,
    include_vehicle: int = 1,
) -> dict[str, Any]:
    """追溯首屏（``GET /api/v1/trace/package``）。

    Args:
        lot: 只看某个批次的车辆；``None`` = 全部批次。
        line: 仅作回显（``mes_paint_param_result`` 没有产线列，全属涂装车间）。
        limit: 车辆条数上限，默认 200。
        include_vehicle: ``0`` 时 ``vehicles`` 返回空数组（首屏只要链路时省带宽）。
    """
    lot_value = (nn(lot) or "").strip() or None
    size = clamp_int(limit, DEFAULT_LIMIT, lo=1, hi=MAX_LIMIT)
    all_lots = lots()
    if lot_value and not any(x["lot"] == lot_value for x in all_lots):
        raise bad_param(f"批次 {lot_value} 不存在", detail={"known": [x["lot"] for x in all_lots]})

    vehicles: list[dict[str, Any]] = []
    if flag(include_vehicle, True):
        rows = _vehicle_rows(size, lot_value)
        vins = [str(r["vin"]) for r in rows]
        meta = _vehicle_meta(vins)
        defects = _defects_of(vins)
        for r in rows:
            vin = str(r["vin"])
            m = meta.get(vin, {})
            total = int(r.get("total") or 0)
            nok = int(r.get("nok") or 0)
            vehicles.append(
                {
                    "vin": vin,
                    "model": nn(m.get("vehicle_model")),
                    "config": nn(m.get("config_name")),
                    "color": nn(m.get("color")),
                    "date": _date_of(m.get("produce_date")),
                    "shift": nn(m.get("shift")),
                    "status": nn(m.get("vehicle_status")),
                    "lot": nn(r.get("lot")),
                    "total": total,
                    "nok": nok,
                    "ok": total - nok,
                    "defects": defects.get(vin, []),
                }
            )

    links = _links_payload()
    return {
        "lots": all_lots,
        "batchChain": batch_chain(lot_value),
        "vehicles": vehicles,
        "links": links,
        "stats": {
            "lots": len(all_lots),
            "vehicles": len(vehicles),
            "records": sum(x["records"] for x in all_lots),
            "links": len(links),
            "defectVehicles": sum(1 for x in vehicles if x["defects"]),
            "nokVehicles": sum(1 for x in vehicles if x["nok"]),
        },
        "filters": {"lot": lot_value, "line": nn(line), "limit": size},
        "generatedAt": fmt_time(now()),
    }


def by_lot(lot: str, *, hops: int = 3) -> dict[str, Any]:
    """单个批次的全量追溯（``GET /api/v1/trace/lot/{lot}``）。"""
    lot_value = (nn(lot) or "").strip()
    if not lot_value:
        raise bad_param("缺少批次号")
    info = next((x for x in lots() if x["lot"] == lot_value), None)
    if info is None:
        raise not_found(f"批次 {lot_value} 不存在", hint="批次号形如 LOT-MQ-2610-B")

    # ``hops`` 在 ``by_vin`` 里是图谱深度，这里不遍历图，所以拿它当
    # **明细行数档位**（1–5 档 × 200 台 / 档）。旧代码查询拉 hops*1000 行、
    # 输出又截到 hops*200 —— 每档白拉 800 行，而且 ``stats.vehicles``
    # 用的是截断前的长度：既不是批次真实车辆数（可能被查询上限截住），
    # 又和表格行数对不上（一句话"涉及 1716 台"，下面只列 600 行）。
    budget = max(1, clamp_int(hops, 3, lo=1, hi=5)) * 200
    rows = jac_db.query(
        "SELECT vin, COUNT(*) AS total, SUM(status_code = 'NOK') AS nok, "
        "       MIN(ts) AS t0, MAX(ts) AS t1 "
        "FROM mes_paint_param_result WHERE batch_no = %s GROUP BY vin "
        "ORDER BY nok DESC, vin",
        [lot_value],
        limit=budget,
    )

    # 总量单独聚合一次：明细只给预算内的（按 NOK 降序，先给最差的），
    # 但"这个批次到底涉及多少车、多少不合格车"必须是全量的真值。
    totals = jac_db.query_one(
        "SELECT COUNT(DISTINCT vin) AS vehicles, "
        "       COUNT(DISTINCT CASE WHEN status_code = 'NOK' THEN vin END) AS nok_vehicles, "
        "       SUM(status_code = 'NOK') AS nok_records "
        "FROM mes_paint_param_result WHERE batch_no = %s",
        [lot_value],
    ) or {}
    vins = [str(r["vin"]) for r in rows]
    meta = _vehicle_meta(vins)
    defects = _defects_of(vins)

    vehicles = []
    for r in rows:
        vin = str(r["vin"])
        m = meta.get(vin, {})
        vehicles.append(
            {
                "vin": vin,
                "model": nn(m.get("vehicle_model")),
                "config": nn(m.get("config_name")),
                "color": nn(m.get("color")),
                "date": _date_of(m.get("produce_date")),
                "shift": nn(m.get("shift")),
                "total": int(r.get("total") or 0),
                "nok": int(r.get("nok") or 0),
                "defects": defects.get(vin, []),
            }
        )

    materials: list[dict[str, Any]] = []
    suppliers: list[dict[str, Any]] = []
    try:
        materials = jac_graph.batch_material(lot_value)
        suppliers = jac_graph.batch_supplier(lot_value)
    except Exception:  # pragma: no cover
        pass

    total_vehicles = int(totals.get("vehicles") or 0) or len(vehicles)
    return {
        "lot": lot_value,
        "info": info,
        "chain": batch_chain(lot_value).get(lot_value, []),
        "vehicles": vehicles,
        "materials": materials,
        "suppliers": suppliers,
        "equipment": info["equipment"],
        "stats": {
            # 全量真值（与表格行数无关）
            "vehicles": total_vehicles,
            "nokVehicles": int(totals.get("nok_vehicles") or 0),
            "nokRecords": int(totals.get("nok_records") or 0),
            # 明细只给预算内的前 N 台，所以这两个数字要能让人看出是前缀
            "shown": len(vehicles),
            "truncated": len(vehicles) < total_vehicles,
            "defects": sum(len(x["defects"]) for x in vehicles),
            "defectsPartial": len(vehicles) < total_vehicles,
        },
        "generatedAt": fmt_time(now()),
    }


def by_vin(vin: str, *, hops: int = 3) -> dict[str, Any]:
    """单车完整追溯（``GET /api/v1/trace/{vin}``）。

    涂装参数记录走 MySQL（``batch_no`` 是权威批次），上下游关系走 Neo4j
    （物料 → 供应商 → 设备），两条来源在 ``steps`` 里汇成一条可读链路。
    """
    vin_value = (nn(vin) or "").strip()
    if not vin_value:
        raise bad_param("缺少 VIN")
    if len(vin_value) < 10:
        raise bad_param(f"VIN 长度不足：{vin_value}", hint="示例 LJ1S800P26M003641")

    depth = clamp_int(hops, 3, lo=1, hi=5)
    # 涂装 Paint* 图谱已下线；MySQL 是涂装追溯唯一事实源，图谱存在时仅作补充。
    try:
        graph = jac_graph.trace_vin(vin_value, hops=depth)
    except Exception:  # noqa: BLE001
        graph = {"vin": vin_value, "found": False}
    vehicle_meta = _vehicle_meta([vin_value]).get(vin_value)
    if not graph.get("found") and not vehicle_meta:
        raise not_found(f"VIN {vin_value} 不存在", hint="请从追溯首屏的车辆列表选择")

    rows = jac_db.query(
        "SELECT point_id, process_name, station_code, equipment_id, param_name, unit, ts, "
        "       measure_value, target_value, lower_limit, upper_limit, "
        "       status_code, error_code, batch_no "
        "FROM mes_paint_param_result WHERE vin = %s ORDER BY point_id",
        [vin_value],
        limit=200,
    )
    points = []
    for r in rows:
        meta = points_service.get_point(str(r["point_id"])) or {}
        points.append(
            {
                "point": str(r["point_id"]),
                "part": nn(r.get("param_name")) or meta.get("part"),
                "station": nn(r.get("station_code")) or meta.get("station"),
                "equipment": nn(r.get("equipment_id")) or meta.get("equipment"),
                "process": nn(r.get("process_name")),
                "unit": nn(r.get("unit")) or meta.get("unit"),
                "time": fmt_time(r.get("ts")),
                "value": round_or_none(as_float(r.get("measure_value")), 3),
                "target": round_or_none(as_float(r.get("target_value")), 3),
                "lsl": round_or_none(as_float(r.get("lower_limit")), 3),
                "usl": round_or_none(as_float(r.get("upper_limit")), 3),
                "status": nn(r.get("status_code")),
                "error": nn(r.get("error_code")),
                "lot": nn(r.get("batch_no")),
            }
        )

    defects = _defects_of([vin_value]).get(vin_value, [])
    lot_values = sorted({p["lot"] for p in points if p["lot"]})
    nok = [p for p in points if p["status"] == "NOK"]

    steps: list[dict[str, Any]] = [{"level": "车辆", "name": vin_value, "desc": "VIN"}]
    graph_batches = graph.get("batches") or []
    if graph_batches:
        for batch in graph_batches:
            steps.append(
                {
                    "level": "物料批次",
                    "name": nn(batch.get("lot")),
                    "desc": f"{nn(batch.get('material_no'))} · {nn(batch.get('quality_flag'))}",
                }
            )
    else:
        for lot_value in lot_values[:6]:
            steps.append({"level": "物料批次", "name": lot_value, "desc": "来源：MySQL 追溯结果"})
    for sup in graph.get("batch_suppliers") or []:
        steps.append(
            {
                "level": "供应商",
                "name": str(nn(sup.get("name")) or "").strip(),
                "desc": f"{nn(sup.get('level'))} · {nn(sup.get('code'))}",
            }
        )
    tools = sorted({p["equipment"] for p in points if p["equipment"]})
    for tool in tools[:6]:
        steps.append({"level": "设备", "name": tool, "desc": "涂装设备/工位"})
    for point in nok[:6]:
        steps.append(
            {
                "level": "异常点位",
                "name": point["point"],
                "desc": f"{point['status']} · {point['value']} {point.get('unit') or ''}（{point.get('error') or '—'}）",
            }
        )
    for defect in defects[:6]:
        steps.append({"level": "缺陷", "name": defect["code"], "desc": defect["desc"]})

    return {
        "vin": vin_value,
        "found": True,
        "hops": depth,
        "vehicle": graph.get("vehicle") or (
            {
                "vin": vin_value,
                "model": nn((vehicle_meta or {}).get("vehicle_model")),
                "color": nn((vehicle_meta or {}).get("color")),
                "config": nn((vehicle_meta or {}).get("config_name")),
                "produce_date": fmt_time((vehicle_meta or {}).get("produce_date")),
            } if vehicle_meta else None
        ),
        "lots": lot_values,
        "materials": graph.get("materials") or [],
        "suppliers": graph.get("batch_suppliers") or [],
        "defects": defects,
        "points": points,
        "equipment": tools,
        "steps": steps,
        "stats": {
            "points": len(points),
            "nok": len(nok),
            "defects": len(defects),
            "equipment": len(tools),
            "lots": len(lot_values),
        },
        "generatedAt": fmt_time(now()),
    }
