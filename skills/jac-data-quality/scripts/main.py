# -*- coding: utf-8 -*-
"""jac-data-quality :: scripts/main.py —— 跨存储数据质量闸门。

为什么需要它
------------
这个 POC 的演示数据里有几处「看起来对其实错」的陷阱：

* ``tightening_result`` 在 MySQL 与 Influx 各存一份 230,048 条（**双投影**），
  相加得 460,096 是最容易犯的错；
* ``mes_equipment_health`` / ``mes_supplier_profile`` 没有唯一键，同一实体有
  79 / 3 份快照，直接 AVG 会被重复计数污染；
* ``mes_curve_feature`` 对 OK 记录只保留 ~20%、对 NOK 记录 100% 保留，
  用它算「曲线合格率」必然得到假结论；
* 缺陷码库里只有 6 个，**没有 ``D-SLIP``**；手敲 IN 列表会写出永假条件；
* 规格限只能来自 ``mes_process_route``，不能拿样本 ±3σ 反推。

每个陷阱都变成一条可执行断言 → 闸门不通过就不许出数。

子命令
------
    gate  [--only ID] [--no-strict]   跑闸门
    list                             检查项清单与阻断等级
"""
from __future__ import annotations

import sys
import pathlib

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402
from typing import Any, Callable  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402
import jac_dict  # noqa: E402
import jac_env  # noqa: E402
import jac_graph  # noqa: E402
import jac_ts  # noqa: E402

PASS, WARN, FAIL = "pass", "warn", "fail"

# 19 张业务表（poc_demo_data/output/csv 一份对一张）
EXPECTED_TABLES = [
    "mes_curve_feature", "mes_defect_event", "mes_equipment",
    "mes_equipment_health", "mes_fmea_failure_mode", "mes_iqc_inspection",
    "mes_material_bom", "mes_process_route", "mes_rectify_order",
    "mes_spc_event", "mes_supplier", "mes_supplier_profile",
    "mes_tightening_result", "mes_trace_link", "mes_vehicle",
    "mes_work_order", "poc_acceptance_metric", "poc_ground_truth",
    "poc_test_case",
]

EXPECTED_TIGHTENING = 230_048
EXPECTED_GRAPH_LABELS = {"Vehicle": 4108, "Defect": 190, "Material": 56,
                         "Point": 56, "Equipment": 26, "Supplier": 14,
                         "FailureMode": 12, "Station": 11, "Batch": 5}
EXPECTED_GRAPH_RELS = {"ASSEMBLED_WITH": 4108, "OCCURRED_ON": 190,
                       "SUPPLIED_BY": 56, "TIGHTENED_BY": 56, "CHILD_OF": 52,
                       "INSTALLED_AT": 24, "AFFECTS": 12, "PRODUCED_BY": 5,
                       "OF_MATERIAL": 5}
EXPECTED_POINTS = 56
EXPECTED_PARAM_CODES = 11
CURVE_FEATURE_BIAS_LIMIT = 0.50  # OK 曲线保留率低于它就说明被抽样过


# --------------------------------------------------------------------------- #
# 检查实现：每个函数返回 (status, detail)
# --------------------------------------------------------------------------- #
def _mysql_tables() -> tuple[str, Any]:
    rows = jac_db.query(
        "SELECT TABLE_NAME AS t FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE()")
    have = {str(r["t"]) for r in rows}
    missing = [t for t in EXPECTED_TABLES if t not in have]
    extra = sorted(have - set(EXPECTED_TABLES))
    detail = {"expected_n": len(EXPECTED_TABLES), "actual_n": len(have),
              "missing": missing, "extra": extra}
    if missing:
        return FAIL, detail
    return (WARN if extra else PASS), detail


def _tightening_count() -> tuple[str, Any]:
    n = int(jac_db.scalar("SELECT COUNT(*) AS n FROM mes_tightening_result") or 0)
    detail = {"count": n, "baseline": EXPECTED_TIGHTENING,
              "delta": n - EXPECTED_TIGHTENING}
    if n == EXPECTED_TIGHTENING:
        return PASS, detail
    if n > EXPECTED_TIGHTENING:
        # 数据增加不算损坏，但基线需要更新，否则后续 Cpk/良率口径会漂
        return WARN, {**detail, "note": "数据量高于基线，请同步更新基线常量"}
    return FAIL, {**detail, "note": "低于基线 = 数据丢失，禁止出数"}


def _dual_projection() -> tuple[str, Any]:
    """MySQL 行数 vs Influx 点数：必须**相等**，绝不是相加。"""
    mysql_n = int(jac_db.scalar(
        "SELECT COUNT(*) AS n FROM mes_tightening_result") or 0)
    rows = jac_ts.query(
        'from(bucket: "' + jac_env.get("JAC_INFLUXDB_BUCKET", "poc_ts") + '")\n'
        '  |> range(start: 2026-06-01T00:00:00Z)\n'
        '  |> filter(fn: (r) => r._measurement == "tightening_result" '
        'and r._field == "ok")\n'
        "  |> group()\n"
        "  |> count()")
    influx_n = int(rows[0]["_value"]) if rows else 0
    detail = {
        "mysql_rows": mysql_n, "influx_points": influx_n,
        "sum_if_wrong": mysql_n + influx_n,
        "rule": "同一事实的两个投影：相等的量，不是可相加的量",
    }
    if mysql_n == influx_n and mysql_n > 0:
        return PASS, detail
    return FAIL, {**detail,
                  "note": f"两侧相差 {abs(mysql_n - influx_n)} 条，"
                          "说明有一次导入只写了一半"}


def _influx_param_placement() -> tuple[str, Any]:
    """11 个 param_code 的归属，特别是 P-TMT 只在 mes_env_metric。"""
    codes = jac_ts.param_codes()
    rows = jac_ts.query(
        'from(bucket: "' + jac_env.get("JAC_INFLUXDB_BUCKET", "poc_ts") + '")\n'
        "  |> range(start: 2026-06-01T00:00:00Z)\n"
        '  |> filter(fn: (r) => r._measurement == "mes_env_metric" '
        'and r._field == "value")\n'
        '  |> group(columns: ["param_code"])\n'
        "  |> count()")
    env_codes = sorted({str(r.get("param_code")) for r in rows if r.get("param_code")})
    detail = {"n_param_codes": len(codes), "param_codes": codes,
              "mes_env_metric_codes": env_codes}
    problems = []
    if len(codes) != EXPECTED_PARAM_CODES:
        problems.append(f"param_code 应为 {EXPECTED_PARAM_CODES} 个，实际 {len(codes)}")
    if "P-TMT" not in env_codes:
        problems.append("P-TMT 不在 mes_env_metric —— 环境温度口径已变")
    if problems:
        return FAIL, {**detail, "problems": problems}
    return PASS, detail


def _graph_scale() -> tuple[str, Any]:
    data = jac_graph.stats()
    drift = []
    for name, expected in EXPECTED_GRAPH_LABELS.items():
        if data["labels"].get(name) != expected:
            drift.append({"kind": "label", "name": name, "expected": expected,
                          "actual": data["labels"].get(name)})
    for name, expected in EXPECTED_GRAPH_RELS.items():
        if data["relationships"].get(name) != expected:
            drift.append({"kind": "rel", "name": name, "expected": expected,
                          "actual": data["relationships"].get(name)})
    detail = {"total_nodes": sum(data["labels"].values()),
              "total_relationships": sum(data["relationships"].values()),
              "drift": drift}
    return (WARN if drift else PASS), detail


def _graph_semantics() -> tuple[str, Any]:
    produced = jac_graph.run(
        "MATCH (a)-[:PRODUCED_BY]->(b) "
        "RETURN DISTINCT labels(a)[0] AS f, labels(b)[0] AS t")
    supplied = jac_graph.run(
        "MATCH (a)-[:SUPPLIED_BY]->(b) "
        "RETURN DISTINCT labels(a)[0] AS f, labels(b)[0] AS t")
    detail = {"PRODUCED_BY": produced, "SUPPLIED_BY": supplied,
              "rule": "PRODUCED_BY=Batch→Supplier；SUPPLIED_BY=Material→Supplier"}
    ok_p = any(r["f"] == "Batch" and r["t"] == "Supplier" for r in produced)
    ok_s = any(r["f"] == "Material" and r["t"] == "Supplier" for r in supplied)
    if ok_p and ok_s:
        return PASS, detail
    return FAIL, {**detail,
                  "note": "关系语义变了：批次追溯会用 SUPPLIED_BY 静默返回 0 行"}


def _point_catalog() -> tuple[str, Any]:
    dict_ids = set(jac_dict.point_ids())
    route_ids = {str(r["point_id"]) for r in jac_db.query(
        "SELECT DISTINCT point_id FROM mes_process_route")}
    graph_ids = {str(r["id"]) for r in jac_graph.run(
        "MATCH (p:Point) RETURN p.id AS id")}
    detail = {
        "dict_n": len(dict_ids), "route_n": len(route_ids),
        "graph_n": len(graph_ids),
        "dict_not_in_route": sorted(dict_ids - route_ids),
        "route_not_in_dict": sorted(route_ids - dict_ids),
        "dict_not_in_graph": sorted(dict_ids - graph_ids),
        "graph_not_in_dict": sorted(graph_ids - dict_ids),
    }
    if not (dict_ids - route_ids or route_ids - dict_ids
            or dict_ids - graph_ids or graph_ids - dict_ids):
        return PASS, detail
    return FAIL, {**detail, "note": "三方点表不一致：点位级结论会张冠李戴"}


def _spec_limits_integrity() -> tuple[str, Any]:
    """规格限只认 mes_process_route；且必须 lsl < target < usl。"""
    specs = jac_dict.spec_points()
    route = {str(r["point_id"]): r for r in jac_db.query(
        "SELECT point_id, target_torque, lower_torque, upper_torque "
        "FROM mes_process_route")}
    invalid: list[dict[str, Any]] = []
    missing: list[str] = []
    for pid, sp in specs.items():
        tq = (sp or {}).get("torque") or {}
        try:
            lsl, usl, target = float(tq["lsl"]), float(tq["usl"]), float(tq["target"])
        except (KeyError, TypeError, ValueError):
            invalid.append({"point_id": pid, "reason": "缺 torque.lsl/usl/target"})
            continue
        if not (lsl < target < usl):
            invalid.append({"point_id": pid, "reason": "lsl<target<usl 不成立",
                            "lsl": lsl, "target": target, "usl": usl})
            continue
        row = route.get(pid)
        if row is None:
            missing.append(pid)
            continue
        try:
            r_lsl = float(row["lower_torque"] or 0)
            r_usl = float(row["upper_torque"] or 0)
            r_tgt = float(row["target_torque"] or 0)
        except (TypeError, ValueError):
            invalid.append({"point_id": pid, "reason": "route 里的限值不是数字"})
            continue
        if (abs(r_lsl - lsl) > 1e-6 or abs(r_usl - usl) > 1e-6
                or abs(r_tgt - target) > 1e-6):
            invalid.append({"point_id": pid, "reason": "字典与 mes_process_route 不一致",
                            "dict": [lsl, target, usl], "route": [r_lsl, r_tgt, r_usl]})
    detail = {"n_specs": len(specs), "n_invalid": len(invalid),
              "n_missing_route": len(missing),
              "invalid_sample": invalid[:5], "missing_sample": missing[:5],
              "rule": "规格限唯一来源 = mes_process_route，禁止 ±3σ 反推"}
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
    """OK 曲线是否被抽样过（这次演示数据是保留 ~20%）。"""
    total = int(jac_db.scalar("SELECT COUNT(*) AS n FROM mes_curve_feature") or 0)
    distinct = int(jac_db.scalar(
        "SELECT COUNT(DISTINCT record_id) AS n FROM mes_curve_feature") or 0)
    nok_kept = int(jac_db.scalar(
        "SELECT COUNT(*) AS n FROM mes_curve_feature c "
        "JOIN mes_tightening_result t ON t.record_id = c.record_id "
        "WHERE t.status_code = 'NOK'") or 0)
    n_ok = int(jac_db.scalar(
        "SELECT COUNT(*) AS n FROM mes_tightening_result "
        "WHERE status_code = 'OK'") or 0)
    n_nok = int(jac_db.scalar(
        "SELECT COUNT(*) AS n FROM mes_tightening_result "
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


def _tightening_enum_domain() -> tuple[str, Any]:
    rows = jac_db.query(
        "SELECT status_code AS s, COUNT(*) AS n FROM mes_tightening_result "
        "GROUP BY status_code")
    status = {str(r["s"]): int(r["n"]) for r in rows}
    allowed = set(jac_dict.enum_values("tighten_status")) or {"OK", "NOK"}
    err_rows = jac_db.query(
        "SELECT DISTINCT error_code AS e FROM mes_tightening_result "
        "WHERE error_code IS NOT NULL AND error_code <> ''")
    errors = sorted({str(r["e"]) for r in err_rows})
    err_enum = set(jac_dict.enum_values("tighten_error"))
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
    tight = {str(r["vin"]) for r in jac_db.query(
        "SELECT DISTINCT vin FROM mes_tightening_result") if r["vin"]}
    vehicle = {str(r["vin"]) for r in jac_db.query(
        "SELECT vin FROM mes_vehicle") if r["vin"]}
    orphans = sorted(tight - vehicle)
    detail = {"tightening_vins": len(tight), "vehicle_vins": len(vehicle),
              "orphan_n": len(orphans), "orphan_sample": orphans[:5]}
    if orphans:
        return FAIL, {**detail, "note": "拧紧记录指向不存在的整车：追溯会断链"}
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
    ("mysql_tables", "19 张业务表齐全", True, _mysql_tables),
    ("tightening_count", "拧紧记录条数与基线一致", True, _tightening_count),
    ("dual_projection", "MySQL 与 Influx 双投影数量相等（不相加）", True,
     _dual_projection),
    ("influx_param_placement", "11 个 param_code 归属正确", False,
     _influx_param_placement),
    ("graph_scale", "图谱规模与基线一致", False, _graph_scale),
    ("graph_semantics", "PRODUCED_BY / SUPPLIED_BY 语义正确", True,
     _graph_semantics),
    ("point_catalog", "字典 / 工艺路线 / 图谱三方点表一致", True, _point_catalog),
    ("spec_limits_integrity", "规格限完整且与工艺路线一致", True,
     _spec_limits_integrity),
    ("snapshot_duplication", "快照表重复度已识别", False, _snapshot_duplication),
    ("curve_feature_bias", "曲线特征抽样偏差已识别", False, _curve_feature_bias),
    ("defect_code_domain", "缺陷码域与字典一致", True, _defect_code_domain),
    ("tightening_enum_domain", "拧紧状态/错误码域与字典一致", False,
     _tightening_enum_domain),
    ("vin_referential", "拧紧记录 VIN 全部可追溯", True, _vin_referential),
    ("dictionary_fingerprint", "字典指纹未漂移", False, _dictionary_fingerprint),
]

_IMPACT = {
    "mysql_tables": "缺表 ⇒ 相关分析无数据，直接拒绝",
    "tightening_count": "条数变化 ⇒ Cpk / 良率分母口径漂移",
    "dual_projection": "两侧不等 ⇒ 有一次导入只写了一半",
    "influx_param_placement": "归属错 ⇒ 时序聚合返回 0 行或混算物理量",
    "graph_scale": "规模漂移 ⇒ 追溯召回率变化",
    "graph_semantics": "语义错 ⇒ 批次追溯静默返回 0 行",
    "point_catalog": "点表不一致 ⇒ 点位级结论张冠李戴",
    "spec_limits_integrity": "限值不可信 ⇒ Cpk / 超差率全部失效",
    "snapshot_duplication": "重复快照 ⇒ 均值被重复计数污染",
    "curve_feature_bias": "OK 抽样 ⇒ 不能算『曲线合格率』",
    "defect_code_domain": "码域错 ⇒ 过滤条件恒假",
    "tightening_enum_domain": "枚举漂移 ⇒ 状态统计漏项",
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
    # 总状态与 downstream_allowed 必须一致：只有**阻断项**失败才算 fail，
    # 非阻断项失败（如 param 归属漂移）降级为 warn，避免"fail 却允许下游"。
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
    """给每个阻断项一条可执行的修复建议，避免模型只会说『数据有问题』。"""
    tips = {
        "mysql_tables": "重新导入：python poc_demo_data/scripts/load_mysql.py"
                        "（切勿直接跑 01_mysql_ddl.sql，它含 DROP TABLE）",
        "tightening_count": "核对 poc_demo_data/output/csv/mes_tightening_result.csv"
                            " 的 230,048 行是否完整导入",
        "dual_projection": "只重跑 Influx 导入：python poc_demo_data/scripts/"
                           "load_influxdb.py",
        "graph_semantics": "重跑图谱导入：python poc_demo_data/scripts/load_neo4j.py",
        "point_catalog": "重生成字典：python tools/gen_dictionary.py",
        "spec_limits_integrity": "以 mes_process_route 为准重生成字典："
                                 "python tools/gen_dictionary.py",
        "defect_code_domain": "重生成枚举字典：python tools/gen_dictionary.py",
        "vin_referential": "核对 mes_vehicle 是否漏导 4108 台整车",
        "dictionary_fingerprint": "python tools/gen_dictionary.py",
        "influx_param_placement": "核对 param_code 是否被改名或换 measurement",
    }
    return [f"{cid}: {tips.get(cid, '见 detail')}" for cid in blocking]


def _gate(args: argparse.Namespace) -> dict[str, Any]:
    only = [s for s in (args.only or "").split(",") if s.strip()]
    report = _run_checks(only)
    if report["blocking_failures"] and not args.no_strict:
        # 阻断项失败 ⇒ 用 fail 信封（退出码 1），下游据此拒绝执行
        return jac_cli.fail(
            f"数据质量闸门未通过：{len(report['blocking_failures'])} 个阻断项失败 "
            f"{report['blocking_failures']}",
            kind="gate_failed",
            hint="先按 report.remedy 修复数据，再重跑 gate；"
                 "探索期可加 --no-strict 只看报告",
            report=report,
        )
    return jac_cli.ok(report)


def _list(args: argparse.Namespace) -> dict[str, Any]:
    return jac_cli.ok({
        "n_checks": len(CHECKS),
        "checks": [{"id": cid, "name": name, "blocking": blocking,
                    "impact": _IMPACT.get(cid, "")}
                   for cid, name, blocking, _ in CHECKS],
        "rule": "blocking 项 FAIL ⇒ downstream_allowed=false，"
                "所有分析类技能必须停止出数",
    })


_HANDLERS = {"gate": _gate, "list": _list}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser("江淮尊界 S800 POC 数据质量闸门（跨存储 14 项）")

    # ⚠ 每个子命令独立取父 parser：复用同一实例会被 set_defaults 串改
    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("gate", parents=[common()], help="跑闸门")
    p.add_argument("--only", default="",
                   help="只跑指定检查项，逗号分隔，如 dual_projection,vin_referential")
    p.add_argument("--no-strict", action="store_true",
                   help="阻断项失败也返回 ok 信封（退出码 0），仅用于探索")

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
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
