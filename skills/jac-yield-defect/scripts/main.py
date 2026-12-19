# -*- coding: utf-8 -*-
"""jac-yield-defect :: 涂装产出率与缺陷分析。

回答两个问题——**这批车一次做对了吗**（车级）、**没做对的是哪些**（缺陷侧）。

真源
----
* ``mes_paint_param_result``（230,048 = 4,108 台 × 56 点）
* ``mes_vehicle``（4,108 台 / 79 个生产日）
* ``mes_defect_event``（190 条涂装缺陷事件）
* ``mes_paint_process_spec``（56 点 / 10 个工序，用于缺陷→参数点映射）

设计要点
--------
* 车级指标分母是**台车**，点级合格率分母才是参数记录，两者不能混。
* 生产日 = 真正排产的日期（79 天），不是日历天减周日。
* 缺陷帕累托按代码/工位/部位/严重度/检出方式/周分桶。
* 缺陷→参数点的映射按缺陷码语义 + 工位工序，不强行 join 放大行数。

子命令
------
    summary   [--days] [--start] [--end]
    pareto    [--by code|station|part|severity|method|week] [--top]
    trend     [--bucket week|day] [--days]
    trace     --vin
    correlate [--days]
    check
"""
from __future__ import annotations

import pathlib
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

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
T_VEH = "mes_vehicle"
T_DEFECT = "mes_defect_event"
T_SPEC = "mes_paint_process_spec"

DPHU_UNIT = 1000
NOK = "status_code = 'NOK'"

#: 缺陷码 → 相关参数点 / 期望异常码（用于"缺陷能不能追到参数异常"）
DEFECT_POINTS = {
    "D-COL": (("MQ-03", "QC-02"), ("E-HIGH",)),
    "D-SAG": (("MQ-01", "MQ-06", "QC-01"), ("E-HIGH",)),
    "D-ORO": (("MQ-05", "MQ-10"), ("E-HIGH", "E-LOW")),
    "D-ADH": (("QC-04", "ZT-08"), ("E-HIGH", "E-LOW")),
    "D-PRT": (("MQ-08", "MQ-10"), ("E-HIGH", "E-LOW")),
    "D-PIN": (("MQ-07", "MQ-08"), ("E-HIGH", "E-LOW")),
    "D-BLM": (("ZT-01", "ZT-02", "MQ-07"), ("E-HIGH", "E-LOW")),
    "D-CRA": (("ZT-05", "MQ-10"), ("E-HIGH", "E-LOW")),
    "D-GLS": (("MQ-04", "QC-03"), ("E-LOW",)),
    "D-SEAL": (("RW-01", "RW-02"), ("E-HIGH", "E-LOW")),
}
DEFECT_CODE_TEXT = {
    "D-COL": "色差", "D-SAG": "流挂", "D-ORO": "桔皮", "D-ADH": "附着力不足",
    "D-PRT": "颗粒", "D-PIN": "针孔", "D-BLM": "发花", "D-CRA": "缩孔",
    "D-GLS": "光泽不足", "D-SEAL": "密封不良",
}
ALLOWED_CODES = set(DEFECT_CODE_TEXT)

CAVEATS = [
    "车级指标分母是台车（4,108），点级合格率分母才是参数记录（230,048）",
    "生产日 = 真正排产日期（79 天），不是日历天减周日",
    "缺陷事件与参数 NOK 是两条链路，可解释率只说明可关联性，不是因果",
    "disposition/status 在本数据集里是常量（返修/已关闭），不作分析维度",
    "规格限只来自 conf/jac_spec_limits.json，不用样本 ±3σ 反推",
]


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def _d(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().replace("T", " ")[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"无法解析日期：{value!r}（要 YYYY-MM-DD）")


def _bounds() -> tuple[date, date]:
    row = jac_db.query_one(
        f"SELECT MIN(produce_date) AS a, MAX(produce_date) AS b FROM {T_VEH}")
    return (_d(row["a"]) or date(2026, 8, 13)), (_d(row["b"]) or date(2026, 11, 12))


def _resolve_window(args) -> tuple[date, date]:
    first, last = _bounds()
    start = _d(getattr(args, "start", None))
    end = _d(getattr(args, "end", None)) or last
    days = int(getattr(args, "days", 0) or 0)
    if start is None:
        start = end - timedelta(days=days) if days > 0 else first
    if end < start:
        raise ValueError(f"窗口终点早于起点：{start} > {end}")
    return start, end


def _pct(num, den, nd=4):
    return round(num / den, nd) if den else None


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _defects(start: date, end: date) -> list[dict]:
    return jac_db.query(
        "SELECT event_id, vin, station_code, defect_part, defect_particle, "
        "defect_code, defect_desc, detect_method, severity, detect_time, "
        "disposition, status FROM " + T_DEFECT +
        " WHERE detect_time BETWEEN %s AND %s ORDER BY detect_time",
        (f"{start} 00:00:00", f"{end} 23:59:59"), limit=None)


def _vehicles(start: date, end: date) -> list[dict]:
    return jac_db.query(
        "SELECT vin, order_no, vehicle_model, config_name, color, produce_date, shift "
        f"FROM {T_VEH} WHERE produce_date BETWEEN %s AND %s",
        (start.isoformat(), end.isoformat()), limit=None)


def _param_counts(start: date, end: date) -> dict:
    row = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(" + NOK + ") AS nok "
        f"FROM {T_PARAM} WHERE ts BETWEEN %s AND %s",
        (f"{start} 00:00:00", f"{end} 23:59:59")) or {}
    n = int(row.get("n") or 0)
    nok = int(row.get("nok") or 0)
    return {"n_records": n, "n_ok": n - nok, "n_nok": nok}


def _station_process() -> dict[str, str]:
    return {str(r["station_code"]): str(r["process_code"])
            for r in jac_db.query(
                "SELECT DISTINCT station_code, process_code FROM " + T_SPEC,
                limit=None)}


def _nok_rows(start: date, end: date) -> list[dict]:
    return jac_db.query(
        "SELECT vin, DATE(ts) AS day, point_id, process_code, param_name, "
        "station_code, error_code, measure_value, unit, status_code FROM " + T_PARAM +
        " WHERE ts BETWEEN %s AND %s AND " + NOK + " ORDER BY ts",
        (f"{start} 00:00:00", f"{end} 23:59:59"), limit=None)


# --------------------------------------------------------------------------- #
# summary
# --------------------------------------------------------------------------- #
def _summary(args) -> dict:
    start, end = _resolve_window(args)
    defects = _defects(start, end)
    vehicles = _vehicles(start, end)
    pc = _param_counts(start, end)
    prod_days = {_d(r["produce_date"]) for r in vehicles if r.get("produce_date")}
    n_veh = len(vehicles)
    n_def = len(defects)
    bad_vins = {r["vin"] for r in defects if r.get("vin")}
    ftt = _pct(n_veh - len(bad_vins), n_veh)
    point_rate = _pct(pc["n_ok"], pc["n_records"])
    dphu = round(n_def / n_veh * DPHU_UNIT, 2) if n_veh else None
    slots = jac_db.query(
        "SELECT COUNT(*) AS groups_, SUM(n) AS total FROM ("
        "SELECT produce_date, shift, COUNT(*) AS n FROM " + T_VEH +
        " WHERE produce_date BETWEEN %s AND %s GROUP BY produce_date, shift) t",
        (start.isoformat(), end.isoformat()))
    slot = slots[0] if slots else {"groups_": 0, "total": 0}
    by_code = Counter(str(r.get("defect_code")) for r in defects)
    by_sev = Counter(str(r.get("severity")) for r in defects)
    return jac_cli.ok({
        "window": {"start": start.isoformat(), "end": end.isoformat(),
                   "production_days": len(prod_days),
                   "calendar_days": (end - start).days + 1},
        "empty_window": n_veh == 0,
        "denominator": {"vehicles": n_veh, "param_records": pc["n_records"],
                        "production_slots": int(slot.get("groups_") or 0)},
        "yield": {
            "first_time_through": ftt,
            "n_bad_vehicles": len(bad_vins),
            "point_pass_rate": point_rate,
            "n_ok_records": pc["n_ok"], "n_nok_records": pc["n_nok"],
            "dphu": dphu,
            "defects_per_production_day": round(n_def / len(prod_days), 2)
            if prod_days else None,
        },
        "defects": {
            "n_events": n_def, "n_vehicles_with_defect": len(bad_vins),
            "by_code": dict(by_code.most_common()),
            "by_severity": dict(by_sev.most_common()),
            "top_code": by_code.most_common(1)[0] if by_code else None,
        },
        "cross_check": {
            "vehicle_rows": n_veh,
            "production_slot_total": int(slot.get("total") or 0),
            "slots_match_vehicles": int(slot.get("total") or 0) == n_veh,
            "note": "production slot = produce_date × shift 分组；"
                    "本数据集每班 26 台、共 158 组",
        },
        "caveats": CAVEATS,
    })


# --------------------------------------------------------------------------- #
# pareto
# --------------------------------------------------------------------------- #
def _pareto(args) -> dict:
    start, end = _resolve_window(args)
    defects = _defects(start, end)
    by = args.by
    station_proc = _station_process()
    points_by_station: dict[str, set[str]] = defaultdict(set)
    for r in jac_db.query("SELECT station_code, point_id FROM " + T_SPEC, limit=None):
        points_by_station[str(r["station_code"])].add(str(r["point_id"]))

    def key_of(r: dict) -> str:
        if by == "code":
            return str(r.get("defect_code") or "—")
        if by == "station":
            return str(r.get("station_code") or "—")
        if by == "part":
            return str(r.get("defect_part") or "—")
        if by == "severity":
            return str(r.get("severity") or "—")
        if by == "method":
            return str(r.get("detect_method") or "—")
        d = _d(str(r.get("detect_time"))[:10]) if r.get("detect_time") else None
        return _week_start(d).isoformat() if d else "—"

    counts = Counter(key_of(r) for r in defects)
    total = sum(counts.values())
    items = []
    cum = 0
    for key, n in counts.most_common():
        cum += n
        item = {"key": key, "n": n, "share": _pct(n, total),
                "cumulative_share": _pct(cum, total)}
        if by == "station":
            item["process_code"] = station_proc.get(key)
            item["has_param_points"] = bool(points_by_station.get(key))
            item["n_param_points"] = len(points_by_station.get(key, ()))
        items.append(item)
    top_n = max(1, int(args.top))
    top3_share = round(sum(x["n"] for x in items[:3]) / total, 4) if total else None
    return jac_cli.ok({
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "by": by, "n_events": total, "n_categories": len(items),
        "top": items[:top_n], "all": items,
        "top3_share": top3_share,
        "concentrated": bool(top3_share is not None and top3_share >= 0.60),
        "caveats": CAVEATS,
    })


# --------------------------------------------------------------------------- #
# trend
# --------------------------------------------------------------------------- #
def _trend(args) -> dict:
    start, end = _resolve_window(args)
    defects = _defects(start, end)
    vehicles = _vehicles(start, end)
    params = _param_counts(start, end)
    bucket = args.bucket
    buckets: dict[str, dict] = defaultdict(
        lambda: {"n_defect": 0, "n_vehicles": 0, "n_param": 0, "n_nok": 0})
    for r in vehicles:
        d = _d(r["produce_date"])
        key = (_week_start(d).isoformat() if bucket == "week" else d.isoformat())
        buckets[key]["n_vehicles"] += 1
    for r in defects:
        d = _d(str(r.get("detect_time"))[:10]) if r.get("detect_time") else None
        if not d:
            continue
        key = (_week_start(d).isoformat() if bucket == "week" else d.isoformat())
        buckets[key]["n_defect"] += 1
    # 参数记录按时间窗粗分到桶（周/日），用于同桶 NOK 率
    for r in jac_db.query(
            "SELECT DATE(ts) AS d, COUNT(*) AS n, SUM(" + NOK + ") AS nok "
            f"FROM {T_PARAM} WHERE ts BETWEEN %s AND %s GROUP BY DATE(ts)",
            (f"{start} 00:00:00", f"{end} 23:59:59"), limit=None):
        d = _d(r["d"])
        key = (_week_start(d).isoformat() if bucket == "week" else d.isoformat())
        buckets[key]["n_param"] += int(r["n"] or 0)
        buckets[key]["n_nok"] += int(r["nok"] or 0)
    rows = []
    for key in sorted(buckets):
        b = buckets[key]
        rows.append({
            "bucket": key,
            "n_defect": b["n_defect"], "n_vehicles": b["n_vehicles"],
            "defect_rate": _pct(b["n_defect"], b["n_vehicles"]),
            "dphu": round(b["n_defect"] / b["n_vehicles"] * DPHU_UNIT, 2)
            if b["n_vehicles"] else None,
            "n_param": b["n_param"], "n_nok": b["n_nok"],
            "param_nok_rate": _pct(b["n_nok"], b["n_param"]),
        })
    if len(rows) >= 3:
        k = max(1, len(rows) // 3)
        head = [r["defect_rate"] for r in rows[:k] if r["defect_rate"] is not None]
        tail = [r["defect_rate"] for r in rows[-k:] if r["defect_rate"] is not None]
        head_avg = round(sum(head) / len(head), 4) if head else None
        tail_avg = round(sum(tail) / len(tail), 4) if tail else None
        improved = bool(head_avg and tail_avg is not None and tail_avg < head_avg / 2)
    else:
        head_avg = tail_avg = None
        improved = None
    peak = max(rows, key=lambda r: r["n_defect"]) if rows else None
    return jac_cli.ok({
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "bucket": bucket, "n_buckets": len(rows),
        "buckets": rows,
        "peak": peak,
        "head_vs_tail": {"head_avg": head_avg, "tail_avg": tail_avg,
                         "improved": improved,
                         "note": "判据是 tail < head/2，只是启发式，不是假设检验"},
        "param_totals": params,
        "caveats": CAVEATS,
    })


# --------------------------------------------------------------------------- #
# trace
# --------------------------------------------------------------------------- #
def _defect_match(defect: dict, nok_by_vin_day: dict, station_proc: dict[str, str],
                  points_by_station: dict[str, set[str]]) -> dict:
    code = str(defect.get("defect_code") or "")
    station = str(defect.get("station_code") or "")
    d = _d(str(defect.get("detect_time"))[:10]) if defect.get("detect_time") else None
    vin = str(defect.get("vin") or "")
    points, expected_err = DEFECT_POINTS.get(code, ((), ()))
    process = station_proc.get(station)
    route_points = sorted(points_by_station.get(station, ()))
    candidates = nok_by_vin_day.get((vin, d.isoformat() if d else ""), [])
    matched = [r for r in candidates if str(r["point_id"]) in points
               and (not expected_err or str(r.get("error_code")) in expected_err)]
    station_nok = [r for r in candidates if str(r.get("process_code")) == process]
    if not points:
        judge = "unlinkable"
        why = f"{code} 没有参数点映射，结构上无法追到参数异常"
    elif matched:
        judge = "code_matched"
        why = "同日同 VIN 在映射参数点上找到同语义 NOK"
    elif station_nok:
        judge = "station_matched_only"
        why = "同工序有 NOK，但点位/异常码语义对不上"
    else:
        judge = "no_nok_on_vin"
        why = "该 VIN 当日没有相关参数 NOK"
    return {
        "defect_code": code, "defect_text": DEFECT_CODE_TEXT.get(code, ""),
        "station_code": station, "process_code": process,
        "judge": judge, "why": why,
        "route_points": route_points,
        "expected_error_codes": list(expected_err),
        "nok_records": candidates[:10],
        "n_matched": len(matched), "n_station_nok": len(station_nok),
    }


def _trace(args) -> dict:
    vin = (args.vin or "").strip()
    if not vin:
        return jac_cli.fail("缺少 --vin", kind="bad_input")
    veh = jac_db.query_one(
        "SELECT vin, order_no, vehicle_model, config_name, color, produce_date, shift "
        f"FROM {T_VEH} WHERE vin = %s", (vin,))
    if not veh:
        return jac_cli.fail(f"VIN {vin!r} 不存在", kind="not_found")
    defects = jac_db.query(
        "SELECT event_id, vin, station_code, defect_part, defect_code, defect_desc, "
        "severity, detect_time, disposition FROM " + T_DEFECT +
        " WHERE vin = %s ORDER BY detect_time", (vin,), limit=None)
    params = jac_db.query(
        "SELECT point_id, process_code, process_name, param_name, equipment_id, "
        "measure_value, target_value, lower_limit, upper_limit, unit, status_code, "
        "error_code, ts FROM " + T_PARAM + " WHERE vin = %s ORDER BY point_id",
        (vin,), limit=None)
    nok_by_vin_day = defaultdict(list)
    for r in params:
        if str(r.get("status_code")) == "NOK":
            nok_by_vin_day[(vin, str(r["ts"])[:10])].append(r)
    station_proc = _station_process()
    points_by_station: dict[str, set[str]] = defaultdict(set)
    for r in jac_db.query("SELECT station_code, point_id FROM " + T_SPEC, limit=None):
        points_by_station[str(r["station_code"])].add(str(r["point_id"]))
    details = [_defect_match(d, nok_by_vin_day, station_proc, points_by_station)
               for d in defects]
    nok = [r for r in params if str(r.get("status_code")) == "NOK"]
    return jac_cli.ok({
        "vin": vin,
        "vehicle": dict(veh),
        "defects": details,
        "n_defects": len(details),
        "param_summary": {
            "n_records": len(params), "n_nok": len(nok),
            "n_points": len({r["point_id"] for r in params}),
        },
        "nok_records": [{"point_id": r["point_id"], "param_name": r.get("param_name"),
                         "error_code": r.get("error_code"),
                         "value": r.get("measure_value"), "unit": r.get("unit"),
                         "ts": str(r.get("ts"))} for r in nok[:20]],
        "caveats": CAVEATS + [
            "judge=no_nok_on_vin 只说明该车当日没有相关参数 NOK，"
            "不等于缺陷没有原因",
        ],
    })


# --------------------------------------------------------------------------- #
# correlate
# --------------------------------------------------------------------------- #
def _correlate(args) -> dict:
    start, end = _resolve_window(args)
    defects = _defects(start, end)
    nok_rows = _nok_rows(start, end)
    station_proc = _station_process()
    points_by_station: dict[str, set[str]] = defaultdict(set)
    for r in jac_db.query("SELECT station_code, point_id FROM " + T_SPEC, limit=None):
        points_by_station[str(r["station_code"])].add(str(r["point_id"]))
    nok_by_vin_day = defaultdict(list)
    for r in nok_rows:
        nok_by_vin_day[(str(r["vin"]), str(r["day"]))].append(r)
    outcomes = Counter()
    matrix: Counter = Counter()
    per_code: dict[str, Counter] = defaultdict(Counter)
    for d in defects:
        m = _defect_match(d, nok_by_vin_day, station_proc, points_by_station)
        outcomes[m["judge"]] += 1
        per_code[m["defect_code"]][m["judge"]] += 1
        for r in m["nok_records"][:10]:
            matrix[(m["defect_code"], str(r.get("error_code") or "—"))] += 1
    n_linkable = len(defects) - outcomes.get("unlinkable", 0)
    explainable = outcomes.get("code_matched", 0)
    return jac_cli.ok({
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "n_events": len(defects),
        "n_linkable": n_linkable,
        "n_unlinkable": outcomes.get("unlinkable", 0),
        "explainable_rate": _pct(explainable, n_linkable),
        "outcomes": dict(outcomes),
        "per_code": {k: dict(v) for k, v in sorted(per_code.items())},
        "matrix": [{"defect_code": k[0], "error_code": k[1], "n": v}
                   for k, v in sorted(matrix.items(), key=lambda kv: -kv[1])],
        "rule": "explainable_rate = code_matched / n_linkable；"
                "station_matched_only 不算已解释",
        "caveats": CAVEATS,
    })


# --------------------------------------------------------------------------- #
# check
# --------------------------------------------------------------------------- #
def _check(args) -> dict:
    problems = []
    n_veh = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_VEH}") or 0)
    n_days = int(jac_db.scalar(
        f"SELECT COUNT(DISTINCT produce_date) FROM {T_VEH}") or 0)
    n_param = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_PARAM}") or 0)
    n_points = int(jac_db.scalar(
        f"SELECT COUNT(DISTINCT point_id) FROM {T_PARAM}") or 0)
    n_def = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_DEFECT}") or 0)
    codes = {str(r["defect_code"]) for r in jac_db.query(
        f"SELECT DISTINCT defect_code FROM {T_DEFECT}", limit=None)}
    status = {str(r["s"]) for r in jac_db.query(
        f"SELECT DISTINCT status_code AS s FROM {T_PARAM}", limit=None)}
    slot = jac_db.query_one(
        "SELECT COUNT(*) AS groups_, SUM(n) AS total, MIN(n) AS mn, MAX(n) AS mx FROM ("
        "SELECT produce_date, shift, COUNT(*) AS n FROM " + T_VEH +
        " GROUP BY produce_date, shift) t") or {}
    facts = {
        "vehicles": n_veh, "production_days": n_days,
        "param_rows": n_param, "points": n_points,
        "defect_events": n_def, "defect_codes": sorted(codes),
        "status_codes": sorted(status),
        "production_slots": {"groups": int(slot.get("groups_") or 0),
                             "total": int(slot.get("total") or 0),
                             "min": int(slot.get("mn") or 0),
                             "max": int(slot.get("mx") or 0)},
    }
    if n_veh != 4108:
        problems.append(f"整车数 {n_veh} ≠ 4108")
    if n_days != 79:
        problems.append(f"生产日 {n_days} ≠ 79")
    if n_param != 230048:
        problems.append(f"参数记录 {n_param} ≠ 230048")
    if n_points != 56:
        problems.append(f"参数点 {n_points} ≠ 56")
    if n_def != 190:
        problems.append(f"缺陷事件 {n_def} ≠ 190")
    if codes - ALLOWED_CODES:
        problems.append(f"未知缺陷码 {sorted(codes - ALLOWED_CODES)}")
    if status - {"OK", "NOK"}:
        problems.append(f"状态码越界 {sorted(status - {'OK', 'NOK'})}")
    if int(slot.get("groups_") or 0) != 158 or int(slot.get("total") or 0) != 4108:
        problems.append(f"生产班次分组 {slot} ≠ 158 组 / 4108 台")
    if int(slot.get("mn") or 0) != 26 or int(slot.get("mx") or 0) != 26:
        problems.append(f"每班台数 {slot.get('mn')}~{slot.get('mx')} ≠ 26")

    # 全窗口 KPI 复算
    n_bad = int(jac_db.scalar(
        f"SELECT COUNT(DISTINCT vin) FROM {T_DEFECT}") or 0)
    n_nok_rec = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_PARAM} WHERE status_code = 'NOK'") or 0)
    facts["kpi"] = {
        "first_time_through": _pct(4108 - n_bad, 4108),
        "dphu": round(n_def / 4108 * DPHU_UNIT, 2),
        "point_pass_rate": _pct(230048 - n_nok_rec, 230048),
        "n_nok_records": n_nok_rec,
    }
    return jac_cli.ok({
        "status": "ok" if not problems else "drift",
        "problems": problems,
        "facts": facts,
        "n_problems": len(problems),
    })


_HANDLERS = {"summary": _summary, "pareto": _pareto, "trend": _trend,
             "trace": _trace, "correlate": _correlate, "check": _check}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser("江淮涂装车间产出率与缺陷分析", with_common=False)

    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    def window(p) -> None:
        p.add_argument("--start", help="YYYY-MM-DD")
        p.add_argument("--end", help="YYYY-MM-DD")

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("summary", parents=[common()], help="FTT / DPHU / 点级合格率")
    p.set_defaults(days=0)
    window(p)

    p = sub.add_parser("pareto", parents=[common()], help="缺陷帕累托")
    p.set_defaults(days=0)
    p.add_argument("--by", default="code",
                   choices=["code", "station", "part", "severity", "method", "week"])
    p.add_argument("--top", type=int, default=10)
    window(p)

    p = sub.add_parser("trend", parents=[common()], help="缺陷率与 NOK 率分桶趋势")
    p.set_defaults(days=0)
    p.add_argument("--bucket", default="week", choices=["week", "day"])
    window(p)

    p = sub.add_parser("trace", parents=[common()], help="单车缺陷→工位→参数点")
    p.add_argument("--vin", required=True)

    p = sub.add_parser("correlate", parents=[common()], help="缺陷码 × 参数异常码矩阵")
    p.set_defaults(days=0)
    window(p)

    sub.add_parser("check", parents=[common()], help="口径自检")
    return ap


def run(args) -> dict:
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input", hint=f"可选：{sorted(_HANDLERS)}")
    return handler(args)


def _main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] in ("-h", "--help"):
        build_parser().print_help()
        return 0
    return jac_cli.main(run, parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(_main())
