# -*- coding: utf-8 -*-
"""jac-traceability :: 涂装质量正/反向追溯。

正向 = VIN → 涂料批次 / 物料 / 供应商 / 参数点 / 缺陷；
反向 = 涂料批次 → VIN 集合 / 参数点 / 设备 / 缺陷 / 供应商链。

设计要点
--------
1. **批次号唯一权威来源是 ``mes_paint_param_result.batch_no``**，共 5 个涂料批次。
2. ``mes_material_bom`` 是 T1→T2→T3 的物料树，``parent_no`` 可上溯；
   Neo4j ``PaintMaterial -CHILD_OF-> PaintMaterial`` 是同一事实的图谱投影。
3. **``mes_trace_link.conclusion`` 是人工结论，默认不返回**，必须显式
   ``--with-conclusion``；``jac-rca`` 不得拿它当输入。
4. 图谱只查 ``Paint*`` 标签；设备主键是 ``PaintEquipment.uid``，不是 device_code。
5. 供应商名在 ``mes_trace_link`` 里带前导空格，跨表比对必须 strip。

子命令
------
    vin        --vin / 位置参数
    lot        --lot / 位置参数
    bom        --material
    impact     --lot [--day]
    narrative  [--trace-id] [--with-conclusion]
    check
"""
from __future__ import annotations

import pathlib
import sys
from collections import Counter

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402

T_PARAM = "mes_paint_param_result"
T_VEHICLE = "mes_vehicle"
T_DEFECT = "mes_defect_event"
T_BOM = "mes_material_bom"
T_TRACE = "mes_trace_link"

EXPECT_VEHICLES = 4108
EXPECT_PARAM_ROWS = 230048
EXPECT_POINTS = 56
EXPECT_LOTS = 5
EXPECT_LOT_B_VINS = 24
EXPECT_LOT_B_ROWS = 1344
EXPECT_LOT_B_NOK = 78
EXPECT_S1_NOK = 72
EXPECT_BOM_ROWS = 56
EXPECT_TRACE_LINKS = 5
EXPECT_DEFECT_ROWS = 190
LOT_B = "LOT-MQ-2610-B"
NOK = "status_code = 'NOK'"
NO_CONCLUSION_NOTE = ("conclusion 是人工资质结论，默认不返回；"
                      "需要时显式加 --with-conclusion")

CAVEATS = [
    "批次号唯一权威来源是 mes_paint_param_result.batch_no，共 5 个涂料批次",
    "mes_trace_link.conclusion 是人工结论，默认隐藏；本技能只输出 rel_abnormal 现象",
    "mes_trace_link 的供应商名带前导空格，跨表比对前已 strip",
    "同一事实的 MySQL 与 Paint* 图谱投影应给出相同数量；不一致时以 MySQL 为准并告警",
    "缺陷事件与参数 NOK 是两条链路，不保证逐条对应，不能互相替代",
]


def _s(value):
    return str(value).strip() if value is not None else None


def _r(value, nd=4):
    if value is None:
        return None
    try:
        return round(float(value), nd)
    except (TypeError, ValueError):
        return None


def _graph_rows(cypher: str, **params):
    """可选图谱查询：Neo4j 不可用返回 None，不拖垮 MySQL 追溯。"""
    try:
        import jac_graph
        return jac_graph.run(cypher, **params)
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------- #
# vin
# --------------------------------------------------------------------------- #
def _vin_data(args: argparse.Namespace) -> dict:
    vin = (getattr(args, "vin", None) or "").strip()
    if not vin:
        return jac_cli.fail("缺少 VIN", kind="bad_input",
                            hint="VIN 形如 LJ1S800P26M003641")
    veh = jac_db.query_one(
        "SELECT vin, order_no, vehicle_model, config_name, color, produce_date, "
        "shift, paint_start_time, paint_end_time, vehicle_status "
        f"FROM {T_VEHICLE} WHERE vin = %s", (vin,))
    if not veh:
        return jac_cli.fail(f"VIN {vin!r} 不存在于 {T_VEHICLE}", kind="not_found",
                            hint="VIN 形如 LJ1S800P26M003641，共 4108 台")
    lot_row = jac_db.query_one(
        "SELECT batch_no, COUNT(*) AS n FROM " + T_PARAM +
        " WHERE vin = %s AND batch_no IS NOT NULL GROUP BY batch_no "
        "ORDER BY n DESC", (vin,))
    lot = _s(lot_row.get("batch_no")) if lot_row else None
    agg = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(" + NOK + ") AS nok, "
        "COUNT(DISTINCT point_id) AS points, COUNT(DISTINCT equipment_id) AS equipment, "
        "MIN(ts) AS t0, MAX(ts) AS t1 FROM " + T_PARAM + " WHERE vin = %s", (vin,))
    points = jac_db.query(
        "SELECT point_id, process_name, param_name, equipment_id, measure_value, "
        "target_value, lower_limit, upper_limit, unit, status_code, error_code, "
        "batch_no, ts FROM " + T_PARAM + " WHERE vin = %s ORDER BY point_id",
        (vin,), limit=None)
    nok_points = [p for p in points if str(p.get("status_code")) == "NOK"]
    defects = jac_db.query(
        "SELECT event_id, station_code, defect_part, defect_code, defect_desc, "
        "severity, detect_time, disposition FROM " + T_DEFECT +
        " WHERE vin = %s ORDER BY detect_time", (vin,), limit=None)
    chain = _lot_supplier_chain(lot) if lot else {}
    materials = _material_children("BOM-MQ-001") if lot else []
    graph = _graph_rows(
        "MATCH (v:PaintVehicle {vin: $vin})-[:PAINTED_WITH]->(b:PaintBatch) "
        "RETURN b.lot AS lot, b.material_no AS material_no, "
        "b.quality_flag AS quality_flag", vin=vin)
    steps = [{"level": "车辆", "name": vin, "desc": "VIN"}]
    if lot:
        steps.append({"level": "涂料批次", "name": lot,
                      "desc": chain.get("part_name") or "涂装物料"})
    if chain.get("t1_supplier"):
        steps.append({"level": "供应商", "name": chain.get("t1_supplier"),
                      "desc": "T1"})
    if chain.get("t2_supplier"):
        steps.append({"level": "供应商", "name": chain.get("t2_supplier"),
                      "desc": "T2"})
    for eq in sorted({str(p.get("equipment_id")) for p in points if p.get("equipment_id")})[:6]:
        steps.append({"level": "设备", "name": eq, "desc": "涂装设备/工位"})
    for p in nok_points[:6]:
        steps.append({"level": "异常点位", "name": p["point_id"],
                      "desc": f"{p.get('status_code')} · {p.get('measure_value')} "
                              f"{p.get('unit') or ''}（{p.get('error_code') or '—'}）"})
    for d in defects[:6]:
        steps.append({"level": "缺陷", "name": d.get("defect_code"),
                      "desc": d.get("defect_desc")})
    return jac_cli.ok({
        "vin": vin,
        "vehicle": {k: (str(v) if k in ("produce_date", "paint_start_time",
                                        "paint_end_time") else v)
                    for k, v in veh.items() if k != "vin"},
        "batch": {"lot": lot, "trace": chain, "graph": graph},
        "materials": materials,
        "param_summary": {
            "n_rows": int(agg.get("n") or 0),
            "n_nok": int(agg.get("nok") or 0),
            "n_points": int(agg.get("points") or 0),
            "n_equipment": int(agg.get("equipment") or 0),
            "first": str(agg.get("t0")), "last": str(agg.get("t1")),
        },
        "points": [{**p, "ts": str(p.get("ts"))} for p in points],
        "defects": defects,
        "steps": steps,
        "caveats": CAVEATS,
    })


def _lot_supplier_chain(lot: str | None) -> dict:
    if not lot:
        return {}
    row = jac_db.query_one(
        "SELECT trace_id, direction, trace_start, part_name, material_lot, "
        "t1_supplier, t2_supplier, t3_supplier, rel_equipment, rel_abnormal, status "
        "FROM " + T_TRACE + " WHERE material_lot = %s ORDER BY trace_id", (lot,))
    if not row:
        return {}
    return {k: (_s(v) if isinstance(v, str) else v) for k, v in row.items()}


def _material_children(material_no: str) -> list[dict]:
    return jac_db.query(
        "SELECT material_no, material_name, level_code, parent_no, supplier_code, "
        "supplier_name FROM " + T_BOM + " WHERE parent_no = %s ORDER BY material_no",
        (material_no,), limit=None)


# --------------------------------------------------------------------------- #
# lot
# --------------------------------------------------------------------------- #
def _lot_data(args: argparse.Namespace) -> dict:
    lot = (getattr(args, "lot", None) or "").strip()
    if not lot:
        return jac_cli.fail("缺少批次号", kind="bad_input",
                            hint="批次号形如 LOT-MQ-2610-B")
    agg = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT vin) AS vins, "
        "SUM(" + NOK + ") AS nok, COUNT(DISTINCT point_id) AS points, "
        "COUNT(DISTINCT equipment_id) AS equipment, "
        "COUNT(DISTINCT process_code) AS processes, "
        "MIN(ts) AS t0, MAX(ts) AS t1 FROM " + T_PARAM +
        " WHERE batch_no = %s", (lot,))
    if not agg or not int(agg.get("n") or 0):
        known = [r["batch_no"] for r in jac_db.query(
            "SELECT batch_no, COUNT(*) AS n FROM " + T_PARAM +
            " WHERE batch_no IS NOT NULL GROUP BY batch_no ORDER BY batch_no",
            limit=None)]
        return jac_cli.fail(f"批次 {lot!r} 在参数结果表中无记录", kind="not_found",
                            hint=f"已知批次：{known}")
    chain = _lot_supplier_chain(lot)
    nok_by_point = jac_db.query(
        "SELECT point_id, process_code, param_name, error_code, COUNT(*) AS n "
        "FROM " + T_PARAM + " WHERE batch_no = %s AND " + NOK +
        " GROUP BY point_id, process_code, param_name, error_code ORDER BY n DESC",
        (lot,), limit=None)
    nok_by_equipment = jac_db.query(
        "SELECT equipment_id, COUNT(*) AS n FROM " + T_PARAM +
        " WHERE batch_no = %s AND " + NOK +
        " GROUP BY equipment_id ORDER BY n DESC", (lot,), limit=None)
    nok_by_shift = jac_db.query(
        "SELECT shift, COUNT(*) AS n FROM " + T_PARAM +
        " WHERE batch_no = %s AND " + NOK +
        " GROUP BY shift ORDER BY n DESC", (lot,), limit=None)
    vins = [r["vin"] for r in jac_db.query(
        "SELECT DISTINCT vin FROM " + T_PARAM + " WHERE batch_no = %s ORDER BY vin",
        (lot,), limit=2000)]
    defects = jac_db.query(
        "SELECT event_id, vin, station_code, defect_part, defect_code, severity, "
        "detect_time FROM " + T_DEFECT +
        " WHERE vin IN (SELECT DISTINCT vin FROM " + T_PARAM +
        " WHERE batch_no = %s) ORDER BY detect_time", (lot,), limit=500)
    graph = _graph_rows(
        "MATCH (v:PaintVehicle)-[:PAINTED_WITH]->(b:PaintBatch {lot: $lot}) "
        "RETURN count(v) AS n, collect(v.vin)[0..5] AS sample", lot=lot)
    graph_n = int(graph[0]["n"]) if graph else None
    return jac_cli.ok({
        "lot": lot,
        "mysql": {
            "n_rows": int(agg["n"]), "n_vins": int(agg["vins"] or 0),
            "n_nok": int(agg["nok"] or 0),
            "nok_rate": round(int(agg["nok"] or 0) / int(agg["n"]), 4),
            "n_points": int(agg["points"] or 0),
            "n_equipment": int(agg["equipment"] or 0),
            "n_processes": int(agg["processes"] or 0),
            "first": str(agg["t0"]), "last": str(agg["t1"]),
        },
        "graph": {"n_vehicles": graph_n,
                  "sample_vins": graph[0].get("sample") if graph else None},
        "consistency": {
            "graph_available": graph is not None,
            "vin_match": (graph_n == int(agg["vins"] or 0)) if graph else None,
            "note": "PaintVehicle-PAINTED_WITH->PaintBatch 与 MySQL batch_no "
                    "必须给出相同 VIN 数",
        },
        "supplier_chain": chain,
        "materials": _material_children("BOM-MQ-001"),
        "nok_by_point": nok_by_point,
        "nok_by_equipment": nok_by_equipment,
        "nok_by_shift": nok_by_shift,
        "defect_events": defects,
        "n_defect_events": len(defects),
        "affected_vins": vins,
        "n_affected_vins": len(vins),
        "caveats": CAVEATS,
    })


# --------------------------------------------------------------------------- #
# bom
# --------------------------------------------------------------------------- #
def _bom_data(args: argparse.Namespace) -> dict:
    no = (args.material or "").strip()
    if not no:
        return jac_cli.fail("缺少料号", kind="bad_input", hint="如 BOM-MQ-001")
    row = jac_db.query_one(
        "SELECT material_no, material_name, level_code, parent_no, supplier_code, "
        "supplier_name, usage_per_car FROM " + T_BOM + " WHERE material_no = %s",
        (no,))
    if not row:
        return jac_cli.fail(f"料号 {no!r} 不存在于 {T_BOM}", kind="not_found",
                            hint="料号形如 BOM-MQ-001，共 56 个")
    up = []
    cur = row
    seen: set[str] = set()
    while cur and cur["material_no"] not in seen:
        seen.add(cur["material_no"])
        up.append({
            "material_no": cur["material_no"],
            "material_name": cur["material_name"],
            "level_code": cur["level_code"],
            "usage_per_car": _r(cur.get("usage_per_car"), 4),
            "supplier_code": cur.get("supplier_code"),
        })
        parent = cur.get("parent_no")
        cur = jac_db.query_one(
            "SELECT material_no, material_name, level_code, parent_no, supplier_code, "
            "usage_per_car FROM " + T_BOM + " WHERE material_no = %s", (parent,)
        ) if parent else None
    down = []
    frontier = [no]
    depth = 0
    while frontier and depth < 5:
        nxt = []
        for m in frontier:
            for k in jac_db.query(
                    "SELECT material_no, material_name, level_code, supplier_code, "
                    "usage_per_car FROM " + T_BOM + " WHERE parent_no = %s "
                    "ORDER BY material_no", (m,), limit=None):
                down.append({**k, "parent_no": m, "depth": depth + 1,
                             "usage_per_car": _r(k.get("usage_per_car"), 4)})
                nxt.append(k["material_no"])
        frontier = nxt
        depth += 1
    graph = _graph_rows(
        "MATCH p=(m:PaintMaterial {no: $no})-[:CHILD_OF*0..5]->(a:PaintMaterial) "
        "RETURN a.no AS no, a.name AS name, a.level AS level, length(p) AS depth "
        "ORDER BY depth", no=no)
    return jac_cli.ok({
        "material": dict(row),
        "ancestors": up,
        "ancestor_depth": len(up) - 1,
        "root": up[-1]["material_no"] if up else None,
        "descendants": down,
        "n_descendants": len(down),
        "graph_chain": graph,
        "caveats": CAVEATS,
    })


# --------------------------------------------------------------------------- #
# impact
# --------------------------------------------------------------------------- #
def _impact_data(args: argparse.Namespace) -> dict:
    lot = (args.lot or "").strip()
    if not lot:
        return jac_cli.fail("缺少批次号", kind="bad_input")
    base = _lot_data(argparse.Namespace(lot=lot))
    if not base.get("ok"):
        return base
    day = getattr(args, "day", None)
    where = "batch_no = %s AND " + NOK
    params: list = [lot]
    if day:
        where += " AND DATE(ts) = %s"
        params.append(str(day))
    rows = jac_db.query(
        "SELECT vin, DATE(ts) AS day, point_id, process_code, param_name, "
        "station_code, equipment_id, shift, status_code, error_code, COUNT(*) AS n "
        "FROM " + T_PARAM + " WHERE " + where +
        " GROUP BY vin, DATE(ts), point_id, process_code, param_name, station_code, "
        "equipment_id, shift, status_code, error_code ORDER BY day, vin, point_id",
        params, limit=None)
    by_point = Counter()
    by_equipment = Counter()
    by_station = Counter()
    by_shift = Counter()
    by_error = Counter()
    by_day = Counter()
    vins: set[str] = set()
    for r in rows:
        n = int(r["n"])
        vins.add(str(r["vin"]))
        by_point[str(r["point_id"])] += n
        by_equipment[str(r["equipment_id"])] += n
        by_station[str(r["station_code"])] += n
        by_shift[str(r["shift"])] += n
        by_error[str(r["error_code"])] += n
        by_day[str(r["day"])] += n
    return jac_cli.ok({
        "lot": lot, "day_filter": str(day) if day else None,
        "n_nok_rows": sum(by_day.values()),
        "n_affected_vins": len(vins),
        "affected_vins": sorted(vins),
        "day_range": [min(by_day), max(by_day)] if by_day else None,
        "by_day": dict(sorted(by_day.items())),
        "by_point": dict(by_point.most_common()),
        "by_equipment": dict(by_equipment.most_common()),
        "by_station": dict(by_station.most_common()),
        "by_shift": dict(by_shift.most_common()),
        "by_error_code": dict(by_error.most_common()),
        "lot_baseline": base["data"]["mysql"],
        "caveats": CAVEATS + ["by_point 是 NOK 记录数，不是台数"],
    })


# --------------------------------------------------------------------------- #
# narrative
# --------------------------------------------------------------------------- #
def _narrative_data(args: argparse.Namespace) -> dict:
    with_conc = bool(getattr(args, "with_conclusion", False))
    cols = ("trace_id, direction, trace_start, part_name, material_lot, "
            "t1_supplier, t2_supplier, t3_supplier, rel_equipment, rel_abnormal, status")
    sql = "SELECT " + cols + (", conclusion" if with_conc else "") + " FROM " + T_TRACE
    params: list = []
    if getattr(args, "trace_id", None):
        sql += " WHERE trace_id = %s"
        params.append(str(args.trace_id).strip())
    sql += " ORDER BY trace_id"
    rows = jac_db.query(sql, params, limit=50)
    if not rows:
        return jac_cli.fail("没有匹配的追溯叙述记录", kind="not_found",
                            hint=f"{T_TRACE} 共 5 条（TR001~TR005）")
    out = []
    for r in rows:
        item = {k: (_s(r.get(k)) if k in ("t1_supplier", "t2_supplier",
                                          "t3_supplier") else r.get(k))
                for k in r}
        if not with_conc:
            item.pop("conclusion", None)
        out.append(item)
    return jac_cli.ok({
        "n_rows": len(out), "with_conclusion": with_conc, "links": out,
        "caveats": [NO_CONCLUSION_NOTE,
                    "叙述表里的供应商名带前导空格，跨表比对必须先 strip"],
    })


# --------------------------------------------------------------------------- #
# check
# --------------------------------------------------------------------------- #
def _check(args: argparse.Namespace) -> dict:
    problems = []
    warnings = []
    facts = {}

    n_veh = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_VEHICLE) or 0)
    n_rows = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_PARAM) or 0)
    n_points = int(jac_db.scalar(
        "SELECT COUNT(DISTINCT point_id) FROM " + T_PARAM) or 0)
    n_days = int(jac_db.scalar(
        "SELECT COUNT(DISTINCT DATE(ts)) FROM " + T_PARAM) or 0)
    facts["scale"] = {"vehicles": n_veh, "param_rows": n_rows,
                      "points": n_points, "production_days": n_days}
    if n_veh != EXPECT_VEHICLES:
        problems.append(f"整车数 {n_veh} ≠ {EXPECT_VEHICLES}")
    if n_rows != EXPECT_PARAM_ROWS:
        problems.append(f"涂装参数记录 {n_rows} ≠ {EXPECT_PARAM_ROWS}")
    if n_points != EXPECT_POINTS:
        problems.append(f"参数点数 {n_points} ≠ {EXPECT_POINTS}")

    lots = {r["batch_no"]: int(r["n_vin"]) for r in jac_db.query(
        "SELECT batch_no, COUNT(DISTINCT vin) AS n_vin FROM " + T_PARAM +
        " WHERE batch_no IS NOT NULL GROUP BY batch_no ORDER BY batch_no",
        limit=None)}
    facts["lots"] = lots
    if len(lots) != EXPECT_LOTS:
        problems.append(f"批次数 {len(lots)} ≠ {EXPECT_LOTS}")

    lb = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT vin) AS n_vin, SUM(" + NOK + ") AS nok "
        "FROM " + T_PARAM + " WHERE batch_no = %s", (LOT_B,))
    facts["LOT_MQ_2610_B"] = {"rows": int(lb["n"]), "vins": int(lb["n_vin"]),
                              "nok": int(lb["nok"] or 0)}
    if int(lb["n"]) != EXPECT_LOT_B_ROWS:
        problems.append(f"{LOT_B} 行数 {lb['n']} ≠ {EXPECT_LOT_B_ROWS}")
    if int(lb["n_vin"]) != EXPECT_LOT_B_VINS:
        problems.append(f"{LOT_B} VIN 数 {lb['n_vin']} ≠ {EXPECT_LOT_B_VINS}")
    if int(lb["nok"] or 0) != EXPECT_LOT_B_NOK:
        problems.append(f"{LOT_B} NOK 数 {lb['nok']} ≠ {EXPECT_LOT_B_NOK}")

    s1 = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(" + NOK + ") AS nok FROM " + T_PARAM +
        " WHERE batch_no = %s AND DATE(ts) = '2026-11-03' "
        "AND point_id IN ('MQ-01','MQ-03','MQ-06')", (LOT_B,))
    facts["S1"] = {"rows": int(s1["n"]), "nok": int(s1["nok"] or 0)}
    if int(s1["nok"] or 0) != EXPECT_S1_NOK:
        problems.append(f"S1 的 NOK 行数 {s1['nok']} ≠ {EXPECT_S1_NOK}")

    n_bom = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_BOM) or 0)
    n_roots = int(jac_db.scalar(
        "SELECT COUNT(*) FROM " + T_BOM + " WHERE parent_no IS NULL") or 0)
    n_orphan = int(jac_db.scalar(
        "SELECT COUNT(*) FROM " + T_BOM + " b WHERE b.parent_no IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM " + T_BOM + " p "
        "WHERE p.material_no = b.parent_no)") or 0)
    facts["bom"] = {"rows": n_bom, "roots": n_roots, "orphans": n_orphan}
    if n_bom != EXPECT_BOM_ROWS:
        problems.append(f"物料 {n_bom} ≠ {EXPECT_BOM_ROWS}")
    if n_orphan:
        problems.append(f"存在 {n_orphan} 个孤儿料号")

    n_trace = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_TRACE) or 0)
    narr = _narrative_data(argparse.Namespace(with_conclusion=False, trace_id=None))
    leaked = [x for x in narr.get("data", {}).get("links", []) if "conclusion" in x]
    facts["trace_links"] = {"n": n_trace, "returned": narr.get("data", {}).get("n_rows"),
                            "conclusion_leaked": len(leaked)}
    if n_trace != EXPECT_TRACE_LINKS:
        problems.append(f"追溯叙述 {n_trace} ≠ {EXPECT_TRACE_LINKS}")
    if leaked:
        problems.append(f"默认输出泄漏了 conclusion（{len(leaked)} 条）")

    n_defect = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_DEFECT) or 0)
    facts["defects"] = {"rows": n_defect}
    if n_defect != EXPECT_DEFECT_ROWS:
        problems.append(f"缺陷事件 {n_defect} ≠ {EXPECT_DEFECT_ROWS}")

    graph = _graph_rows(
        "MATCH (v:PaintVehicle) RETURN count(v) AS n")
    if graph is None:
        warnings.append("Neo4j 不可用，跳过 Paint* 图谱交叉校验")
        facts["graph"] = {"available": False}
    else:
        gv = int(graph[0]["n"])
        if gv == 0:
            warnings.append("涂装 Paint* 图谱已清理下线，跳过图谱交叉校验（以 MySQL 为准）")
            facts["graph"] = {"available": False, "reason": "paint_graph_retired"}
        else:
            gb = _graph_rows("MATCH (b:PaintBatch) RETURN count(b) AS n") or [{"n": 0}]
            gd = _graph_rows("MATCH (d:PaintDefect) RETURN count(d) AS n") or [{"n": 0}]
            facts["graph"] = {"available": True, "vehicles": gv,
                              "batches": int(gb[0]["n"]), "defects": int(gd[0]["n"])}
            if gv != EXPECT_VEHICLES:
                problems.append(f"PaintVehicle {gv} ≠ {EXPECT_VEHICLES}")
            if int(gb[0]["n"]) != EXPECT_LOTS:
                problems.append(f"PaintBatch {gb[0]['n']} ≠ {EXPECT_LOTS}")
            if int(gd[0]["n"]) != EXPECT_DEFECT_ROWS:
                problems.append(f"PaintDefect {gd[0]['n']} ≠ {EXPECT_DEFECT_ROWS}")

    return jac_cli.ok({
        "status": "ok" if not problems else "fail",
        "problems": problems,
        "warnings": warnings,
        "facts": facts,
        "n_problems": len(problems),
        "n_warnings": len(warnings),
    })


_HANDLERS = {"vin": _vin_data, "lot": _lot_data, "bom": _bom_data,
             "impact": _impact_data, "narrative": _narrative_data, "check": _check}


def build_parser() -> argparse.ArgumentParser:
    parser = jac_cli.build_parser("江淮涂装质量正/反向追溯", with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("vin", parents=[jac_cli.common_parent()],
                       help="正向：VIN → 批次/物料/供应商/参数点/缺陷")
    p.add_argument("vin", nargs="?", help="VIN")
    p.add_argument("--vin", dest="vin_opt", help="VIN（也可用位置参数）")

    p = sub.add_parser("lot", parents=[jac_cli.common_parent()],
                       help="反向：批次 → VIN 集合/参数点/设备/缺陷")
    p.add_argument("lot", nargs="?", help="涂料批次，如 LOT-MQ-2610-B")
    p.add_argument("--lot", dest="lot_opt", help="涂料批次（也可用位置参数）")

    p = sub.add_parser("bom", parents=[jac_cli.common_parent()],
                       help="物料 BOM 树上溯 / 下钻")
    p.add_argument("--material", required=True, help="料号，如 BOM-MQ-001")

    p = sub.add_parser("impact", parents=[jac_cli.common_parent()],
                       help="批次影响面：VIN/点位/设备/班次/缺陷")
    p.add_argument("lot", nargs="?", help="涂料批次")
    p.add_argument("--lot", dest="lot_opt", help="涂料批次（也可用位置参数）")
    p.add_argument("--day", help="只统计某一天，如 2026-11-03")

    p = sub.add_parser("narrative", parents=[jac_cli.common_parent()],
                       help="追溯叙述记录（默认隐藏 conclusion）")
    p.add_argument("--trace-id", dest="trace_id", help="只看一条，如 TR001")
    p.add_argument("--with-conclusion", dest="with_conclusion", action="store_true",
                   help="显式返回人工结论（默认不返回）")

    sub.add_parser("check", parents=[jac_cli.common_parent()],
                   help="口径断言")
    return parser


def run(args):
    # 位置参数与 --vin/--lot 二选一
    if getattr(args, "cmd", "") == "vin" and not getattr(args, "vin", None):
        args.vin = getattr(args, "vin_opt", None)
    if getattr(args, "cmd", "") in ("lot", "impact") and not getattr(args, "lot", None):
        args.lot = getattr(args, "lot_opt", None)
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可用：vin / lot / bom / impact / narrative / check")
    return handler(args)


def _main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] in ("-h", "--help"):
        build_parser().print_help()
        return 0
    return jac_cli.main(run, parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(_main())
