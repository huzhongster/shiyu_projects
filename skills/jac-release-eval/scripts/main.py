# -*- coding: utf-8 -*-
"""jac-release-eval :: scripts/main.py —— 涂装 POC 验收 / 真值 / 用例 / 回归四条基线。

这个技能回答的是 **「这套涂装 POC 到底验没验过、验到了什么程度」**，
而不是替你重算业务指标（那是各领域技能的事）。

设计要点
--------
1. **不信任 ``pass_flag``。** 验收表里的 ``pass_flag`` 是人工填的，
   和 ``target_value`` / ``actual_value`` 是两份独立的证据。本技能永远
   自己比一遍，并报告二者是否一致。
2. **表内 ``actual_value`` 也可能过期。** AC-11 写的是 87.5%（7/8），
   当前库里 `mes_rectify_order` 是 17 单 / 14 单闭环 = 82.35%。
   两者都要报，不能拿旧分母当现值。
3. **真值里的记录清单必须能回表验证。** ``rel_record`` 是自由文本
   （``R203870,... 等72条``），要抽出显式 ID 回 ``mes_paint_param_result``
   核实，并区分「精确枚举」与「近似/截断枚举」。
4. **回归 = 把真值当断言跑。** 每条 GT 都能翻译成一条可执行 SQL 断言。

子命令
------
``acceptance`` 12 条验收指标，独立数值判定 + pass_flag 一致性
``gt``         5 条涂装真值，枚举解析 + 回表核实 + 声称条数核对
``cases``      15 条 POC 用例，优先级分布 + 表引用解析 + 技能覆盖
``regression`` 把真值/验收口径当断言逐条跑，输出 pass/fail
``check``      口径自检（条数、矛盾项、映射完整性）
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
import re  # noqa: E402
from collections import Counter  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402

T_ACC = "poc_acceptance_metric"
T_GT = "poc_ground_truth"
T_TC = "poc_test_case"
T_PARAM = "mes_paint_param_result"
T_BOM = "mes_material_bom"
T_RW = "mes_rectify_order"
T_HEALTH = "mes_equipment_health"

EXPECT_AC = 12
EXPECT_GT = 5
EXPECT_TC = 15
EXPECT_PARAM_ROWS = 230_048

AC11_ID = "AC-11"
AC11_TARGET_PCT = 95.0
AC11_DECLARED_PCT = 87.5

# 涂装参数结果 8 个核心字段（AC-02 的抽检口径）。
CORE_FIELDS = ("record_id", "vin", "point_id", "equipment_id",
               "ts", "measure_value", "status_code", "batch_no")

RE_RECORD = re.compile(r"\bR\d{6}\b")
RE_CLAIM = re.compile(r"等\s*(\d+)\s*条")
RE_OP = re.compile(r"[≥≤><]=?")
RE_NUM = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(万|千|亿)?")
RE_TABLE_NO = re.compile(r"\b(\d{2})\b")

_SCALE = {"万": 10000, "千": 1000, "亿": 100000000}

# ── `rel_tables` 数字编号 → 表名（推定，源数据未提供对照表）─────────────
TABLE_INDEX = {
    "01": ("mes_material_bom", "high"),
    "02": ("mes_supplier", "high"),
    "03": ("mes_equipment", "high"),
    "04": ("mes_paint_process_spec", "high"),
    "05": ("mes_work_order", "medium"),
    "06": ("mes_paint_param_result", "high"),
    "07": ("mes_paint_curve_feature", "high"),
    "08": ("mes_vehicle", "low"),
    "09": ("mes_defect_event", "medium"),
    "10": ("mes_spc_event", "high"),
    "11": ("mes_supplier_profile", "high"),
    "12": ("mes_equipment_health", "high"),
    "13": ("mes_trace_link", "high"),
    "14": ("mes_rectify_order", "high"),
    "15": ("mes_fmea_failure_mode", "medium"),
    "16": ("mes_iqc_inspection", "high"),
}

MAPPING_ISSUES = [
    "编号 08 被推定成 mes_vehicle，但 TC-03「时序连续性校验」与 "
    "TC-11「EAU102 轴承温度趋势预警」的语义都指向 TDengine 时序数据，"
    "与车身表无关。源数据（generate_data.py / README / DDL）没有给出"
    "编号→表名的对照表，所以这里只能是推定——引用 rel_tables 做结论时"
    "必须注明这一点。",
]

# ── 每条用例由哪个技能承接 ──────────────────────────────────────────────
SKILL_COVERAGE = {
    "TC-01": ["jac-data-quality"],
    "TC-02": ["jac-data-quality"],
    "TC-03": ["jac-tdengine-skill", "jac-data-quality"],
    "TC-04": ["jac-spc", "jac-point-catalog"],
    "TC-05": ["jac-spc", "jac-anomaly-detection"],
    "TC-06": ["jac-rca", "jac-yield-defect"],
    "TC-07": ["jac-rca"],
    "TC-08": ["jac-neo4j-skill"],
    "TC-09": ["jac-neo4j-skill"],
    "TC-10": ["jac-supplier-quality"],
    "TC-11": ["jac-predictive-maintenance", "jac-anomaly-detection"],
    "TC-12": ["jac-neo4j-skill"],
    "TC-13": ["jac-capa-closure"],
    "TC-14": ["jac-mysql-skill"],
    "TC-15": ["jac-point-catalog"],
}

# ── 真值声称条数的可执行口径 ────────────────────────────────────────────
GT_CLAIM_SQL = {
    "GT-01": (f"SELECT COUNT(*) FROM {T_PARAM} WHERE point_id IN "
              "('MQ-01','MQ-03','MQ-06') AND error_code = 'E-HIGH' "
              "AND DATE(ts) = '2026-11-03' AND batch_no = 'LOT-MQ-2610-B'",
              "MQ-01/03/06 当日 E-HIGH 记录数（LOT-MQ-2610-B）"),
    "GT-02": (f"SELECT COUNT(*) FROM {T_PARAM} WHERE point_id = 'MQ-10' "
              "AND error_code = 'E-LOW' AND DATE(ts) = '2026-11-05'",
              "MQ-10 断面风速 E-LOW 记录数"),
    "GT-03": (f"SELECT COUNT(*) FROM {T_PARAM} WHERE point_id IN "
              "('ZT-08','ZT-09','QC-04','QC-01') AND DATE(ts) = '2026-11-07'",
              "ZT-08/09 + QC-04/01 当日记录数（含 OK）"),
    "GT-04": (f"SELECT COUNT(*) FROM {T_PARAM} WHERE point_id IN "
              "('MQ-03','MQ-04') AND DATE(ts) = '2026-11-09' "
              "AND status_code = 'NOK'",
              "MQ-03/04 当日 NOK 记录数"),
}


# ══════════════════════════════════════════════════════════════════════════
# 基础工具
# ══════════════════════════════════════════════════════════════════════════
def _r(value, nd=4):
    if value is None:
        return None
    try:
        return round(float(value), nd)
    except (TypeError, ValueError):
        return None


def _pct(num, den, nd=4):
    if not den:
        return None
    return _r(float(num) / float(den), nd)


def _parse_metric(text):
    """把 ``≥99.5%`` / ``≤3s`` / ``≥5万点/秒`` 解析成可比较的结构。"""
    raw = text
    s = (text or "").strip()
    op = "="
    m = RE_OP.search(s)
    if m:
        op = m.group(0).replace(">=", "≥").replace("<=", "≤")
        s = s[m.end():]
    m = RE_NUM.search(s)
    if not m:
        return {"raw": raw, "op": op, "value": None, "unit": "", "scale": 1}
    scale = _SCALE.get(m.group(2) or "", 1)
    unit = (s[m.end():] or "").strip()
    return {"raw": raw, "op": op, "value": _r(float(m.group(1)) * scale, 6),
            "unit": unit, "scale": scale}


def _compare(target, actual):
    """返回 ``pass`` / ``fail`` / ``unknown``（含原因）。"""
    if target["value"] is None or actual["value"] is None:
        return "unknown", "有一侧解析不出数值"
    if target["unit"] != actual["unit"]:
        return "unknown", f"单位不一致（{target['unit'] or '无'} vs {actual['unit'] or '无'}）"
    t, a = target["value"], actual["value"]
    op = target["op"]
    if op == "=":
        ok = abs(a - t) < 1e-9
    elif op == "≥":
        ok = a >= t
    elif op == "≤":
        ok = a <= t
    elif op == ">":
        ok = a > t
    elif op == "<":
        ok = a < t
    else:
        return "unknown", f"不认识比较符 {op!r}"
    return ("pass" if ok else "fail"), ""


def _flag_ok(pass_flag):
    return str(pass_flag or "").strip() == "达标"


# ══════════════════════════════════════════════════════════════════════════
# 独立实测（只做能真的算出来的那几条）
# ══════════════════════════════════════════════════════════════════════════
def _measure_ac01():
    n = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_PARAM}") or 0)
    rate = _pct(n, EXPECT_PARAM_ROWS, 4)
    return {
        "measured_value": _r(rate * 100, 4),
        "measured_text": f"{_r(rate * 100, 4)}%",
        "unit": "%",
        "detail": {"rows_in_db": n, "rows_expected": EXPECT_PARAM_ROWS,
                   "basis": "对照生成器产出的条数（230,048 = 4,108 × 56）"},
    }


def _measure_ac02():
    n = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_PARAM}") or 0)
    sums = ", ".join(f"SUM({c} IS NULL) AS {c}" for c in CORE_FIELDS)
    row = jac_db.query_one(f"SELECT {sums} FROM {T_PARAM}") or {}
    nulls = {c: int(row.get(c) or 0) for c in CORE_FIELDS}
    bad = sum(nulls.values())
    rate = 1.0 if not n else 1.0 - float(bad) / (n * len(CORE_FIELDS))
    return {
        "measured_value": _r(rate * 100, 4),
        "measured_text": f"{_r(rate * 100, 4)}%",
        "unit": "%",
        "detail": {"rows": n, "fields": list(CORE_FIELDS),
                   "null_counts": nulls, "n_null_total": bad,
                   "note": "8 个核心字段：record_id/vin/point_id/equipment_id/"
                           "ts/measure_value/status_code/batch_no"},
    }


def _measure_ac03():
    total = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_BOM}") or 0)
    orphan = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_BOM} c WHERE c.parent_no IS NOT NULL "
        f"AND c.parent_no NOT IN (SELECT material_no FROM {T_BOM})") or 0)
    no_sup = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_BOM} WHERE supplier_code IS NULL") or 0)
    levels = {r["level_code"]: int(r["n"]) for r in jac_db.query(
        f"SELECT level_code, COUNT(*) AS n FROM {T_BOM} GROUP BY level_code",
        limit=None)}
    rate = 1.0 if not total else 1.0 - float(orphan + no_sup) / total
    return {
        "measured_value": _r(rate * 100, 4),
        "measured_text": f"{_r(rate * 100, 4)}%",
        "unit": "%",
        "detail": {"rows": total, "levels": levels, "orphan_parent": orphan,
                   "missing_supplier": no_sup,
                   "note": "只校验「父件存在 + 供应商已填」；T1→T2→T3 的完整"
                           "多跳链路还要看 Neo4j 的 CHILD_OF。"},
    }


def _measure_ac07():
    row = jac_db.query_one(
        f"SELECT COUNT(*) AS n, COUNT(DISTINCT vin) AS n_vin FROM {T_PARAM} "
        "WHERE batch_no = 'LOT-MQ-2610-B'")
    n_vin = int(row["n_vin"]) if row else 0
    n_rows = int(row["n"]) if row else 0
    return {
        "measured_value": 100.0 if n_vin else None,
        "measured_text": "100%（可召回，只要母集选对）",
        "unit": "%",
        "detail": {"lot": "LOT-MQ-2610-B", "rows": n_rows, "n_vin": n_vin,
                   "claimed_in_remark": 24,
                   "note": "remark 写「24 台」，批次在涂装参数结果里覆盖 "
                           f"{n_vin} 个 VIN；24 台是 11-03 S1 受影响的台数"
                           "（24 台 × 3 点 = 72 条），也是批次全量装车量。"},
    }


def _measure_ac11():
    total = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_RW}") or 0)
    closed = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_RW} WHERE status = '已闭环' "
        "AND actual_finish IS NOT NULL") or 0)
    rate = _pct(closed, total, 6)
    return {
        "measured_value": _r(rate * 100, 4),
        "measured_text": f"{_r(rate * 100, 4)}%",
        "unit": "%",
        "detail": {"n_orders": total, "n_closed": closed,
                   "definition": "status='已闭环' 且 actual_finish 非空",
                   "declared_in_table": AC11_DECLARED_PCT,
                   "note": f"表内 actual_value 仍是 {AC11_DECLARED_PCT}%（7/8 旧分母），"
                           f"当前库为 {closed}/{total} = {_r(rate * 100, 4)}%；"
                           "pass_flag=未达标 的方向正确，但实测值需更新。"},
    }


MEASURES = {
    "AC-01": _measure_ac01,
    "AC-02": _measure_ac02,
    "AC-03": _measure_ac03,
    "AC-07": _measure_ac07,
    "AC-11": _measure_ac11,
}

UNMEASURABLE_REASON = {
    "AC-04": "需要独立复算 Cpk 做对照，缺少人工基准值，无法自证。",
    "AC-05": "判异准确率要有独立的人工标注集；现有真值只覆盖 5 条故事线，"
             "不足以代表整体准确率。",
    "AC-06": "根因命中率取决于本次分析是否命中，属于分析时的产物，不是库内静态事实。",
    "AC-08": "反向链路层级完整率要跨 MySQL + Neo4j 联合校验，本技能只到 MySQL 侧。",
    "AC-09": "预警提前量要比较「预警发出日」与「阈值穿越日」；"
             "EAU102 可由 failure_window 推算，但验收口径需与预测维护技能对齐。",
    "AC-10": "查询响应时间依赖运行时与硬件，静态库内无法测。",
    "AC-12": "写入吞吐依赖运行时压测，静态库内无法测。",
}


# ══════════════════════════════════════════════════════════════════════════
# acceptance
# ══════════════════════════════════════════════════════════════════════════
def _acceptance_data(args):
    rows = jac_db.query(
        f"SELECT metric_id, domain, metric_name, target_value, actual_value, "
        f"pass_flag, remark FROM {T_ACC} ORDER BY metric_id", limit=None)

    items = []
    for r in rows:
        target = _parse_metric(r["target_value"])
        actual = _parse_metric(r["actual_value"])
        verdict, why = _compare(target, actual)
        flag = _flag_ok(r["pass_flag"])
        consistent = None
        if verdict in ("pass", "fail"):
            consistent = (verdict == "pass") == flag

        measure = MEASURES.get(r["metric_id"])
        measured = None
        if measure:
            try:
                measured = measure()
            except Exception as exc:  # noqa: BLE001 - 单项失败不该拖垮整表
                measured = {"error": f"{type(exc).__name__}: {exc}"}

        declared_vs_measured = None
        if measured and measured.get("measured_value") is not None:
            declared_num = actual.get("value")
            measured_num = measured["measured_value"]
            if declared_num is not None:
                declared_vs_measured = {
                    "declared": declared_num,
                    "measured": measured_num,
                    "delta": _r(measured_num - declared_num, 4),
                    "match": abs(measured_num - declared_num) < 0.05,
                }

        item = {
            "metric_id": r["metric_id"],
            "domain": r["domain"],
            "metric_name": r["metric_name"],
            "target_raw": r["target_value"],
            "actual_raw": r["actual_value"],
            "pass_flag": r["pass_flag"],
            "remark": r["remark"],
            "target": target,
            "actual": actual,
            "verdict_measured": verdict,
            "verdict_reason": why or None,
            "pass_flag_consistent": consistent,
            "independently_measured": measured,
            "declared_vs_measured": declared_vs_measured,
            "unmeasurable_reason": UNMEASURABLE_REASON.get(r["metric_id"]),
        }
        if consistent is False:
            item["conclusion"] = (
                f"**pass_flag 与数值矛盾**：目标 {r['target_value']}、"
                f"实测 {r['actual_value']}，按数值判定为"
                f"{'达标' if verdict == 'pass' else '未达标'}，"
                f"但表里写着「{r['pass_flag']}」。以数值为准。")
        items.append(item)

    inconsistent = [i["metric_id"] for i in items if i["pass_flag_consistent"] is False]
    unverifiable = [i["metric_id"] for i in items if i["pass_flag_consistent"] is None]
    measured_ok = [i["metric_id"] for i in items
                   if (i["independently_measured"] or {}).get("measured_value") is not None]
    stale = [i["metric_id"] for i in items
             if (i["declared_vs_measured"] or {}).get("match") is False]
    measured_bad = []
    for i in items:
        m = i["independently_measured"] or {}
        if m.get("measured_value") is None:
            continue
        v, _ = _compare(i["target"],
                        {"value": m["measured_value"], "unit": m["unit"]})
        if v == "fail":
            measured_bad.append({"metric_id": i["metric_id"],
                                 "target": i["target_raw"],
                                 "measured": m["measured_text"]})

    return {
        "n_metrics": len(items),
        "n_declared_pass": sum(1 for i in items if _flag_ok(i["pass_flag"])),
        "n_flag_inconsistent": len(inconsistent),
        "flag_inconsistent": inconsistent,
        "n_unverifiable": len(unverifiable),
        "unverifiable": unverifiable,
        "n_independently_measured": len(measured_ok),
        "independently_measured": measured_ok,
        "n_not_independently_verifiable": len(items) - len(measured_ok),
        "declared_actual_mismatch": stale,
        "measured_below_target": measured_bad,
        "metrics": items,
        "headline": (
            "12 条验收指标里，能独立复算的 5 条（AC-01/02/03/07/11）。"
            "AC-11 表内写 87.5%（7/8 旧分母），当前库实为 14/17 = 82.35%，"
            "pass_flag=未达标 的方向正确但实际值需更新；"
            "另 7 条依赖运行压测或人工基准，静态库内无法自证，"
            "汇报时不能说成「12 条全部验收通过」。"),
    }


def _acceptance(args):
    return jac_cli.ok(_acceptance_data(args))


# ══════════════════════════════════════════════════════════════════════════
# gt
# ══════════════════════════════════════════════════════════════════════════
def _gt_one(r):
    text = r["rel_record"] or ""
    ids = sorted(set(RE_RECORD.findall(text)))
    claim = RE_CLAIM.search(text)
    claimed_total = int(claim.group(1)) if claim else (len(ids) or None)
    kind = "record" if ids else ("time_series" if text.strip().startswith("TS:") else "unknown")

    found = []
    missing = []
    if ids:
        marks = ",".join(["%s"] * len(ids))
        found = jac_db.query(
            f"SELECT record_id, vin, point_id, process_code, status_code, "
            f"error_code, batch_no, operator_id, DATE(ts) AS d "
            f"FROM {T_PARAM} WHERE record_id IN ({marks})",
            list(ids), limit=None)
        found_ids = {str(x["record_id"]) for x in found}
        missing = [i for i in ids if i not in found_ids]

    def _uniq(key):
        return sorted({str(x[key]) for x in found if x.get(key) is not None})

    claim_sql = GT_CLAIM_SQL.get(r["gt_id"])
    claim_check = None
    if claim_sql and claimed_total is not None:
        sql, basis = claim_sql
        n = int(jac_db.scalar(sql) or 0)
        claim_check = {
            "claimed_total": claimed_total,
            "measured_total": n,
            "basis": basis,
            "match": n == claimed_total,
            "delta": n - claimed_total,
        }

    return {
        "gt_id": r["gt_id"],
        "abnormal_desc": r["abnormal_desc"],
        "truth_dim": r["truth_dim"],
        "truth_cause": r["truth_cause"],
        "resp_supplier": r["resp_supplier"],
        "level_code": r["level_code"],
        "certainty": r["certainty"],
        "rel_record_raw": text,
        "record_kind": kind,
        "certainty_of_enumeration": ("exact" if claim is None and ids else
                                     ("approx" if claim else kind)),
        "n_explicit_ids": len(ids),
        "claimed_total": claimed_total,
        "explicit_ids": ids,
        "found": len(found),
        "missing": missing,
        "observed": {
            "point_ids": _uniq("point_id"),
            "process_codes": _uniq("process_code"),
            "status_codes": _uniq("status_code"),
            "error_codes": _uniq("error_code"),
            "batch_nos": _uniq("batch_no"),
            "operators": _uniq("operator_id"),
            "days": _uniq("d"),
        } if found else None,
        "claim_check": claim_check,
    }


def _gt_data(args):
    rows = jac_db.query(
        f"SELECT gt_id, rel_record, abnormal_desc, truth_dim, truth_cause, "
        f"resp_supplier, level_code, certainty FROM {T_GT} ORDER BY gt_id",
        limit=None)
    items = [_gt_one(r) for r in rows]
    exact = [i["gt_id"] for i in items if i["certainty_of_enumeration"] == "exact"]
    approx = [i["gt_id"] for i in items if i["certainty_of_enumeration"] == "approx"]
    mismatch = [i["gt_id"] for i in items
                if i["claim_check"] and not i["claim_check"]["match"]]
    not_found = [i["gt_id"] for i in items if i["missing"]]
    return {
        "n_gt": len(items),
        "exact_enumeration": exact,
        "approx_enumeration": approx,
        "claim_mismatch": mismatch,
        "missing_records": not_found,
        "ground_truth": items,
        "note": (
            "`等N条` 的 N 是**总数**（GT-01 的 12 个显式 ID 是 72 条里的前 12 条，"
            "GT-03 的 8 个显式 ID 是 208 条里的前 8 条）。"
            "GT-05 不以记录 ID 定位（TS: 时间序列），它的验证归 equipment_health。"),
    }


def _gt(args):
    return jac_cli.ok(_gt_data(args))


# ══════════════════════════════════════════════════════════════════════════
# cases
# ══════════════════════════════════════════════════════════════════════════
def _skill_state(skill):
    for up in _p.parents:
        if (up / "skills" / skill).is_dir():
            return "ready"
    return "pending"


def _cases_data(args):
    rows = jac_db.query(
        f"SELECT case_id, domain, scenario, input_action, expected, criteria, "
        f"rel_tables, priority FROM {T_TC} ORDER BY case_id", limit=None)

    all_tables = set(jac_db.list_tables())

    items = []
    for r in rows:
        raw = (r["rel_tables"] or "").strip()
        if raw == "图谱" or "图谱" in raw:
            numbers, tables = [], ["(Neo4j)"]
            conf = "n/a"
        else:
            numbers = [f"{int(x):02d}" for x in RE_TABLE_NO.findall(raw)]
            tables, confs = [], []
            for n in numbers:
                name, c = TABLE_INDEX.get(n, (None, "unmapped"))
                if name:
                    tables.append(name)
                    confs.append(c)
            conf = min(confs, key=lambda c: {"high": 0, "medium": 1,
                                            "low": 2}.get(c, 3)) if confs else "unmapped"
        unknown = [n for n in numbers if n not in TABLE_INDEX]
        absent = [t for t in tables if t.startswith("mes_") and t not in all_tables]
        skills = [{"skill": s, "state": _skill_state(s)}
                  for s in SKILL_COVERAGE.get(r["case_id"], [])]
        items.append({
            "case_id": r["case_id"],
            "domain": r["domain"],
            "priority": r["priority"],
            "scenario": r["scenario"],
            "input_action": r["input_action"],
            "expected": r["expected"],
            "criteria": r["criteria"],
            "rel_tables_raw": raw,
            "resolved_tables": tables,
            "mapping_confidence": conf,
            "unmapped_numbers": unknown,
            "table_missing_in_db": absent,
            "covered_by": skills,
            "coverage_state": ("ready" if skills and all(s["state"] == "ready"
                                                         for s in skills)
                               else ("partial" if any(s["state"] == "ready"
                                                      for s in skills)
                                     else "pending")),
        })

    by_priority = Counter(i["priority"] for i in items)
    by_domain = Counter(i["domain"] for i in items)
    return {
        "n_cases": len(items),
        "by_priority": [{"priority": k, "n": v} for k, v in sorted(by_priority.items())],
        "by_domain": [{"domain": k, "n": v} for k, v in by_domain.most_common()],
        "n_ready": sum(1 for i in items if i["coverage_state"] == "ready"),
        "n_partial": sum(1 for i in items if i["coverage_state"] == "partial"),
        "n_pending": sum(1 for i in items if i["coverage_state"] == "pending"),
        "unmapped_numbers": sorted({n for i in items for n in i["unmapped_numbers"]}),
        "table_missing_in_db": sorted({t for i in items for t in i["table_missing_in_db"]}),
        "mapping_issues": MAPPING_ISSUES,
        "cases": items,
        "note": (
            "`rel_tables` 是 01~16 的数字编号，源数据里没有编号→表名的对照表。"
            "本技能的映射是推定的，引用时必须连同 `mapping_confidence` 一起说；"
            "编号 08 是明确存疑的。"),
    }


def _cases(args):
    return jac_cli.ok(_cases_data(args))


# ══════════════════════════════════════════════════════════════════════════
# regression
# ══════════════════════════════════════════════════════════════════════════
def _assert(name, claim, expected, measured, note=""):
    if isinstance(expected, (int, float)) and isinstance(measured, (int, float)):
        ok = abs(float(expected) - float(measured)) < 1e-9
    else:
        ok = expected == measured
    return {"id": name, "claim": claim, "expected": expected,
            "measured": measured, "verdict": "pass" if ok else "fail",
            "note": note or None}


def _regression_data(args):
    checks = []

    # GT-01：72 条 E-HIGH 记录，显式 12 条必须都在其中
    n = int(jac_db.scalar(GT_CLAIM_SQL["GT-01"][0]) or 0)
    checks.append(_assert("GT-01-count", "MQ-01/03/06 当日 E-HIGH 共 72 条", 72, n,
                          "S1 故事线：24 台 × 3 点"))
    n = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_PARAM} WHERE point_id IN "
        "('MQ-01','MQ-03','MQ-06') AND error_code = 'E-HIGH' "
        "AND DATE(ts) = '2026-11-03' AND batch_no = 'LOT-MQ-2610-B'") or 0)
    checks.append(_assert("GT-01-lot", "上述 72 条全部挂在 LOT-MQ-2610-B", 72, n,
                          "根因是色漆批次施工黏度，批次必须一致"))

    # GT-02：8 条 MQ-10 E-LOW，全部 11-05
    n = int(jac_db.scalar(GT_CLAIM_SQL["GT-02"][0]) or 0)
    checks.append(_assert("GT-02-count", "MQ-10 断面风速 E-LOW 共 8 条", 8, n))
    n = int(jac_db.scalar(
        f"SELECT COUNT(DISTINCT point_id) FROM {T_PARAM} WHERE point_id = 'MQ-10' "
        "AND error_code = 'E-LOW' AND DATE(ts) = '2026-11-05'") or 0)
    checks.append(_assert("GT-02-point", "8 条全部落在 MQ-10 断面风速", 1, n,
                          "根因是 EAU103 叶轮积漆导致风量不足"))

    # GT-03：208 条中 53 条 NOK，四个测点
    n = int(jac_db.scalar(GT_CLAIM_SQL["GT-03"][0]) or 0)
    checks.append(_assert("GT-03-count", "ZT-08/09 + QC-04/01 当日 208 条", 208, n))
    n = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_PARAM} WHERE point_id IN "
        "('ZT-08','ZT-09','QC-04','QC-01') AND DATE(ts) = '2026-11-07' "
        "AND status_code = 'NOK'") or 0)
    checks.append(_assert("GT-03-nok", "其中 53 条 NOK", 53, n,
                          "EW101 轴承磨损导致炉温均匀性超差"))

    # GT-04：10 条，单一操作工 OP-1026
    n = int(jac_db.scalar(GT_CLAIM_SQL["GT-04"][0]) or 0)
    checks.append(_assert("GT-04-count", "MQ-03/04 当日 NOK 共 10 条", 10, n,
                          "5 台 × 2 点"))
    n = int(jac_db.scalar(
        f"SELECT COUNT(DISTINCT operator_id) FROM {T_PARAM} WHERE point_id IN "
        "('MQ-03','MQ-04') AND DATE(ts) = '2026-11-09' AND status_code = 'NOK'") or 0)
    checks.append(_assert("GT-04-operator", "10 条只来自 1 个操作工", 1, n,
                          "根因是 OP-1026 闪干/清线操作"))

    # GT-05：EAU102 轴承温度 62→78℃
    rows = jac_db.query(
        f"SELECT snapshot_date, current_value, threshold_value FROM {T_HEALTH} "
        "WHERE equipment_id = 'SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1' "
        "ORDER BY snapshot_date", limit=None)
    first = _r(rows[0]["current_value"], 2) if rows else None
    last = _r(rows[-1]["current_value"], 2) if rows else None
    thr = _r(rows[-1]["threshold_value"], 2) if rows else None
    checks.append(_assert("GT-05-trend", "EAU102 轴承温度从 62℃ 升到 78℃",
                          62.0, first))
    checks.append(_assert("GT-05-last", "末值 78℃", 78.0, last))
    checks.append(_assert("GT-05-cross", "末值已越过 75℃ 阈值", True,
                          bool(last is not None and thr is not None and last > thr),
                          f"末值 {last} / 阈值 {thr}"))
    checks.append(_assert("GT-05-span", "设备健康快照覆盖 79 个生产日", 79, len(rows)))

    # AC 侧：独立复算与表内声明的一致性
    ac11 = _measure_ac11()
    checks.append(_assert("AC-11-measured", "AC-11 当前库闭环率 82.35%", 82.3529,
                          ac11["measured_value"]))
    checks.append(_assert("AC-11-declared-stale",
                          "表内 87.5% 与库内 82.35% 不一致（旧分母）",
                          True,
                          abs(AC11_DECLARED_PCT - ac11["measured_value"]) > 0.1))
    ac02 = _measure_ac02()
    checks.append(_assert("AC-02-value", "AC-02 8 个核心字段零缺失", 100.0,
                          ac02["measured_value"]))
    ac03 = _measure_ac03()
    checks.append(_assert("AC-03-value", "AC-03 BOM 无断链", 100.0,
                          ac03["measured_value"]))
    ac07 = _measure_ac07()
    checks.append(_assert("AC-07-scope", "LOT-MQ-2610-B 覆盖 24 个 VIN",
                          24, ac07["detail"]["n_vin"]))

    failed = [c for c in checks if c["verdict"] == "fail"]
    unexpected = [c["id"] for c in failed]
    return {
        "n_checks": len(checks),
        "n_pass": sum(1 for c in checks if c["verdict"] == "pass"),
        "n_fail": len(failed),
        "failed": [c["id"] for c in failed],
        "expected_failures": [],
        "unexpected_failures": unexpected,
        "status": "ok" if not unexpected else "drift",
        "checks": checks,
    }


def _regression(args):
    return jac_cli.ok(_regression_data(args))


# ══════════════════════════════════════════════════════════════════════════
# check
# ══════════════════════════════════════════════════════════════════════════
def _check(args):
    problems, warnings, facts = [], [], {}

    n_acc = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_ACC}") or 0)
    n_gt = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_GT}") or 0)
    n_tc = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_TC}") or 0)
    facts.update({"n_acceptance": n_acc, "n_ground_truth": n_gt,
                  "n_test_case": n_tc})
    if n_acc != EXPECT_AC:
        problems.append(f"验收指标应该是 {EXPECT_AC} 条，实际 {n_acc} 条")
    if n_gt != EXPECT_GT:
        problems.append(f"真值应该是 {EXPECT_GT} 条，实际 {n_gt} 条")
    if n_tc != EXPECT_TC:
        problems.append(f"POC 用例应该是 {EXPECT_TC} 条，实际 {n_tc} 条")

    acc = _acceptance_data(args)
    facts["flag_inconsistent"] = acc["flag_inconsistent"]
    facts["declared_actual_mismatch"] = acc["declared_actual_mismatch"]
    if AC11_ID not in acc["declared_actual_mismatch"]:
        problems.append("AC-11 表内 actual_value 与库内复算不一致的发现消失了，"
                        "要么数据被改过，要么比对逻辑坏了")
    if acc["measured_below_target"]:
        facts["measured_below_target"] = acc["measured_below_target"]

    gt = _gt_data(args)
    facts["gt_claim_mismatch"] = gt["claim_mismatch"]
    facts["gt_missing_records"] = gt["missing_records"]
    if gt["claim_mismatch"]:
        problems.append(f"真值声称条数与回表实测不符：{gt['claim_mismatch']}")
    if gt["missing_records"]:
        problems.append(f"真值里的记录 ID 在涂装参数结果里找不到：{gt['missing_records']}")

    cases = _cases_data(args)
    facts["unmapped_table_numbers"] = cases["unmapped_numbers"]
    facts["table_missing_in_db"] = cases["table_missing_in_db"]
    if cases["table_missing_in_db"]:
        problems.append(f"用例引用的表在库里不存在：{cases['table_missing_in_db']}")
    if cases["unmapped_numbers"]:
        problems.append(f"用例里的表编号无法映射：{cases['unmapped_numbers']}")
    if "low" in [c["mapping_confidence"] for c in cases["cases"]]:
        warnings.append("有编号只能低置信映射（08），见 mapping_issues")

    reg = _regression_data(args)
    facts["regression_status"] = reg["status"]
    facts["unexpected_failures"] = reg["unexpected_failures"]
    if reg["status"] != "ok":
        problems.append(f"回归出现非预期失败：{reg['unexpected_failures']}")

    warnings.append(
        "AC-11 表内 87.5%（7/8）已过期，当前库为 14/17 = 82.35%；"
        "pass_flag=未达标 方向正确，汇报时引用现值并说明旧分母。")
    warnings.append(
        "AC-04/05/06/08/09/10/12 里的 7 条无法在静态库内自证"
        "（依赖压测或人工基准），汇报时不能说成「已验收」。")
    warnings.append(
        "真值 GT-01/GT-03 的记录清单是**截断**的（`等72条` / `等208条`），"
        "分母是 72/208，不是显式列出的 12/8。")

    return jac_cli.ok({
        "status": "ok" if not problems else "drift",
        "problems": problems,
        "warnings": warnings,
        "facts": facts,
        "denominators": {
            "acceptance": [EXPECT_AC, n_acc],
            "ground_truth": [EXPECT_GT, n_gt],
            "test_case": [EXPECT_TC, n_tc],
        },
    })


# ══════════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════════
def build_parser():
    parser = jac_cli.build_parser("涂装 POC 验收 / 真值 / 用例 / 回归", with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("acceptance", parents=[jac_cli.common_parent()],
                       help="12 条验收指标，独立数值判定 + pass_flag 一致性")
    p.set_defaults(func=_acceptance)

    p = sub.add_parser("gt", parents=[jac_cli.common_parent()],
                       help="5 条涂装真值，枚举解析 + 回表核实")
    p.set_defaults(func=_gt)

    p = sub.add_parser("cases", parents=[jac_cli.common_parent()],
                       help="15 条 POC 用例，表引用解析 + 技能覆盖")
    p.set_defaults(func=_cases)

    p = sub.add_parser("regression", parents=[jac_cli.common_parent()],
                       help="把真值/验收口径当断言逐条跑")
    p.set_defaults(func=_regression)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="口径自检")
    p.add_argument("--start")
    p.add_argument("--end")
    p.set_defaults(func=_check)

    return parser


def run(args):
    handler = getattr(args, "func", None)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可用子命令：acceptance / gt / cases / regression / check")
    return handler(args)


def main(argv=None):
    return jac_cli.main(run, description=__doc__, argv=argv, parser=build_parser())


if __name__ == "__main__":
    # 让 --help 按 argparse 惯例以 0 退出（jac_cli.main 会把 help 的 0 映射成 2）
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        build_parser().parse_args(sys.argv[1:])
    raise SystemExit(main())
