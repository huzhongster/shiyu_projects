# -*- coding: utf-8 -*-
"""jac-traceability :: scripts/main.py —— 正/反向追溯：VIN ↔ 批次 ↔ 料号 ↔ 工序 ↔ 缺陷。

设计要点
--------
1. **正向 = VIN → 批次/料号/供应商/缺陷；反向 = 批次/料号 → VIN 集合。**
   两个方向都同时走 MySQL 与 Neo4j，互为校验。
2. Neo4j 的 `Material-[:CHILD_OF]->Material` 有 52 条，**是唯一没被其它技能遍历过的关系**，
   `bom` 子命令专门把它打通（MySQL 侧用 `mes_material_bom.parent_no` 对照）。
3. **`mes_trace_link.conclusion` 是人工写的结论，属于答案泄漏源**，默认不返回，
   必须显式 `--with-conclusion` 才吐。
4. `Batch-[:OF_MATERIAL]->Material` 只有 5 条，且**5 个批次全挂同一个料号
   `BOM-LF-203`（左前车门锁体螺栓M6）** —— 这是造数产物，不能用它定位车门方位。
5. 名称字段里**没有内部空格**（终端看到的空格是 CJK 双宽字形显示假象），
   但 `mes_trace_link` 的供应商名**有前导空格**，跨表比对必须 `.strip()`。

子命令
------
vin        正向追溯：一个 VIN 的批次、料号、供应商、缺陷、拧紧明细
lot        反向追溯：一个批次的 VIN 集合、料号、供应商、NOK 分布
bom        料号 BOM 树上溯 / 下钻（Neo4j CHILD_OF + MySQL parent_no 对照）
impact     批次影响面：受影响 VIN / 点位 / 工位 / 工具 / 班次 / 日期
narrative  追溯叙述记录（默认隐藏 conclusion）
check      8 条口径断言（TRC-01 ~ TRC-08）
"""
from __future__ import annotations

import sys
import pathlib

_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402
import jac_graph  # noqa: E402

T_TIGHT = "mes_tightening_result"
T_DEFECT = "mes_defect_event"
T_VEHICLE = "mes_vehicle"
T_BOM = "mes_material_bom"
T_TRACE = "mes_trace_link"
T_ROUTE = "mes_process_route"

EXPECT_VEHICLES = 4108
EXPECT_TIGHTENING = 230048
EXPECT_LOTS = 5
EXPECT_LOT_B_VINS = 26
EXPECT_LOT_B_ROWS = 1456
EXPECT_LOT_B_NOK = 77
EXPECT_LOT_B_1103_NOK = 72
EXPECT_TRACE_LINKS = 5
EXPECT_CHILD_OF = 52
EXPECT_OF_MATERIAL = 5
EXPECT_INSTALLED_AT = 24
EXPECT_EQUIPMENT_NODES = 26
EXPECT_DEFECT_ROWS = 190
EXPECT_DEFECT_HIGH = 103
LOT_B = "LOT-2610-B"
BATCH_MATERIAL = "BOM-LF-203"
SHARED_MATERIAL_WARNING = (
    "5 个批次在图上全部挂同一个料号 BOM-LF-203（左前车门锁体螺栓M6），"
    "这是造数产物，不能用它判断车门方位")
NO_CONCLUSION_NOTE = "conclusion 字段是人工结论，默认不返回；需要时显式加 --with-conclusion"
NOK = "status_code <> 'OK'"
HIDDEN_FIELDS = ("conclusion",)


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
def _r(x, n=4):
    if x is None:
        return None
    try:
        return round(float(x), n)
    except (TypeError, ValueError):
        return None


def _strip(s):
    return str(s).strip() if s is not None else None


def _cypher(q, **params):
    return jac_graph.run(q, **params)


def _lot_of_vin(vin):
    rows = _cypher(
        "MATCH (v:Vehicle {vin: $vin})-[:ASSEMBLED_WITH]->(b:Batch) "
        "RETURN b.lot AS lot, b.material_no AS material_no,"
        " b.supplier_code AS supplier_code, b.quality_flag AS quality_flag", vin=vin)
    return rows[0] if rows else None


def _material_chain(material_no, depth=4):
    """沿 CHILD_OF 向上找祖先（含自身）。"""
    rows = _cypher(
        "MATCH p=(m:Material {no: $no})-[:CHILD_OF*0.." + str(int(depth)) + "]->(a:Material) "
        "RETURN a.no AS no, a.name AS name, a.level AS level, length(p) AS depth "
        "ORDER BY depth", no=material_no)
    return rows


# --------------------------------------------------------------------------
# vin 正向追溯
# --------------------------------------------------------------------------
def _vin_data(args):
    vin = str(args.vin).strip()
    veh = jac_db.query_one(
        "SELECT vin, order_no, vehicle_model, config_name, color, produce_date,"
        " shift, vehicle_status FROM " + T_VEHICLE + " WHERE vin = %s", [vin])
    if not veh:
        return jac_cli.fail(f"VIN {vin!r} 不存在于 {T_VEHICLE}", kind="not_found",
                            hint="VIN 形如 LJ1S800A26M003641，共 4108 台")
    batch = _lot_of_vin(vin) or {}
    material_no = batch.get("material_no")
    chain = _material_chain(material_no) if material_no else []
    suppliers = []
    if material_no:
        suppliers = [_strip(r["code"]) for r in _cypher(
            "MATCH (m:Material {no: $no})-[:SUPPLIED_BY]->(s:Supplier) "
            "RETURN s.code AS code ORDER BY code", no=material_no)]
    defects = _cypher(
        "MATCH (d:Defect)-[:OCCURRED_ON]->(v:Vehicle {vin: $vin}) "
        "RETURN d.code AS code, d.desc AS desc, d.severity AS severity "
        "ORDER BY code", vin=vin)
    tight = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(" + NOK + ") AS nok,"
        " COUNT(DISTINCT point_id) AS n_points, COUNT(DISTINCT tool_id) AS n_tools,"
        " MIN(ts) AS first_ts, MAX(ts) AS last_ts,"
        " GROUP_CONCAT(DISTINCT bolt_lot) AS lots,"
        " GROUP_CONCAT(DISTINCT station_code) AS stations"
        " FROM " + T_TIGHT + " WHERE vin = %s", [vin])
    nok_points = jac_db.query(
        "SELECT point_id, part_name, tool_id, status_code, COUNT(*) AS n"
        " FROM " + T_TIGHT + " WHERE vin = %s AND " + NOK +
        " GROUP BY point_id, part_name, tool_id, status_code"
        " ORDER BY n DESC", [vin])
    defect_events = jac_db.query(
        "SELECT event_id, station_code, defect_part, defect_code, defect_desc,"
        " severity, detect_time, disposition FROM " + T_DEFECT +
        " WHERE vin = %s ORDER BY detect_time", [vin])
    return jac_cli.ok({
        "vin": vin,
        "vehicle": {k: (str(v) if k == "produce_date" else v) for k, v in veh.items() if k != "vin"},
        "batch": {
            "lot": batch.get("lot"),
            "material_no": material_no,
            "quality_flag": batch.get("quality_flag"),
            "supplier_code": _strip(batch.get("supplier_code")),
        },
        "bom_chain": chain,
        "suppliers": suppliers,
        "defects_in_graph": defects,
        "defect_events": defect_events,
        "tightening": {
            "n_rows": int(tight["n"]) if tight else 0,
            "n_nok": int(tight["nok"] or 0) if tight else 0,
            "n_points": int(tight["n_points"] or 0) if tight else 0,
            "n_tools": int(tight["n_tools"] or 0) if tight else 0,
            "first_ts": str(tight["first_ts"]) if tight and tight["first_ts"] else None,
            "last_ts": str(tight["last_ts"]) if tight and tight["last_ts"] else None,
            "bolt_lots": (tight["lots"] or "").split(",") if tight else [],
            "stations": (tight["stations"] or "").split(",") if tight else [],
        },
        "nok_points": nok_points,
        "caveats": [
            "n_nok 统计的是全部拧紧点位，不等于缺陷工位数",
            "图上的 Defect 节点与 mes_defect_event 是同一批事实的两个投影",
        ],
    })


def _vin(args):
    return _vin_data(args)


# --------------------------------------------------------------------------
# lot 反向追溯
# --------------------------------------------------------------------------
def _lot_data(args):
    lot = str(args.lot).strip()
    agg = jac_db.query_one(
        "SELECT COUNT(*) AS n_rows, COUNT(DISTINCT vin) AS n_vin,"
        " SUM(" + NOK + ") AS nok, COUNT(DISTINCT point_id) AS n_points,"
        " COUNT(DISTINCT tool_id) AS n_tools, COUNT(DISTINCT station_code) AS n_stations,"
        " MIN(DATE(ts)) AS first_day, MAX(DATE(ts)) AS last_day"
        " FROM " + T_TIGHT + " WHERE bolt_lot = %s", [lot])
    if not agg or not agg["n_rows"]:
        return jac_cli.fail(f"批次 {lot!r} 在 {T_TIGHT}.bolt_lot 中无记录",
                            kind="not_found",
                            hint="已知批次：LOT-2608-A / LOT-2609-A / LOT-2610-A / "
                                 "LOT-2610-B / LOT-2610-C")
    graph_veh = _cypher(
        "MATCH (v:Vehicle)-[:ASSEMBLED_WITH]->(b:Batch {lot: $lot}) "
        "RETURN count(v) AS n, collect(v.vin)[0..5] AS sample", lot=lot)
    g = graph_veh[0] if graph_veh else {"n": 0, "sample": []}
    bmat = _cypher(
        "MATCH (b:Batch {lot: $lot})-[:PRODUCED_BY]->(s:Supplier) "
        "RETURN s.code AS supplier_code, s.name AS supplier_name, s.level AS level",
        lot=lot)
    mat = _cypher(
        "MATCH (b:Batch {lot: $lot})-[:OF_MATERIAL]->(m:Material) "
        "RETURN m.no AS no, m.name AS name, m.level AS level", lot=lot)
    material_no = mat[0]["no"] if mat else None
    children = jac_db.query(
        "SELECT material_no, material_name, level_code, supplier_code, usage_per_car"
        " FROM " + T_BOM + " WHERE parent_no = %s ORDER BY material_no", [material_no]
    ) if material_no else []
    nok_by_part = jac_db.query(
        "SELECT part_name, COUNT(*) AS n FROM " + T_TIGHT +
        " WHERE bolt_lot = %s AND " + NOK + " GROUP BY part_name ORDER BY n DESC", [lot])
    nok_by_day = jac_db.query(
        "SELECT DATE(ts) AS day, COUNT(*) AS n FROM " + T_TIGHT +
        " WHERE bolt_lot = %s AND " + NOK + " GROUP BY DATE(ts) ORDER BY day", [lot])
    affected = jac_db.query(
        "SELECT vin, COUNT(*) AS n_nok FROM " + T_TIGHT +
        " WHERE bolt_lot = %s AND " + NOK + " GROUP BY vin ORDER BY vin", [lot])
    data = {
        "lot": lot,
        "mysql": {
            "n_rows": int(agg["n_rows"]),
            "n_vin": int(agg["n_vin"]),
            "n_nok": int(agg["nok"] or 0),
            "n_points": int(agg["n_points"] or 0),
            "n_tools": int(agg["n_tools"] or 0),
            "n_stations": int(agg["n_stations"] or 0),
            "first_day": str(agg["first_day"]) if agg["first_day"] else None,
            "last_day": str(agg["last_day"]) if agg["last_day"] else None,
        },
        "graph": {"n_vehicles": int(g["n"]), "sample_vins": g.get("sample")},
        "consistency": {
            "vin_match": int(g["n"]) == int(agg["n_vin"]),
            "note": "图上 ASSEMBLED_WITH 与 MySQL 的 bolt_lot 必须给出相同的 VIN 数",
        },
        "supplier": {
            "code": _strip(bmat[0]["supplier_code"]) if bmat else None,
            "name": _strip(bmat[0]["supplier_name"]) if bmat else None,
            "level": bmat[0]["level"] if bmat else None,
        },
        "material": {
            "no": material_no,
            "name": mat[0]["name"] if mat else None,
            "level": mat[0]["level"] if mat else None,
        },
        "bom_children": children,
        "nok_by_part": nok_by_part,
        "nok_by_day": nok_by_day,
        "affected_vins": [a["vin"] for a in affected],
        "n_affected_vins": len(affected),
        "caveats": [
            SHARED_MATERIAL_WARNING,
            "n_nok 是该批次全部 56 个拧紧点位的 NOK 合计，不是一个故事的受影响面",
        ],
    }
    return jac_cli.ok(data)


def _lot(args):
    return _lot_data(args)


# --------------------------------------------------------------------------
# bom
# --------------------------------------------------------------------------
def _bom_data(args):
    no = str(args.material).strip()
    row = jac_db.query_one(
        "SELECT material_no, material_name, level_code, parent_no, supplier_code,"
        " usage_per_car FROM " + T_BOM + " WHERE material_no = %s", [no])
    if not row:
        return jac_cli.fail(f"料号 {no!r} 不存在于 {T_BOM}", kind="not_found",
                            hint="料号形如 BOM-LF-203，共 56 个")
    up = []
    cur = row
    seen = set()
    while cur and cur["material_no"] not in seen:
        seen.add(cur["material_no"])
        up.append({
            "material_no": cur["material_no"],
            "material_name": cur["material_name"],
            "level_code": cur["level_code"],
            "usage_per_car": _r(cur["usage_per_car"], 2),
            "supplier_code": cur["supplier_code"],
        })
        parent = cur["parent_no"]
        cur = jac_db.query_one(
            "SELECT material_no, material_name, level_code, parent_no, supplier_code,"
            " usage_per_car FROM " + T_BOM + " WHERE material_no = %s", [parent]
        ) if parent else None
    down = []
    frontier = [no]
    depth = 0
    while frontier and depth < 5:
        nxt = []
        for m in frontier:
            kids = jac_db.query(
                "SELECT material_no, material_name, level_code, supplier_code,"
                " usage_per_car FROM " + T_BOM + " WHERE parent_no = %s"
                " ORDER BY material_no", [m])
            for k in kids:
                down.append({**k, "parent_no": m, "depth": depth + 1,
                             "usage_per_car": _r(k["usage_per_car"], 2)})
                nxt.append(k["material_no"])
        frontier = nxt
        depth += 1
    graph_chain = _material_chain(no)
    points = []
    if row["material_name"]:
        for alias, group in (("铰链", "铰链"), ("锁体", "锁体"), ("锁芯", "锁体"),
                             ("升降器", "升降器"), ("升降电机", "升降器"),
                             ("限位器", "限位器"), ("防撞梁", "防撞梁加强板")):
            if alias in row["material_name"]:
                points = jac_db.query(
                    "SELECT point_id, part_name, station_code, tool_id, criticality"
                    " FROM " + T_ROUTE + " WHERE part_name LIKE %s ORDER BY point_id",
                    [group + "%"])
                break
    return jac_cli.ok({
        "material": {
            "material_no": row["material_no"],
            "material_name": row["material_name"],
            "level_code": row["level_code"],
            "parent_no": row["parent_no"],
            "supplier_code": row["supplier_code"],
            "usage_per_car": _r(row["usage_per_car"], 2),
        },
        "ancestors": up,
        "ancestor_depth": len(up) - 1,
        "root": up[-1]["material_no"] if up else None,
        "descendants": down,
        "n_descendants": len(down),
        "graph_chain": graph_chain,
        "route_points": points,
        "n_route_points": len(points),
        "caveats": [
            "上溯走 MySQL 的 parent_no 并同时用 Neo4j CHILD_OF 对照",
            "usage_per_car 是单车的用量，不是库存",
        ],
    })


def _bom(args):
    return _bom_data(args)


# --------------------------------------------------------------------------
# impact
# --------------------------------------------------------------------------
def _impact_data(args):
    lot = str(args.lot).strip()
    base = _lot_data(argparse.Namespace(lot=lot))
    if not base.get("ok"):
        return base
    d = base["data"]
    day = getattr(args, "day", None)
    where = "bolt_lot = %s AND " + NOK
    params = [lot]
    if day:
        where += " AND DATE(ts) = %s"
        params.append(str(day))
    rows = jac_db.query(
        "SELECT vin, DATE(ts) AS day, point_id, part_name, station_code, tool_id,"
        " shift, status_code, error_code, COUNT(*) AS n"
        " FROM " + T_TIGHT + " WHERE " + where +
        " GROUP BY vin, DATE(ts), point_id, part_name, station_code, tool_id,"
        " shift, status_code, error_code ORDER BY day, vin, point_id", params)
    by_point = Counter()
    by_station = Counter()
    by_tool = Counter()
    by_shift = Counter()
    by_error = Counter()
    by_day = Counter()
    vins = set()
    for r in rows:
        n = int(r["n"])
        vins.add(r["vin"])
        by_point[r["point_id"]] += n
        by_station[r["station_code"]] += n
        by_tool[r["tool_id"]] += n
        by_shift[r["shift"]] += n
        by_error[r["error_code"]] += n
        by_day[str(r["day"])] += n
    days = sorted(by_day)
    defects = []
    if days:
        defects = jac_db.query(
            "SELECT event_id, vin, station_code, defect_part, defect_code, severity,"
            " detect_time FROM " + T_DEFECT +
            " WHERE DATE(detect_time) BETWEEN %s AND %s ORDER BY detect_time",
            [days[0], days[-1]])
    routes = jac_db.query(
        "SELECT point_id, part_name, station_code, tool_id, target_torque, criticality"
        " FROM " + T_ROUTE + " WHERE point_id IN ("
        + ",".join(["%s"] * len(by_point) if by_point else ["NULL"]) + ")"
        " ORDER BY point_id", list(by_point) if by_point else [])
    return jac_cli.ok({
        "lot": lot,
        "day_filter": str(day) if day else None,
        "n_nok_rows": sum(by_day.values()),
        "n_affected_vins": len(vins),
        "affected_vins": sorted(vins),
        "day_range": [days[0], days[-1]] if days else None,
        "by_day": dict(sorted(by_day.items())),
        "by_point": dict(by_point.most_common()),
        "by_station": dict(by_station.most_common()),
        "by_tool": dict(by_tool.most_common()),
        "by_shift": dict(by_shift.most_common()),
        "by_error_code": dict(by_error.most_common()),
        "route_points": routes,
        "defect_events_in_window": defects,
        "lot_baseline": d["mysql"],
        "caveats": [
            SHARED_MATERIAL_WARNING,
            "defect_events_in_window 按影响面日期区间取，不等于全部由该批次引起",
            "by_point 的计数是 NOK 记录数，不是台数",
        ],
    })


def _impact(args):
    return _impact_data(args)


# --------------------------------------------------------------------------
# narrative
# --------------------------------------------------------------------------
def _narrative_data(args):
    cols = ("trace_id, direction, trace_start, part_name, material_lot,"
            " t1_supplier, t2_supplier, t3_supplier, rel_equipment, rel_abnormal,"
            " status")
    with_conc = bool(getattr(args, "with_conclusion", False))
    sql = "SELECT " + cols + ((", conclusion" if with_conc else "")) + " FROM " + T_TRACE
    params = []
    if getattr(args, "trace_id", None):
        sql += " WHERE trace_id = %s"
        params.append(str(args.trace_id).strip())
    sql += " ORDER BY trace_id"
    rows = jac_db.query(sql, params)
    if not rows:
        return jac_cli.fail("没有匹配的追溯叙述记录", kind="not_found",
                            hint=f"{T_TRACE} 共 5 条（TR001~TR005）")
    out = []
    for r in rows:
        item = {k: (_strip(r.get(k)) if k in ("t1_supplier", "t2_supplier", "t3_supplier")
                    else r.get(k)) for k in r}
        if not with_conc:
            for f in HIDDEN_FIELDS:
                item.pop(f, None)
        out.append(item)
    return jac_cli.ok({
        "n_rows": len(out),
        "with_conclusion": with_conc,
        "links": out,
        "caveats": [NO_CONCLUSION_NOTE,
                    "叙述表里的供应商名带前导空格，跨表比对必须先 strip"],
    })


def _narrative(args):
    return _narrative_data(args)


# --------------------------------------------------------------------------
# check
# --------------------------------------------------------------------------
def _check(args):
    problems = []
    warnings = []
    facts = {}

    # TRC-01 两个投影的规模一致
    mysql_veh = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_VEHICLE) or 0)
    graph_veh = int((_cypher("MATCH (v:Vehicle) RETURN count(v) AS n") or [{"n": 0}])[0]["n"])
    mysql_tight = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_TIGHT) or 0)
    graph_asm = int((_cypher("MATCH ()-[r:ASSEMBLED_WITH]->() RETURN count(r) AS n")
                     or [{"n": 0}])[0]["n"])
    facts["TRC-01"] = {"mysql_vehicles": mysql_veh, "graph_vehicles": graph_veh,
                       "mysql_tightening": mysql_tight, "graph_assembled_with": graph_asm,
                       "never_sum": mysql_tight + graph_asm}
    if mysql_veh != EXPECT_VEHICLES or graph_veh != EXPECT_VEHICLES:
        problems.append(f"TRC-01 VIN 数 {mysql_veh}/{graph_veh} ≠ {EXPECT_VEHICLES}")
    if graph_asm != mysql_veh:
        problems.append(f"TRC-01 ASSEMBLED_WITH {graph_asm} ≠ 整车数 {mysql_veh}")
    if mysql_tight != EXPECT_TIGHTENING:
        problems.append(f"TRC-01 拧紧记录 {mysql_tight} ≠ {EXPECT_TIGHTENING}")

    # TRC-02 五个批次的 VIN 分布与 MySQL 完全一致
    g_lots = {r["lot"]: int(r["n"]) for r in _cypher(
        "MATCH (v:Vehicle)-[:ASSEMBLED_WITH]->(b:Batch) "
        "RETURN b.lot AS lot, count(v) AS n ORDER BY lot")}
    m_lots = {r["bolt_lot"]: int(r["n_vin"]) for r in jac_db.query(
        "SELECT bolt_lot, COUNT(DISTINCT vin) AS n_vin FROM " + T_TIGHT +
        " GROUP BY bolt_lot ORDER BY bolt_lot")}
    facts["TRC-02"] = {"graph": g_lots, "mysql": m_lots, "n_lots": len(g_lots)}
    if len(g_lots) != EXPECT_LOTS or len(m_lots) != EXPECT_LOTS:
        problems.append(f"TRC-02 批次数 {len(g_lots)}/{len(m_lots)} ≠ {EXPECT_LOTS}")
    if g_lots != m_lots:
        diff = {k: (g_lots.get(k), m_lots.get(k)) for k in set(g_lots) | set(m_lots)
                if g_lots.get(k) != m_lots.get(k)}
        problems.append(f"TRC-02 图与 MySQL 的批次 VIN 数不一致 {diff}")
    if g_lots.get(LOT_B) != EXPECT_LOT_B_VINS:
        problems.append(f"TRC-02 {LOT_B} 的 VIN 数 {g_lots.get(LOT_B)} ≠ {EXPECT_LOT_B_VINS}")

    # TRC-03 LOT-2610-B 的拧紧与 NOK
    lb = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT vin) AS n_vin, SUM(" + NOK + ") AS nok"
        " FROM " + T_TIGHT + " WHERE bolt_lot = %s", [LOT_B])
    facts["TRC-03"] = {"n_rows": int(lb["n"]), "n_vin": int(lb["n_vin"]),
                       "n_nok": int(lb["nok"] or 0)}
    if int(lb["n"]) != EXPECT_LOT_B_ROWS:
        problems.append(f"TRC-03 {LOT_B} 拧紧行数 {lb['n']} ≠ {EXPECT_LOT_B_ROWS}")
    if int(lb["n_vin"]) != EXPECT_LOT_B_VINS:
        problems.append(f"TRC-03 {LOT_B} VIN 数 {lb['n_vin']} ≠ {EXPECT_LOT_B_VINS}")
    if int(lb["nok"] or 0) != EXPECT_LOT_B_NOK:
        problems.append(f"TRC-03 {LOT_B} NOK 行数 {lb['nok']} ≠ {EXPECT_LOT_B_NOK}")
    if int(lb["n"]) // max(int(lb["n_vin"]), 1) != 56:
        warnings.append("TRC-03 每台车的点数不是 56，追溯粒度可能变了")

    # TRC-04 S1 故事的 72 条
    s1 = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(" + NOK + ") AS nok FROM " + T_TIGHT +
        " WHERE bolt_lot = %s AND DATE(ts) = '2026-11-03'"
        " AND point_id IN ('LH-09','LH-10','LH-11')", [LOT_B])
    facts["TRC-04"] = {"n_rows": int(s1["n"]), "n_nok": int(s1["nok"] or 0),
                       "scope": f"{LOT_B} / 2026-11-03 / LH-09,10,11"}
    if int(s1["nok"] or 0) != EXPECT_LOT_B_1103_NOK:
        problems.append(f"TRC-04 S1 的 NOK 行数 {s1['nok']} ≠ {EXPECT_LOT_B_1103_NOK}")

    # TRC-05 BOM 树与 CHILD_OF
    n_child = int((_cypher("MATCH ()-[r:CHILD_OF]->() RETURN count(r) AS n")
                   or [{"n": 0}])[0]["n"])
    roots = jac_db.query("SELECT material_no FROM " + T_BOM + " WHERE parent_no IS NULL")
    orphans = int(jac_db.scalar(
        "SELECT COUNT(*) FROM " + T_BOM + " b WHERE b.parent_no IS NOT NULL"
        " AND NOT EXISTS (SELECT 1 FROM " + T_BOM + " p"
        " WHERE p.material_no = b.parent_no)") or 0)
    chain = _material_chain(BATCH_MATERIAL)
    facts["TRC-05"] = {"n_child_of": n_child, "n_roots": len(roots), "n_orphans": orphans,
                       "chain_len": len(chain),
                       "chain": [c["no"] for c in chain]}
    if n_child != EXPECT_CHILD_OF:
        problems.append(f"TRC-05 CHILD_OF {n_child} ≠ {EXPECT_CHILD_OF}")
    if orphans:
        problems.append(f"TRC-05 有 {orphans} 个料号的父级不存在")
    if not any(c["no"].endswith("-000") for c in chain):
        problems.append(f"TRC-05 {BATCH_MATERIAL} 上溯不到 -000 根节点")

    # TRC-06 批次→料号是一对多被压成一对一
    n_of = int((_cypher("MATCH ()-[r:OF_MATERIAL]->() RETURN count(r) AS n")
                or [{"n": 0}])[0]["n"])
    bm = _cypher("MATCH (b:Batch)-[:OF_MATERIAL]->(m:Material) "
                 "RETURN b.lot AS lot, m.no AS no ORDER BY lot")
    distinct_m = sorted({r["no"] for r in bm})
    facts["TRC-06"] = {"n_of_material": n_of, "n_batches": len(bm),
                       "distinct_materials": distinct_m,
                       "all_same": len(distinct_m) == 1}
    if n_of != EXPECT_OF_MATERIAL:
        problems.append(f"TRC-06 OF_MATERIAL {n_of} ≠ {EXPECT_OF_MATERIAL}")
    if len(distinct_m) != 1:
        problems.append(f"TRC-06 批次挂的料号不再唯一 {distinct_m}，共享料号的告警需重写")
    elif distinct_m[0] != BATCH_MATERIAL:
        problems.append(f"TRC-06 共享料号 {distinct_m[0]} ≠ {BATCH_MATERIAL}")
    if len(distinct_m) == 1:
        warnings.append("TRC-06 " + SHARED_MATERIAL_WARNING)

    # TRC-07 设备与工位
    n_eq = int((_cypher("MATCH (e:Equipment) RETURN count(e) AS n") or [{"n": 0}])[0]["n"])
    n_ia = int((_cypher("MATCH ()-[r:INSTALLED_AT]->() RETURN count(r) AS n")
                or [{"n": 0}])[0]["n"])
    no_station = [r["code"] for r in _cypher(
        "MATCH (e:Equipment) WHERE NOT (e)-[:INSTALLED_AT]->() "
        "RETURN e.code AS code ORDER BY code")]
    facts["TRC-07"] = {"n_equipment": n_eq, "n_installed_at": n_ia,
                       "no_station": no_station}
    if n_eq != EXPECT_EQUIPMENT_NODES:
        problems.append(f"TRC-07 Equipment 节点 {n_eq} ≠ {EXPECT_EQUIPMENT_NODES}")
    if n_ia != EXPECT_INSTALLED_AT:
        problems.append(f"TRC-07 INSTALLED_AT {n_ia} ≠ {EXPECT_INSTALLED_AT}")
    if len(no_station) != EXPECT_EQUIPMENT_NODES - EXPECT_INSTALLED_AT:
        problems.append("TRC-07 未挂工位的设备数不符预期")

    # TRC-08 叙述表 + conclusion 默认隐藏
    n_trace = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_TRACE) or 0)
    narr = _narrative_data(argparse.Namespace(with_conclusion=False, trace_id=None))["data"]
    leaked = [l for l in narr["links"] if "conclusion" in l]
    facts["TRC-08"] = {"n_trace_links": n_trace, "n_returned": narr["n_rows"],
                       "conclusion_leaked": len(leaked),
                       "directions": dict(Counter(l["direction"] for l in narr["links"]))}
    if n_trace != EXPECT_TRACE_LINKS:
        problems.append(f"TRC-08 叙述记录 {n_trace} ≠ {EXPECT_TRACE_LINKS}")
    if leaked:
        problems.append(f"TRC-08 默认输出泄漏了 conclusion（{len(leaked)} 条）")

    # 缺陷规模
    n_def = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_DEFECT) or 0)
    n_high = int(jac_db.scalar(
        "SELECT COUNT(*) FROM " + T_DEFECT + " WHERE defect_code = 'D-HIGH'") or 0)
    facts["defects"] = {"n_rows": n_def, "n_high": n_high}
    if n_def != EXPECT_DEFECT_ROWS:
        problems.append(f"缺陷事件 {n_def} ≠ {EXPECT_DEFECT_ROWS}")
    if n_high != EXPECT_DEFECT_HIGH:
        problems.append(f"D-HIGH 缺陷 {n_high} ≠ {EXPECT_DEFECT_HIGH}")

    return jac_cli.ok({
        "status": "ok" if not problems else "fail",
        "problems": problems,
        "warnings": warnings,
        "facts": facts,
        "n_problems": len(problems),
        "n_warnings": len(warnings),
    })


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def build_parser():
    parser = jac_cli.build_parser(__doc__.split("\n")[0], with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("vin", parents=[jac_cli.common_parent()],
                       help="正向追溯：VIN → 批次/料号/供应商/缺陷/拧紧明细")
    p.add_argument("--vin", required=True, help="整车 VIN，如 LJ1S800A26M003641")
    p.set_defaults(func=_vin)

    p = sub.add_parser("lot", parents=[jac_cli.common_parent()],
                       help="反向追溯：批次 → VIN 集合/料号/供应商/NOK 分布")
    p.add_argument("--lot", required=True, help="批次号，如 LOT-2610-B")
    p.set_defaults(func=_lot)

    p = sub.add_parser("bom", parents=[jac_cli.common_parent()],
                       help="料号 BOM 树上溯 / 下钻（Neo4j CHILD_OF + MySQL parent_no）")
    p.add_argument("--material", required=True, help="料号，如 BOM-LF-203")
    p.set_defaults(func=_bom)

    p = sub.add_parser("impact", parents=[jac_cli.common_parent()],
                       help="批次影响面：VIN / 点位 / 工位 / 工具 / 班次 / 缺陷事件")
    p.add_argument("--lot", required=True, help="批次号，如 LOT-2610-B")
    p.add_argument("--day", help="只统计某一天，如 2026-11-03")
    p.set_defaults(func=_impact)

    p = sub.add_parser("narrative", parents=[jac_cli.common_parent()],
                       help="追溯叙述记录（默认隐藏 conclusion）")
    p.add_argument("--trace-id", dest="trace_id", help="只看一条，如 TR001")
    p.add_argument("--with-conclusion", dest="with_conclusion", action="store_true",
                   help="显式返回人工结论（默认不返回）")
    p.set_defaults(func=_narrative)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="8 条口径断言（TRC-01 ~ TRC-08）")
    p.set_defaults(func=_check)

    return parser


def run(args):
    handler = getattr(args, "func", None)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可用子命令：vin / lot / bom / impact / narrative / check")
    return handler(args)


def main(argv=None):
    return jac_cli.main(run, description=__doc__, argv=argv, parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(main())
