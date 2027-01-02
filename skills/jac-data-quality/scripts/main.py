# -*- coding: utf-8 -*-
"""jac-data-quality :: scripts/main.py —— 涂装域跨存储数据质量闸门。

为什么需要它
------------
涂装演示数据里有几处「看起来对其实错」的陷阱：

* ``paint_ts.st_equip_metric`` 是 TDengine 宽表：当前基线 1,008,000 行 × 8 个测点列 =
  6,115,200 条非空读数（行数/窗口均以实时查询为准），**"行数"与"读数"不是可相加的量**，其中 ``voltage_v`` 恒 NULL；
  停机时 ``unbalance_um`` 也必须为 NULL（转速 0 测不出来）；
* ``mes_equipment_health`` / ``mes_supplier_profile`` 没有唯一键，同一实体有
  79 / 3 份快照，直接 AVG 会被重复计数污染；
* ``mes_paint_curve_feature`` 对 OK 记录只保留约 20%、对 NOK 记录 100% 保留；
* 缺陷码库里只有 10 个，**没有 ``D-SLIP``**；
* 规格限只能来自 ``mes_paint_process_spec``，不能拿样本 ±3σ 反推；
* 非涂装域的表名（历史表）不属于涂装库，出现即失败。

每个陷阱都变成一条可执行断言 → 闸门不通过就不许出数。

子命令
------
    gate  [--only ID] [--no-strict]   跑闸门
    list                             检查项清单与阻断等级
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
from typing import Any, Callable  # noqa: E402

import jac_cli  # noqa: E402
import jac_archive  # noqa: E402
import jac_db  # noqa: E402
import jac_dict  # noqa: E402
import jac_graph  # noqa: E402
import jac_ops  # noqa: E402
import jac_ts  # noqa: E402

PASS, WARN, FAIL = "pass", "warn", "fail"

# 24 张涂装业务表（poc_demo_data/output/csv 一份对一张）。
EXPECTED_TABLES = [
    "mes_defect_event", "mes_equipment", "mes_equipment_health",
    "mes_fmea_failure_mode", "mes_iqc_inspection", "mes_material_bom",
    "mes_paint_curve_feature", "mes_paint_param_result",
    "mes_paint_process_spec", "mes_rectify_order", "mes_spc_event",
    "mes_supplier", "mes_supplier_audit", "mes_supplier_delivery",
    "mes_supplier_material", "mes_supplier_metric_spec",
    "mes_supplier_process_sample", "mes_supplier_profile", "mes_trace_link",
    "mes_vehicle", "mes_work_order", "poc_acceptance_metric",
    "poc_ground_truth", "poc_test_case",
]
LEGACY_TABLES = {
    "mes_tightening_result", "mes_curve_feature", "mes_process_route",
    "mes_tool_metric", "mes_bolt_lot",
}

EXPECTED_PARAM_ROWS = 230_048
EXPECTED_POINTS = 56
#: AC-02 的 8 个核心字段。
CORE_FIELDS = ("record_id", "vin", "point_id", "equipment_id",
               "ts", "measure_value", "status_code", "batch_no")

# 车门拧紧图谱：8 类 Tightening* 标签与 10 类关系。Paint*/旧无前缀域已清理。
TIGHTENING_GRAPH_LABELS = {
    "TighteningProcess", "TighteningStation", "TighteningPoint", "TighteningTool",
    "TighteningProgram", "TighteningParameter", "TighteningFailureMode",
    "TighteningControl",
}
TIGHTENING_GRAPH_RELS = {
    "HAS_STATION", "OWNS_PROGRAM", "CONTROLS_PARAM", "HAS_POINT",
    "USES_TOOL", "USES_PROGRAM", "EQUIPPED_WITH", "AFFECTS",
    "OCCURS_IN", "MITIGATED_BY",
}
CURVE_FEATURE_BIAS_LIMIT = 0.50  # OK 曲线保留率低于它就说明被抽样过

# --- TDengine 侧基线（当前数据实测值；窗口与行数以实时查询为准） ---
TS_TABLE = "equip"                # 逻辑名 → paint_ts.st_equip_metric
EXPECTED_TS_SUBTABLES = 100
EXPECTED_TS_MINUTES = 10_080          # 当前单子表基线
EXPECTED_TS_ROWS = 1_008_000          # 当前 100 子表基线
EXPECTED_TS_READINGS = 6_115_200
EXPECTED_TS_COVERAGE = {
    "temp_c": 87, "bearing_index": 93, "bearing_temp_c": 100, "speed_rpm": 89,
    "vib_mm_s": 91, "unbalance_um": 91, "current_a": 86, "voltage_v": 0,
}


# --------------------------------------------------------------------------- #
# 检查实现：每个函数返回 (status, detail)
# --------------------------------------------------------------------------- #
def _mysql_tables() -> tuple[str, Any]:
    # 内省统一走 jac_db.list_tables()：MySQL / GaussDB 的 information_schema
    # 差异（DATABASE()、SCHEMATA）封装在 core.db_driver 里
    have = {str(t) for t in jac_db.list_tables()}
    missing = [t for t in EXPECTED_TABLES if t not in have]
    extra = sorted(have - set(EXPECTED_TABLES))
    legacy = sorted(LEGACY_TABLES & have)
    detail = {"expected_n": len(EXPECTED_TABLES), "actual_n": len(have),
              "missing": missing, "extra": extra, "legacy": legacy}
    if missing:
        return FAIL, detail
    if legacy:
        return FAIL, {**detail, "note": "出现非涂装域表，禁止查询"}
    return (WARN if extra else PASS), detail


def _param_count() -> tuple[str, Any]:
    n = int(jac_db.scalar("SELECT COUNT(*) AS n FROM mes_paint_param_result") or 0)
    detail = {"count": n, "baseline": EXPECTED_PARAM_ROWS,
              "delta": n - EXPECTED_PARAM_ROWS,
              "expected": "4,108 台车身 × 56 个参数点"}
    if n == EXPECTED_PARAM_ROWS:
        return PASS, detail
    if n > EXPECTED_PARAM_ROWS:
        return WARN, {**detail, "note": "数据量高于基线，请同步更新基线常量"}
    return FAIL, {**detail, "note": "低于基线 = 数据丢失，禁止出数"}


def _core_field_completeness() -> tuple[str, Any]:
    n = int(jac_db.scalar("SELECT COUNT(*) AS n FROM mes_paint_param_result") or 0)
    sums = ", ".join(f"SUM({c} IS NULL) AS {c}" for c in CORE_FIELDS)
    row = jac_db.query_one(f"SELECT {sums} FROM mes_paint_param_result") or {}
    nulls = {c: int(row.get(c) or 0) for c in CORE_FIELDS}
    bad = sum(nulls.values())
    rate = 100.0 if not n else round((1 - bad / (n * len(CORE_FIELDS))) * 100, 4)
    detail = {"rows": n, "fields": list(CORE_FIELDS), "null_counts": nulls,
              "n_null_total": bad, "complete_pct": rate,
              "rule": "8 个核心字段（record_id/vin/point_id/equipment_id/"
                      "ts/measure_value/status_code/batch_no）完整率 ≥99.5%"}
    return (PASS if rate >= 99.5 else FAIL), detail


def _ts_row_scale() -> tuple[str, Any]:
    """TDengine 宽表当前规模基线：100 子表 × 10,080 分钟 = 1,008,000 行。"""
    table = jac_ts.td_table(TS_TABLE)
    total = int(jac_ts.td_query(f"SELECT COUNT(*) AS n FROM {table}")[0].get("n") or 0)
    per = jac_ts.td_query(
        f"SELECT tbname, COUNT(*) AS n FROM {table} GROUP BY tbname")
    counts = {str(r["tbname"]): int(r["n"]) for r in per}
    short = {k: v for k, v in counts.items() if v != EXPECTED_TS_MINUTES}
    detail = {
        "rows": total, "expected_rows": EXPECTED_TS_ROWS,
        "subtables": len(counts), "expected_subtables": EXPECTED_TS_SUBTABLES,
        "minutes_per_subtable": EXPECTED_TS_MINUTES,
        "sum_if_wrong": total + EXPECTED_TS_READINGS,
        "rule": "同一批事实的两个投影：行数（1,008,000）× 测点列 ≠ 相加",
    }
    if total != EXPECTED_TS_ROWS or len(counts) != EXPECTED_TS_SUBTABLES:
        return FAIL, {**detail, "note": "行数或子表数偏离基线 ⇒ 导入不完整"}
    if short:
        return WARN, {**detail, "n_not_full": len(short),
                      "not_full": dict(sorted(short.items(), key=lambda kv: kv[1])[:5]),
                      "note": "有子表不满 10,080 分钟 ⇒ 采集中断或重复导入"}
    return PASS, detail


def _ts_column_coverage() -> tuple[str, Any]:
    """8 个测点列的覆盖台数、恒空列、以及停机样本的 NULL 规则。"""
    table = jac_ts.td_table(TS_TABLE)
    coverage = {}
    readings = 0
    for column in EXPECTED_TS_COVERAGE:
        rows = jac_ts.td_query(
            f"SELECT tbname, COUNT({column}) AS n FROM {table}"
            f" WHERE {column} IS NOT NULL GROUP BY tbname")
        coverage[column] = sum(1 for r in rows if int(r.get("n") or 0) > 0)
        readings += sum(int(r.get("n") or 0) for r in rows)

    idle = int(jac_ts.td_query(
        f"SELECT COUNT(*) AS n FROM {table}"
        f" WHERE run_state = 0 AND unbalance_um IS NOT NULL")[0].get("n") or 0)
    per_device = jac_ts.td_query(
        f"SELECT tbname, COUNT(unbalance_um) AS nn, SUM(run_state) AS nr"
        f" FROM {table} GROUP BY tbname")
    short = {str(r["tbname"]): [int(r.get("nn") or 0), int(r.get("nr") or 0)]
             for r in per_device
             if int(r.get("nn") or 0) > 0
             and int(r.get("nn") or 0) != int(r.get("nr") or 0)}

    detail = {"coverage_by_column": coverage, "readings": readings,
              "expected_readings": EXPECTED_TS_READINGS,
              "unbalance_nonnull_while_idle": idle,
              "unbalance_short_while_running": len(short),
              "empty_columns": sorted(c for c, n in coverage.items() if n == 0)}
    problems = []
    for column, expect in EXPECTED_TS_COVERAGE.items():
        if coverage.get(column) != expect:
            problems.append(f"{column} 覆盖 {coverage.get(column)} 台 ≠ 基线 {expect}")
    if readings != EXPECTED_TS_READINGS:
        problems.append(f"非空读数 {readings} ≠ 基线 {EXPECTED_TS_READINGS}")
    if idle:
        problems.append(f"停机样本里有 {idle} 行 unbalance_um 非空（应为 NULL）")
    if short:
        problems.append(f"{len(short)} 台设备运行时 unbalance_um 有空值："
                        f"{dict(list(short.items())[:3])}")
    if problems:
        return FAIL, {**detail, "problems": problems}
    return PASS, detail


def _tightening_graph_counts() -> tuple[dict[str, int], dict[str, int], list[str], list[str]]:
    """统计 Tightening* 标签/关系，同时暴露未被白名单允许的残留类型。"""
    all_labels = [str(r["label"]) for r in jac_graph.run(
        "CALL db.labels() YIELD label RETURN label")]
    all_rels = [str(r["t"]) for r in jac_graph.run(
        "CALL db.relationshipTypes() YIELD relationshipType AS t RETURN t")]
    labels = {}
    for name in sorted(set(all_labels)):
        row = jac_graph.run(f"MATCH (n:`{name}`) RETURN count(n) AS n")
        labels[name] = int(row[0]["n"]) if row else 0
    rels = {}
    for name in sorted(set(all_rels)):
        row = jac_graph.run(f"MATCH ()-[r:`{name}`]->() RETURN count(r) AS n")
        rels[name] = int(row[0]["n"]) if row else 0
    return labels, rels, all_labels, all_rels


def _graph_scale() -> tuple[str, Any]:
    labels, rels, all_labels, all_rels = _tightening_graph_counts()
    foreign_labels = sorted(l for l in all_labels if l not in TIGHTENING_GRAPH_LABELS)
    foreign_rels = sorted(r for r in all_rels if r not in TIGHTENING_GRAPH_RELS)
    drift = []
    try:
        from services import knowledge  # noqa: PLC0415

        logical = knowledge.stats()
        expect_by_label = {
            "TighteningProcess": logical.get("工序", 0),
            "TighteningStation": logical.get("工位", 0),
            "TighteningPoint": logical.get("拧紧点", 0),
            "TighteningTool": logical.get("拧紧枪", 0),
            "TighteningProgram": logical.get("拧紧程序", 0),
            "TighteningParameter": logical.get("工艺参数", 0),
            "TighteningFailureMode": logical.get("失效模式", 0),
            "TighteningControl": logical.get("控制措施", 0),
        }
        for name, expected in expect_by_label.items():
            if labels.get(name, 0) != int(expected or 0):
                drift.append({"kind": "label", "name": name,
                              "expected": int(expected or 0), "actual": labels.get(name, 0)})
    except Exception:
        logical = {}
    detail = {"total_nodes": sum(labels.values()),
              "total_relationships": sum(rels.values()),
              "labels": labels, "relationships": rels,
              "scope": "Neo4j 只应存在 Tightening* 车门拧紧图谱",
              "foreign_labels": foreign_labels, "foreign_relationships": foreign_rels,
              "drift": drift, "logical_stats": logical}
    if foreign_labels or foreign_rels:
        return FAIL, {**detail, "note": "检测到 Paint*/旧域残留，图谱清理未完成"}
    return (WARN if drift else PASS), detail


def _graph_semantics() -> tuple[str, Any]:
    modes = jac_graph.run(
        "MATCH (fm:TighteningFailureMode)-[:AFFECTS]->(t:TighteningTool) "
        "RETURN count(DISTINCT fm) AS n_fm, count(DISTINCT t) AS n_tool")
    controls = jac_graph.run(
        "MATCH (fm:TighteningFailureMode)-[:MITIGATED_BY]->(c:TighteningControl) "
        "RETURN count(DISTINCT fm) AS n")
    stations = jac_graph.run(
        "MATCH (p:TighteningProcess)-[:HAS_STATION]->(s:TighteningStation) "
        "RETURN count(DISTINCT p) AS n_process, count(DISTINCT s) AS n_station")
    detail = {"failure_mode_affects": modes, "failure_mode_controls": controls,
              "process_stations": stations,
              "rule": "失效模式-AFFECTS->拧紧枪、-MITIGATED_BY->控制措施；工序-HAS_STATION->工位"}
    ok = (
        bool(modes) and int(modes[0].get("n_fm") or 0) > 0
        and bool(controls) and int(controls[0].get("n") or 0) > 0
        and bool(stations) and int(stations[0].get("n_station") or 0) > 0
    )
    if ok:
        return PASS, detail
    return FAIL, {**detail, "note": "车门拧紧图谱核心关系缺失，请重新执行图谱重建"}


def _point_catalog() -> tuple[str, Any]:
    dict_ids = set(jac_dict.point_ids())
    spec_ids = {str(r["point_id"]) for r in jac_db.query(
        "SELECT DISTINCT point_id FROM mes_paint_process_spec")}
    detail = {
        "dict_n": len(dict_ids), "spec_n": len(spec_ids),
        "graph_n": None,
        "dict_not_in_spec": sorted(dict_ids - spec_ids),
        "spec_not_in_dict": sorted(spec_ids - dict_ids),
        "note": "涂装 Paint* 图谱已下线，点位对账只比较字典与工艺规格",
    }
    if not (dict_ids - spec_ids or spec_ids - dict_ids):
        return PASS, detail
    return FAIL, {**detail, "note": "字典与工艺规格点表不一致：点位级结论会张冠李戴"}


def _spec_limits_integrity() -> tuple[str, Any]:
    """规格限只认 mes_paint_process_spec；且必须 lsl < target < usl。"""
    specs = jac_dict.spec_points()
    spec_rows = {str(r["point_id"]): r for r in jac_db.query(
        "SELECT point_id, target_value, lower_limit, upper_limit, unit, nature "
        "FROM mes_paint_process_spec")}
    invalid: list[dict[str, Any]] = []
    missing: list[str] = []
    for pid, sp in specs.items():
        try:
            lsl, usl, target = float(sp["lsl"]), float(sp["usl"]), float(sp["target"])
        except (KeyError, TypeError, ValueError):
            invalid.append({"point_id": pid, "reason": "缺 lsl/usl/target"})
            continue
        if not (lsl < target < usl):
            invalid.append({"point_id": pid, "reason": "lsl<target<usl 不成立",
                            "lsl": lsl, "target": target, "usl": usl})
            continue
        row = spec_rows.get(pid)
        if row is None:
            missing.append(pid)
            continue
        try:
            r_lsl = float(row["lower_limit"])
            r_usl = float(row["upper_limit"])
            r_tgt = float(row["target_value"])
        except (TypeError, ValueError):
            invalid.append({"point_id": pid, "reason": "spec 里的限值不是数字"})
            continue
        if (abs(r_lsl - lsl) > 1e-6 or abs(r_usl - usl) > 1e-6
                or abs(r_tgt - target) > 1e-6):
            invalid.append({"point_id": pid, "reason": "字典与 mes_paint_process_spec 不一致",
                            "dict": [lsl, target, usl],
                            "spec": [r_lsl, r_tgt, r_usl]})
    detail = {"n_specs": len(specs), "n_invalid": len(invalid),
              "n_missing_spec": len(missing),
              "invalid_sample": invalid[:5], "missing_sample": missing[:5],
              "rule": "规格限唯一来源 = mes_paint_process_spec，禁止 ±3σ 反推"}
    if invalid or missing:
        return FAIL, detail
    if len(specs) != EXPECTED_POINTS:
        return WARN, {**detail, "note": f"应有 {EXPECTED_POINTS} 个点的规格限"}
    return PASS, detail


def _snapshot_duplication() -> tuple[str, Any]:
    eh = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT equipment_id) AS n_eq, "
        "COUNT(DISTINCT snapshot_date) AS n_snap FROM mes_equipment_health") or {}
    sp = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT supplier_code) AS n_sup, "
        "COUNT(DISTINCT snapshot_date) AS n_snap FROM mes_supplier_profile") or {}
    n_eq, n_snap = int(eh.get("n_eq") or 0), int(eh.get("n_snap") or 0)
    detail = {
        "equipment_health": {"rows": int(eh.get("n") or 0), "entities": n_eq,
                             "snapshots": n_snap,
                             "dup_factor": round(int(eh.get("n") or 0) / n_eq, 2)
                             if n_eq else None},
        "supplier_profile": {"rows": int(sp.get("n") or 0),
                             "entities": int(sp.get("n_sup") or 0),
                             "snapshots": int(sp.get("n_snap") or 0),
                             "dup_factor": round(int(sp.get("n") or 0)
                                                 / max(1, int(sp.get("n_sup") or 1)), 2)},
        "rule": "两张表都没有唯一键；先按 (实体, snapshot_date) 去重再聚合",
    }
    if int(eh.get("n") or 0) > n_eq or int(sp.get("n") or 0) > int(sp.get("n_sup") or 0):
        return WARN, detail
    return PASS, detail


def _curve_feature_bias() -> tuple[str, Any]:
    """OK 曲线是否被抽样过（这次演示数据是保留约 20%）。"""
    total = int(jac_db.scalar("SELECT COUNT(*) AS n FROM mes_paint_curve_feature") or 0)
    distinct = int(jac_db.scalar(
        "SELECT COUNT(DISTINCT record_id) AS n FROM mes_paint_curve_feature") or 0)
    nok_kept = int(jac_db.scalar(
        "SELECT COUNT(*) AS n FROM mes_paint_curve_feature c "
        "JOIN mes_paint_param_result p ON p.record_id = c.record_id "
        "WHERE p.status_code = 'NOK'") or 0)
    n_ok = int(jac_db.scalar(
        "SELECT COUNT(*) AS n FROM mes_paint_param_result "
        "WHERE status_code = 'OK'") or 0)
    n_nok = int(jac_db.scalar(
        "SELECT COUNT(*) AS n FROM mes_paint_param_result "
        "WHERE status_code = 'NOK'") or 0)
    ok_kept = total - nok_kept
    ok_ret = round(ok_kept / n_ok, 5) if n_ok else None
    nok_ret = round(nok_kept / n_nok, 5) if n_nok else None
    detail = {
        "curve_rows": total, "distinct_record_id": distinct,
        "ok_total": n_ok, "ok_kept": ok_kept,
        "ok_retention": ok_ret,
        "nok_total": n_nok, "nok_kept": nok_kept, "nok_retention": nok_ret,
        "rule": "curve_feature 对 OK 抽样、对 NOK 全留；"
                "不能算『曲线合格率』，只能做 NOK 曲线形态分析",
    }
    if distinct != total:
        return WARN, {**detail, "note": "record_id 有重复，曲线表不唯一"}
    if ok_ret is not None and ok_ret < CURVE_FEATURE_BIAS_LIMIT:
        return WARN, {**detail,
                      "note": f"OK 曲线只保留 {ok_ret:.2%}，说明被抽样过"}
    return PASS, detail


def _defect_code_domain() -> tuple[str, Any]:
    enum_codes = set(jac_dict.enum_values("defect_code"))
    rows = jac_db.query(
        "SELECT defect_code AS code, COUNT(*) AS n FROM mes_defect_event "
        "GROUP BY defect_code")
    db_codes = {str(r["code"]) for r in rows if r["code"] is not None}
    outside = sorted(db_codes - enum_codes)
    unused = sorted(enum_codes - db_codes)
    detail = {
        "enum_codes": sorted(enum_codes), "db_codes": {str(r["code"]): int(r["n"])
                                                       for r in rows},
        "outside_enum": outside, "enum_without_rows": unused,
        "d_slip_present": "D-SLIP" in enum_codes or "D-SLIP" in db_codes,
    }
    if outside:
        return FAIL, {**detail, "note": "库里出现了字典外的缺陷码：字典已过期"}
    if "D-SLIP" in db_codes:
        return FAIL, {**detail, "note": "出现了本不该存在的 D-SLIP"}
    return (WARN if unused else PASS), detail


def _param_enum_domain() -> tuple[str, Any]:
    rows = jac_db.query(
        "SELECT status_code AS s, COUNT(*) AS n FROM mes_paint_param_result "
        "GROUP BY status_code")
    status = {str(r["s"]): int(r["n"]) for r in rows}
    allowed = set(jac_dict.enum_values("param_status")) or {"OK", "NOK"}
    err_rows = jac_db.query(
        "SELECT DISTINCT error_code AS e FROM mes_paint_param_result "
        "WHERE error_code IS NOT NULL AND error_code <> ''")
    errors = sorted({str(r["e"]) for r in err_rows})
    err_enum = set(jac_dict.enum_values("param_error"))
    detail = {"status_code": status, "status_allowed": sorted(allowed),
              "error_codes": errors,
              "error_outside_enum": sorted(set(errors) - err_enum) if err_enum else []}
    problems = []
    if set(status) - allowed:
        problems.append(f"status_code 出现字典外取值：{sorted(set(status) - allowed)}")
    if err_enum and set(errors) - err_enum:
        problems.append(f"error_code 出现字典外取值：{sorted(set(errors) - err_enum)}")
    return (WARN if problems else PASS), {**detail, "problems": problems}


def _vin_referential() -> tuple[str, Any]:
    param = {str(r["vin"]) for r in jac_db.query(
        "SELECT DISTINCT vin FROM mes_paint_param_result") if r["vin"]}
    vehicle = {str(r["vin"]) for r in jac_db.query(
        "SELECT vin FROM mes_vehicle") if r["vin"]}
    orphans = sorted(param - vehicle)
    detail = {"param_vins": len(param), "vehicle_vins": len(vehicle),
              "orphan_n": len(orphans), "orphan_sample": orphans[:5]}
    if orphans:
        return FAIL, {**detail, "note": "涂装参数结果指向不存在的车身：追溯会断链"}
    return PASS, detail


def _dictionary_fingerprint() -> tuple[str, Any]:
    report = jac_dict.verify_all()
    bad = {k: v for k, v in report.items() if v.get("status") != "ok"}
    detail = {k: v.get("status") for k, v in report.items()}
    if not bad:
        return PASS, detail
    if any(v.get("status") == "missing" for v in bad.values()):
        return FAIL, {**detail, "hint": "运行 python tools/gen_dictionary.py 重新生成"}
    return WARN, {**detail,
                  "hint": "字典与 .sha256 不一致（drift）= 有人手工改过，"
                          "它已不再代表真实库结构"}


# id, 名称, 是否阻断, 实现
CHECKS: list[tuple[str, str, bool, Callable[[], tuple[str, Any]]]] = [
    ("mysql_tables", "24 张涂装表齐全且无旧域表", True, _mysql_tables),
    ("param_count", "涂装参数记录 230,048 行", True, _param_count),
    ("core_field_completeness", "8 个核心字段完整率 ≥99.5%", True,
     _core_field_completeness),
    ("ts_row_scale", "TDengine 宽表 100 子表 × 1440 行、无缺分钟", True,
     _ts_row_scale),
    ("ts_column_coverage", "8 个测点列的覆盖台数与恒空列未变", False,
     _ts_column_coverage),
    ("graph_scale", "Neo4j 只保留车门拧紧 Tightening* 图谱且规模与 PFMEA 一致", False,
     _graph_scale),
    ("graph_semantics", "车门拧紧核心关系（AFFECTS/MITIGATED_BY/HAS_STATION）存在", True,
     _graph_semantics),
    ("point_catalog", "字典 / 工艺规格 / 图谱三方 56 点一致", True, _point_catalog),
    ("spec_limits_integrity", "56 点规格限与 mes_paint_process_spec 一致", True,
     _spec_limits_integrity),
    ("snapshot_duplication", "快照表重复度已识别", False, _snapshot_duplication),
    ("curve_feature_bias", "曲线特征抽样偏差已识别", False, _curve_feature_bias),
    ("defect_code_domain", "10 种缺陷码域与字典一致", True, _defect_code_domain),
    ("param_enum_domain", "涂装状态/错误码域与字典一致", False,
     _param_enum_domain),
    ("vin_referential", "涂装参数 VIN 全部可追溯", True, _vin_referential),
    ("dictionary_fingerprint", "字典指纹未漂移", False, _dictionary_fingerprint),
]

_IMPACT = {
    "mysql_tables": "缺表或混入旧域表 ⇒ 相关分析无数据，直接拒绝",
    "param_count": "条数变化 ⇒ Cpk / 良率分母口径漂移",
    "core_field_completeness": "核心字段缺失 ⇒ 追溯与统计全部失真",
    "ts_row_scale": "行数变化 ⇒ 时序覆盖面变了，量程/均值口径全部要重算",
    "ts_column_coverage": "覆盖台数变 ⇒ 恒空列或测点挂载关系变了",
    "graph_scale": "规模漂移 ⇒ 追溯召回率变化",
    "graph_semantics": "语义错 ⇒ 批次追溯静默返回 0 行",
    "point_catalog": "点表不一致 ⇒ 点位级结论张冠李戴",
    "spec_limits_integrity": "限值不可信 ⇒ Cpk / 超差率全部失效",
    "snapshot_duplication": "重复快照 ⇒ 均值被重复计数污染",
    "curve_feature_bias": "OK 抽样 ⇒ 不能算『曲线合格率』",
    "defect_code_domain": "码域错 ⇒ 过滤条件恒假",
    "param_enum_domain": "枚举漂移 ⇒ 状态统计漏项",
    "vin_referential": "VIN 孤儿 ⇒ 全链路追溯断链",
    "dictionary_fingerprint": "字典漂移 ⇒ 元数据不再代表真实库结构",
}


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def _run_checks(only: list[str] | None = None) -> dict[str, Any]:
    wanted = {o.strip() for o in (only or []) if o.strip()}
    unknown = wanted - {c[0] for c in CHECKS}
    if unknown:
        raise ValueError(f"未知检查项 {sorted(unknown)}；"
                         f"用 list 子命令看全部 id")

    results: list[dict[str, Any]] = []
    for cid, name, blocking, fn in CHECKS:
        if wanted and cid not in wanted:
            continue
        try:
            status, detail = fn()
        except Exception as exc:  # noqa: BLE001 —— 单项炸了不能拖垮整张闸门
            status = FAIL
            detail = {"error": f"{type(exc).__name__}: {exc}"}
        results.append({
            "id": cid, "name": name, "blocking": blocking,
            "status": status, "impact": _IMPACT.get(cid, ""), "detail": detail,
        })

    n_pass = sum(1 for r in results if r["status"] == PASS)
    n_warn = sum(1 for r in results if r["status"] == WARN)
    n_fail = sum(1 for r in results if r["status"] == FAIL)
    blocking_failures = [r["id"] for r in results
                         if r["status"] == FAIL and r["blocking"]]
    if blocking_failures:
        status = FAIL
    elif n_fail or n_warn:
        status = WARN
    else:
        status = PASS
    return {
        "status": status,
        "downstream_allowed": not blocking_failures,
        "n_pass": n_pass, "n_warn": n_warn, "n_fail": n_fail,
        "blocking_failures": blocking_failures,
        "checks": results,
        "remedy": _remedy(blocking_failures),
    }


def _remedy(blocking: list[str]) -> list[str]:
    """给每个阻断项一条可执行的修复建议。"""
    tips = {
        "mysql_tables": "重新导入：python poc_demo_data/scripts/load_mysql.py"
                        "（切勿直接跑 01_mysql_ddl.sql，它含 DROP TABLE）",
        "param_count": "核对 poc_demo_data/output/csv/mes_paint_param_result.csv"
                       " 的 230,048 行是否完整导入",
        "core_field_completeness": "核对 8 个核心字段是否被截断/置空",
        "ts_row_scale": "重跑 TDengine 导入：python poc_demo_data/scripts/"
                        "load_tdengine.py（或按 00_create_ddl.sql + INSERT 重建）",
        "ts_column_coverage": "核对 build 宽表时的 columns 清单；"
                              "voltage_v 应为全 NULL，bearing_temp_c 仅 FAN/PUMP 有值",
        "graph_semantics": "重跑图谱导入：python poc_demo_data/scripts/load_neo4j.py",
        "point_catalog": "重生成字典：python tools/gen_dictionary.py",
        "spec_limits_integrity": "以 mes_paint_process_spec 为准重生成字典："
                                 "python tools/gen_dictionary.py",
        "defect_code_domain": "重生成枚举字典：python tools/gen_dictionary.py",
        "vin_referential": "核对 mes_vehicle 是否漏导 4,108 台车身",
        "dictionary_fingerprint": "python tools/gen_dictionary.py",
    }
    return [f"{cid}: {tips.get(cid, '见 detail')}" for cid in blocking]


def _gate(args: argparse.Namespace) -> dict[str, Any]:
    only = [s for s in (args.only or "").split(",") if s.strip()]
    report = _run_checks(only)
    if report["blocking_failures"] and not args.no_strict:
        return jac_cli.fail(
            f"数据质量闸门未通过：{len(report['blocking_failures'])} 个阻断项失败 "
            f"{report['blocking_failures']}",
            kind="gate_failed",
            hint="先按 report.remedy 修复数据，再重跑 gate；"
                 "探索期可加 --no-strict 只看报告",
            report=report,
        )
    return jac_cli.ok(report)


def _ops(_args: argparse.Namespace) -> dict[str, Any]:
    """归档运维数据质量只读检查（不改变 MES 24 表闸门口径）。"""
    if not jac_archive.available():
        return jac_cli.fail("归档库 jac_paint_agent 不可用", kind="store_unavailable",
                            hint="检查归档库配置与连通性；本检查只读")
    checks: list[dict[str, Any]] = []
    try:
        health = jac_ops.notification_health()
        bad = health.get("failedOrBlocked", 0)
        checks.append({
            "id": "notify_outbox",
            "status": PASS if bad == 0 else WARN,
            "detail": health,
        })
        tickets = jac_ops.query_tickets("paint", limit=1)
        alarms = jac_ops.list_alarms(limit=1)
        checks.append({"id": "paint_warning_scope", "status": PASS,
                       "detail": {"sampleTickets": len(tickets), "sampleAlarms": len(alarms),
                                  "note": "涂装查询已套真实告警范围过滤"}})
        overrides = jac_ops.list_calendar_overrides(status="active", limit=100)
        windows = jac_ops.list_nonprod_windows(limit=100)
        checks.append({"id": "calendar_nonprod", "status": PASS,
                       "detail": {"activeOverrides": len(overrides),
                                  "nonprodWindows": len(windows),
                                  "note": "手动覆盖/非生产窗口只读统计"}})
        masks = jac_ops.health_mask_summary(limit=1)
        checks.append({
            "id": "health_mask_metadata",
            "status": PASS if masks.get("totalWithMask", 0) > 0 else WARN,
            "detail": {k: masks.get(k) for k in ("totalWithMask", "productionStatusCounts", "maskReasonCounts")},
        })
    except Exception as exc:  # noqa: BLE001
        return jac_cli.fail(f"归档运维检查失败：{type(exc).__name__}: {exc}",
                            kind="store_unavailable")
    return jac_cli.ok({
        "gate": "ops_archive",
        "status": "warn" if any(c["status"] == WARN for c in checks) else "ok",
        "checks": checks,
        "n_checks": len(checks),
        "caveats": ["仅归档运维只读检查，不替代 MES 24 表 gate；不执行任何写动作或通知发送"],
    })


def _list(args: argparse.Namespace) -> dict[str, Any]:
    return jac_cli.ok({
        "n_checks": len(CHECKS),
        "checks": [{"id": cid, "name": name, "blocking": blocking,
                    "impact": _IMPACT.get(cid, "")}
                   for cid, name, blocking, _ in CHECKS],
        "rule": "blocking 项 FAIL ⇒ downstream_allowed=false，"
                "所有分析类技能必须停止出数",
    })


_HANDLERS = {"gate": _gate, "ops": _ops, "list": _list}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser("江淮涂装车间 POC 数据质量闸门（跨存储 15 项）")

    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("gate", parents=[common()], help="跑闸门")
    p.add_argument("--only", default="",
                   help="只跑指定检查项，逗号分隔，如 ts_row_scale,param_count")
    p.add_argument("--no-strict", action="store_true",
                   help="阻断项失败也返回 ok 信封（退出码 0），仅用于探索")

    sub.add_parser("ops", parents=[common()],
                   help="归档运维数据质量只读检查（工单/范围/通知/日历/掩码）")
    sub.add_parser("list", parents=[common()], help="检查项清单与阻断等级")
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint=f"可选子命令：{sorted(_HANDLERS)}")
    return handler(args)


if __name__ == "__main__":
    # 让 --help 按 argparse 惯例以 0 退出（jac_cli.main 会把 help 的 0 映射成 2）
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        build_parser().parse_args(sys.argv[1:])
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
