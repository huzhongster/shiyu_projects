# -*- coding: utf-8 -*-
"""jac-yield-defect :: scripts/main.py —— 产出率与缺陷分析。

真源
----
* MySQL ``jac_poc_mes.mes_defect_event``（190 条 / 179 台车）
* MySQL ``jac_poc_mes.mes_vehicle``（4,108 台 = 79 生产日 × 52 台）
* MySQL ``jac_poc_mes.mes_tightening_result``（230,048 = 56 点 × 4,108 台）
* MySQL ``jac_poc_mes.mes_process_route``（56 点 / 8 个有拧紧点的工位）

设计要点
--------
* **产出率的分母永远是"台车"或"生产日"，不是记录数**。4,108 台车
  × 56 点 = 230,048 条拧紧记录；拿记录当分母会把 56 倍的分母讲错。
* 生产日 = 剔除周日的天数（``jac_prep.rate_over_production_days``），
  不许除以日历天，否则周末会把日率稀释掉。
* ``mes_curve_feature`` 只留了 20% 的 OK 曲线、100% 的异常曲线，
  **只能用来讲形态构成，不能用来算产出率**。
* ``judge_result`` 与 ``error_code`` 不是一一对应（298 条曲线判"扭矩偏高"
  但拧紧记录归到 ``E-ANGLE``），两者互相替代就是错。
* ``severity`` 完全由 ``defect_code`` 决定，按严重度聚合 ≡ 按代码聚合。
* 缺陷事件 join ``mes_process_route`` 会按点数放大行数，必须
  ``COUNT(DISTINCT event_id)``。

子命令
------
    summary  [--days] [--start] [--end]
    pareto   [--by code|station|part|severity|method|week] [--days] [--top]
    trend    [--bucket week|day] [--days]
    trace    --vin
    correlate [--days]
    check
"""
from __future__ import annotations

import sys
import math
import pathlib

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402
from datetime import date, datetime, timedelta  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402
import jac_dict  # noqa: E402
import jac_prep  # noqa: E402

T_DEFECT = "mes_defect_event"
T_TIGHT = "mes_tightening_result"
T_VEHICLE = "mes_vehicle"
T_CURVE = "mes_curve_feature"
T_ROUTE = "mes_process_route"
T_WO = "mes_work_order"

# 缺陷码 → 拧紧错误码（用于"拧紧异常能不能解释这条缺陷"）
DEFECT_CODE_MAP = {"D-HIGH": "E-HIGH", "D-LOW": "E-LOW", "D-ANG": "E-ANGLE"}
DEFECT_CODE_TEXT = {
    "D-HIGH": "扭矩偏高", "D-LOW": "扭矩偏低", "D-ANG": "角度超差",
    "D-PT": "漆膜缺陷", "D-SEAL": "密封条不良", "D-WD": "焊点不良",
}
# 这三个工位在 mes_process_route 里没有任何拧紧点（面漆 / 主焊）
NON_TIGHTEN_STATIONS = ("P-PAIN-01", "W-BODY-01", "W-BODY-02")

CURVE_OK_RATIO = jac_prep.CURVE_FEATURE_OK_RATIO   # 0.20：OK 曲线只留两成
DPHU_UNIT = 1000                                   # 每千台缺陷数

CAVEATS_BASE = [
    "分母口径：车级指标用台车数（4,108），日率用生产日数（剔除周日），"
    "绝不用拧紧记录数当分母。",
    "mes_curve_feature 只留 20% 的 OK 曲线、100% 的异常曲线，"
    "曲线条数不能反推产出率。",
    "judge_result（曲线判定）与 error_code（拧紧判定）不是一一对应，"
    "互相替代会算错可解释率。",
    "severity 与 defect_code 一一对应，按严重度聚合等于按代码聚合。",
]


# ── 基础工具 ────────────────────────────────────────────────────────────
def _d(value):
    """→ date。接受 date/datetime/'YYYY-MM-DD[ HH:MM:SS]'。"""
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


def _bounds():
    """数据真实边界 (首个生产日, 最后生产日)。窗口锚点必须是它，不是 now()。"""
    row = jac_db.query_one(
        f"SELECT MIN(produce_date) AS a, MAX(produce_date) AS b FROM {T_VEHICLE}")
    first, last = _d(row["a"]), _d(row["b"])
    return (first or date(2026, 8, 13)), (last or date(2026, 11, 12))


def _anchor():
    return _bounds()[1]


def _resolve_window(args):
    """→ (start_date, end_date, label)。默认窗口 = 数据真实边界。"""
    first, last = _bounds()
    start = _d(getattr(args, "start", None))
    end = _d(getattr(args, "end", None))
    days = int(getattr(args, "days", 0) or 0)
    if end is None:
        end = last
    if start is None:
        # 不能退回 "今年 1 月 1 日" 这种日历起点：数据之前的天数会被算进
        # 生产日分母，日率立刻被稀释。
        start = end - timedelta(days=days) if days > 0 else first
    if end < start:
        raise ValueError(f"窗口终点早于起点：{start} > {end}")
    label = start.isoformat() if start == end else f"{start} ~ {end}"
    return start, end, label


def _pct(num, den, nd=4):
    if not den:
        return None
    return round(num / den, nd)


def _r(value, nd=4):
    if value is None:
        return None
    try:
        return round(float(value), nd)
    except (TypeError, ValueError):
        return value


def _week_start(d):
    """ISO 周一。缺陷与车辆必须用同一个分桶函数，否则周率对不上。"""
    return d - timedelta(days=d.weekday())


def _production_days(vehicles):
    """生产日 = 窗口内真正排过产的日期（而不是历法上非周日的天数）。

    排产日天然不含周日；再拿"日历减去周日"当分母，会把停产日也数进去。
    """
    return {_d(r["produce_date"]) for r in vehicles if r.get("produce_date")}


# ── 取数 ────────────────────────────────────────────────────────────────
def _defects(start, end):
    return jac_db.query(
        f"SELECT event_id, vin, station_code, defect_part, defect_particle, "
        f"defect_code, defect_desc, detect_method, severity, detect_time, "
        f"disposition, status FROM {T_DEFECT} "
        "WHERE detect_time BETWEEN %s AND %s ORDER BY detect_time",
        [f"{start} 00:00:00", f"{end} 23:59:59"], limit=None)


def _vehicles(start, end):
    return jac_db.query(
        f"SELECT vin, order_no, config_name, color, produce_date, shift, "
        f"lf_pass_time FROM {T_VEHICLE} "
        "WHERE produce_date BETWEEN %s AND %s",
        [start.isoformat(), end.isoformat()], limit=None)


def _tight_counts(start, end):
    """窗口内拧紧记录的 OK/NOK 分布。"""
    rows = jac_db.query(
        f"SELECT status_code, COUNT(*) AS c FROM {T_TIGHT} "
        "WHERE ts BETWEEN %s AND %s GROUP BY status_code",
        [f"{start} 00:00:00", f"{end} 23:59:59"], limit=None)
    total = sum(int(r["c"]) for r in rows)
    nok = sum(int(r["c"]) for r in rows if r["status_code"] == "NOK")
    return {"n_records": total, "n_ok": total - nok, "n_nok": nok}


def _station_points():
    """station_code → [point_id]。缺陷必须靠它落到拧紧点上。"""
    out = defaultdict(list)
    for r in jac_db.query(f"SELECT station_code, point_id FROM {T_ROUTE}", limit=None):
        out[r["station_code"]].append(r["point_id"])
    return dict(out)


def _defect_vin_set(start, end):
    return {r["vin"] for r in _defects(start, end) if r["vin"]}


# ── 核心口径 ────────────────────────────────────────────────────────────
def _kpi(start, end):
    """一套口径算完：车级 FTT / 点级合格率 / DPHU。"""
    defects = _defects(start, end)
    vehicles = _vehicles(start, end)
    tight = _tight_counts(start, end)
    prod_days = _production_days(vehicles)
    n_veh = len(vehicles)
    n_def = len(defects)
    n_bad_vin = len({r["vin"] for r in defects if r["vin"]})
    # 车级一次通过：只要出过一条缺陷事件就不算一次通过
    ftt = _pct(n_veh - n_bad_vin, n_veh)
    return {
        "window": {"start": start.isoformat(), "end": end.isoformat(),
                   "prod_days": len(prod_days),
                   "calendar_days": (end - start).days + 1},
        "denominator": {
            "vehicles": n_veh,
            "tightening_records": tight["n_records"],
            "points": len(jac_dict.points()),
            "note": "车级指标用台车数；点级指标用拧紧记录数；两者相差 56 倍",
        },
        "defect": {
            "n_events": n_def,
            "n_vehicles_with_defect": n_bad_vin,
            "events_per_vehicle": _r(n_def / n_veh if n_veh else 0),
            "severity": dict(Counter(r["severity"] for r in defects)),
            "detect_method": dict(Counter(r["detect_method"] for r in defects)),
        },
        "yield": {
            "first_time_through": ftt,
            "first_time_through_text": f"{ftt:.2%}" if ftt is not None else None,
            "vehicle_defect_rate": _pct(n_bad_vin, n_veh),
            "tightening_pass_rate": _pct(tight["n_ok"], tight["n_records"], 6),
            "n_ok": tight["n_ok"],
            "n_nok": tight["n_nok"],
            # 空窗口一律给 None，别给 0.0 —— 0 会被下游当成"零缺陷"读
            "dphu": _r(n_def * DPHU_UNIT / n_veh, 2) if n_veh else None,
            "dphu_note": f"每 {DPHU_UNIT} 台车的缺陷事件数（缺陷件按事件计，不按台计）",
            "defects_per_prod_day": _r(n_def / len(prod_days), 3) if prod_days else None,
        },
        "empty": n_veh == 0,
        "_defects": defects,
        "_vehicles": vehicles,
    }


# ══════════════════════════════════════════════════════════════════════════
# summary
# ══════════════════════════════════════════════════════════════════════════
def _summary(args):
    start, end, label = _resolve_window(args)
    k = _kpi(start, end)
    defects = k.pop("_defects")
    vehicles = k.pop("_vehicles")

    # 分母交叉校验：工单计划台数 vs 车辆档案台数
    plan = jac_db.query(
        f"SELECT COUNT(*) AS n, COALESCE(SUM(plan_qty), 0) AS qty FROM {T_WO} "
        "WHERE plan_date BETWEEN %s AND %s",
        [start.isoformat(), end.isoformat()], limit=None)
    plan_qty = int(plan[0]["qty"] or 0) if plan else 0

    # 曲线特征留存率（证明它不能当分母）
    curve = jac_db.query(
        f"SELECT judge_result, COUNT(*) AS c FROM {T_CURVE} "
        f"JOIN {T_TIGHT} t ON t.record_id = {T_CURVE}.record_id "
        "WHERE t.ts BETWEEN %s AND %s GROUP BY judge_result",
        [f"{start} 00:00:00", f"{end} 23:59:59"], limit=None)
    n_curve = sum(int(r["c"]) for r in curve)
    n_curve_bad = sum(int(r["c"]) for r in curve if r["judge_result"] != "正常")

    codes = Counter(r["defect_code"] for r in defects)
    top_codes = [{"code": c, "text": DEFECT_CODE_TEXT.get(c, ""), "n": n,
                  "share": _pct(n, len(defects))}
                 for c, n in codes.most_common()]

    return jac_cli.ok({
        "window": k["window"],
        "window_label": label,
        "empty_window": k["empty"],
        "note": ("窗口内没有任何车辆档案，所有车级比率返回 null 而不是 0"
                 if k["empty"] else None),
        **{key: k[key] for key in ("denominator", "defect", "yield")},
        "top_defect_codes": top_codes,
        "cross_check": {
            "work_orders": int(plan[0]["n"] or 0) if plan else 0,
            "plan_qty": plan_qty,
            "vehicles": len(vehicles),
            "plan_equals_vehicles": plan_qty == len(vehicles),
            "curve_rows": n_curve,
            "curve_bad_rows": n_curve_bad,
            "curve_ok_ratio": _pct(n_curve - n_curve_bad, k["yield"]["n_ok"]),
            "curve_expected_ok_ratio": CURVE_OK_RATIO,
            "curve_ratio_ok": abs((_pct(n_curve - n_curve_bad,
                                       k["yield"]["n_ok"]) or 0) - CURVE_OK_RATIO) < 0.02,
        },
        "caveats": CAVEATS_BASE,
    })


# ══════════════════════════════════════════════════════════════════════════
# pareto
# ══════════════════════════════════════════════════════════════════════════
PARETO_BY = {
    "code": ("defect_code", "缺陷代码"),
    "station": ("station_code", "工位"),
    "part": ("defect_part", "缺陷部位"),
    "severity": ("severity", "严重度"),
    "method": ("detect_method", "发现方式"),
}


def _pareto(args):
    start, end, label = _resolve_window(args)
    by = getattr(args, "by", "code")
    top = max(1, int(getattr(args, "top", 15) or 15))
    defects = _defects(start, end)
    n_veh = len(_vehicles(start, end))
    if not defects:
        return jac_cli.ok({"window": label, "by": by, "n_events": 0, "items": [],
                           "note": "窗口内没有缺陷事件"}, )

    if by == "week":
        keyfn = lambda r: _week_start(_d(r["detect_time"])).isoformat()  # noqa: E731
        title = "周"
    else:
        col, title = PARETO_BY[by]
        keyfn = lambda r: r.get(col) or "（空）"  # noqa: E731

    counts = Counter(keyfn(r) for r in defects)
    total = sum(counts.values())
    items = []
    cum = 0
    for key, n in counts.most_common(top):
        cum += n
        item = {"key": key, "n": n, "share": _pct(n, total),
                "cum_share": _pct(cum, total)}
        if by == "code":
            item["text"] = DEFECT_CODE_TEXT.get(key, "")
            item["severity"] = next((r["severity"] for r in defects
                                     if r["defect_code"] == key), None)
        if by == "station":
            item["has_tightening_points"] = key not in NON_TIGHTEN_STATIONS
        items.append(item)

    # 帕累托前置条件：前 3 项占比 ≥ 60% 才算"集中"
    top3 = _pct(sum(i["n"] for i in items[:3]), total)
    return jac_cli.ok({
        "window": label,
        "by": by,
        "title": title,
        "n_events": total,
        "n_vehicles": n_veh,
        "n_keys": len(counts),
        "top3_share": top3,
        "concentrated": bool(top3 is not None and top3 >= 0.60),
        "items": items,
        "note": ("按事件计，不按台计；同一台车可能有多条事件"
                 if by != "week" else "周按 ISO 周一起算"),
    })


# ══════════════════════════════════════════════════════════════════════════
# trend
# ══════════════════════════════════════════════════════════════════════════
def _trend(args):
    start, end, label = _resolve_window(args)
    bucket = getattr(args, "bucket", "week")
    if bucket not in ("week", "day"):
        raise ValueError(f"--bucket 只能是 week 或 day，收到 {bucket!r}")

    defects = _defects(start, end)
    vehicles = _vehicles(start, end)
    tight = jac_db.query(
        f"SELECT DATE(ts) AS d, status_code, COUNT(*) AS c FROM {T_TIGHT} "
        "WHERE ts BETWEEN %s AND %s GROUP BY d, status_code ORDER BY d",
        [f"{start} 00:00:00", f"{end} 23:59:59"], limit=None)

    def bucket_of(d):
        return _week_start(d).isoformat() if bucket == "week" else d.isoformat()

    def slot(key):
        return {"bucket": key, "n_defect": 0, "n_vehicles": 0,
                "n_records": 0, "n_nok": 0}

    slots = {}
    for r in vehicles:
        s = slots.setdefault(bucket_of(_d(r["produce_date"])), slot(bucket_of(_d(r["produce_date"]))))
        s["n_vehicles"] += 1
    for r in defects:
        s = slots.setdefault(bucket_of(_d(r["detect_time"])), slot(bucket_of(_d(r["detect_time"]))))
        s["n_defect"] += 1
    for r in tight:
        s = slots.setdefault(bucket_of(_d(r["d"])), slot(bucket_of(_d(r["d"]))))
        s["n_records"] += int(r["c"])
        if r["status_code"] == "NOK":
            s["n_nok"] += int(r["c"])

    rows = []
    for key in sorted(slots):
        s = slots[key]
        rows.append({
            "bucket": key,
            "n_defect": s["n_defect"],
            "n_vehicles": s["n_vehicles"],
            "defect_rate": _pct(s["n_defect"], s["n_vehicles"]),
            "dphu": _r(s["n_defect"] * DPHU_UNIT / s["n_vehicles"], 2) if s["n_vehicles"] else None,
            "n_records": s["n_records"],
            "n_nok": s["n_nok"],
            "nok_rate": _pct(s["n_nok"], s["n_records"], 6),
        })

    # 首末两段对比：数据里缺陷事件高度集中在投产前四周
    first = next((r for r in rows if r["n_vehicles"]), None)
    last = next((r for r in reversed(rows) if r["n_vehicles"]), None)
    peak = max((r for r in rows if r["n_vehicles"]),
               key=lambda r: r["defect_rate"] or 0, default=None)
    ftt_series = [r["defect_rate"] for r in rows if r["n_vehicles"]]
    head = ftt_series[: max(1, len(ftt_series) // 3)]
    tail = ftt_series[-max(1, len(ftt_series) // 3):]
    head_avg = sum(head) / len(head) if head else None
    tail_avg = sum(tail) / len(tail) if tail else None

    return jac_cli.ok({
        "window": label,
        "bucket": bucket,
        "n_buckets": len(rows),
        "first": first,
        "last": last,
        "peak": peak,
        "head_vs_tail": {
            "head_avg_defect_rate": _r(head_avg),
            "tail_avg_defect_rate": _r(tail_avg),
            "improved": bool(head_avg is not None and tail_avg is not None
                             and tail_avg < head_avg * 0.5),
            "note": "前 1/3 桶均值 vs 后 1/3 桶均值；tail < head/2 视为明显改善",
        },
        "rows": rows,
        "caveats": [
            "缺陷率分母是**当期台车数**，不是全窗口台车数；某周只产 26 台时，"
            "1 条缺陷就是 3.8%，不要当成恶化。",
            "拧紧 NOK 率与缺陷率不同源：NOK 是过程判定，缺陷是质量事件，"
            "两者可以背离。",
        ],
    })


# ══════════════════════════════════════════════════════════════════════════
# trace
# ══════════════════════════════════════════════════════════════════════════
def _trace(args):
    vin = (getattr(args, "vin", None) or "").strip().upper()
    if not vin:
        return jac_cli.fail("缺少 --vin", kind="bad_input",
                            hint="例如 --vin LSH…（mes_vehicle.vin）")
    veh = jac_db.query_one(
        f"SELECT vin, order_no, config_name, color, produce_date, shift, "
        f"lf_pass_time FROM {T_VEHICLE} WHERE vin = %s", [vin])
    if not veh:
        sample = jac_db.query(f"SELECT vin FROM {T_VEHICLE} ORDER BY id DESC",
                              limit=3)
        return jac_cli.fail(f"车辆 {vin} 不在 mes_vehicle", kind="bad_input",
                            hint=f"可选（最近 3 台）{[r['vin'] for r in sample]}")

    defects = jac_db.query(
        f"SELECT event_id, station_code, defect_part, defect_particle, defect_code, "
        f"defect_desc, detect_method, severity, detect_time, disposition, status "
        f"FROM {T_DEFECT} WHERE vin = %s ORDER BY detect_time", [vin], limit=None)
    nok = jac_db.query(
        f"SELECT record_id, ts, point_id, tool_id, operator_id, bolt_lot, shift, "
        f"error_code, final_torque, peak_torque, final_angle "
        f"FROM {T_TIGHT} WHERE vin = %s AND status_code = 'NOK' ORDER BY ts",
        [vin], limit=None)
    n_all = jac_db.query(
        f"SELECT status_code, COUNT(*) AS c FROM {T_TIGHT} WHERE vin = %s "
        "GROUP BY status_code", [vin], limit=None)
    total = sum(int(r["c"]) for r in n_all)
    ok = sum(int(r["c"]) for r in n_all if r["status_code"] == "OK")

    # 曲线特征（只对留下曲线的记录有值）
    curves = {}
    if nok:
        ids = [r["record_id"] for r in nok]
        ph = ",".join(["%s"] * len(ids))
        for r in jac_db.query(
                f"SELECT record_id, snug_torque, peak_angle, duration_ms, "
                f"scatter_6sigma, judge_result FROM {T_CURVE} "
                f"WHERE record_id IN ({ph})", ids, limit=None):
            curves[r["record_id"]] = r

    st_points = _station_points()
    trace = []
    for d in defects:
        pts = st_points.get(d["station_code"], [])
        want = DEFECT_CODE_MAP.get(d["defect_code"])
        same_pt = [r for r in nok if r["point_id"] in pts] if pts else []
        same_code = [r for r in same_pt if want and r["error_code"] == want]
        if not pts:
            judge = "unlinkable"
            why = f"{d['station_code']} 在 mes_process_route 里没有拧紧点（面漆/焊装）"
        elif same_code:
            judge = "code_matched"
            why = f"同工位点上有 {len(same_code)} 条 {want}，与本缺陷码一致"
        elif same_pt:
            judge = "station_matched_only"
            why = (f"同工位点上有 {len(same_pt)} 条 NOK（"
                   + "/".join(sorted({r['error_code'] for r in same_pt}))
                   + f"），但不是 {want}")
        else:
            judge = "no_nok_on_station"
            why = "该车在本工位点上没有 NOK 记录（可能是下线评审发现的）"
        trace.append({
            "event_id": d["event_id"],
            "defect_code": d["defect_code"],
            "defect_text": DEFECT_CODE_TEXT.get(d["defect_code"], ""),
            "defect_part": d["defect_part"],
            "station_code": d["station_code"],
            "severity": d["severity"],
            "detect_method": d["detect_method"],
            "detect_time": str(d["detect_time"]),
            "route_points": pts,
            "judge": judge,
            "why": why,
            "n_nok_on_station": len(same_pt),
            "n_code_matched": len(same_code),
        })

    return jac_cli.ok({
        "vin": vin,
        "vehicle": {k: jac_cli.to_jsonable(v) for k, v in veh.items()},
        "tightening": {"n_records": total, "n_ok": ok, "n_nok": total - ok,
                       "pass_rate": _pct(ok, total, 6)},
        "defects": trace,
        "n_defects": len(trace),
        "nok_records": [{**{k: jac_cli.to_jsonable(v) for k, v in r.items()},
                         "curve": jac_cli.to_jsonable(curves.get(r["record_id"]))}
                        for r in nok],
        "verdict": ("first_time_through" if not trace
                    else "defect_detected"),
        "caveats": [
            "单台车结论只描述这台车；不要把单车的批次/人员标签推广到整批。",
            "curve 字段为空说明该记录没留下曲线特征，不是判定为正常。",
        ],
    })


# ══════════════════════════════════════════════════════════════════════════
# correlate
# ══════════════════════════════════════════════════════════════════════════
def _correlate(args):
    start, end, label = _resolve_window(args)
    defects = _defects(start, end)
    if not defects:
        return jac_cli.ok({"window": label, "n_events": 0}, )

    st_points = _station_points()
    # 一次性取窗口内全部 NOK（1,181 条上限），按 vin 建索引
    nok_by_vin = defaultdict(list)
    for r in jac_db.query(
            f"SELECT vin, point_id, error_code, tool_id, bolt_lot, operator_id "
            f"FROM {T_TIGHT} WHERE status_code = 'NOK' "
            "AND ts BETWEEN %s AND %s",
            [f"{start} 00:00:00", f"{end} 23:59:59"], limit=None):
        nok_by_vin[r["vin"]].append(r)

    matrix = defaultdict(Counter)          # defect_code → error_code → n
    outcomes = Counter()
    per_code = defaultdict(lambda: Counter())
    unlinkable = Counter()
    for d in defects:
        code = d["defect_code"]
        pts = st_points.get(d["station_code"], [])
        recs = nok_by_vin.get(d["vin"], [])
        if not pts:
            outcomes["unlinkable"] += 1
            unlinkable[d["station_code"]] += 1
            per_code[code]["unlinkable"] += 1
            continue
        same_pt = [r for r in recs if r["point_id"] in pts]
        if any(r["error_code"] for r in same_pt):
            for r in same_pt:
                if r["error_code"]:
                    matrix[code][r["error_code"]] += 1
        want = DEFECT_CODE_MAP.get(code)
        if want and any(r["error_code"] == want for r in same_pt):
            outcomes["code_matched"] += 1
            per_code[code]["code_matched"] += 1
        elif same_pt:
            outcomes["station_matched_only"] += 1
            per_code[code]["station_matched_only"] += 1
        elif recs:
            outcomes["vin_nok_elsewhere"] += 1
            per_code[code]["vin_nok_elsewhere"] += 1
        else:
            outcomes["no_nok_at_all"] += 1
            per_code[code]["no_nok_at_all"] += 1

    total = len(defects)
    linkable = total - outcomes["unlinkable"]
    by_code = []
    for code in sorted(per_code, key=lambda c: -sum(per_code[c].values())):
        bucket = per_code[code]
        n = sum(bucket.values())
        n_link = n - bucket["unlinkable"]
        by_code.append({
            "defect_code": code,
            "defect_text": DEFECT_CODE_TEXT.get(code, ""),
            "n": n,
            "n_linkable": n_link,
            "n_code_matched": bucket["code_matched"],
            "match_rate": _pct(bucket["code_matched"], n_link),
            "outcomes": dict(bucket),
        })

    return jac_cli.ok({
        "window": label,
        "n_events": total,
        "n_linkable": linkable,
        "n_unlinkable": outcomes["unlinkable"],
        "explainable_rate": _pct(outcomes["code_matched"], linkable),
        "outcomes": dict(outcomes),
        "by_code": by_code,
        "matrix": [{"defect_code": c, "error_codes": dict(cnt),
                    "n": sum(cnt.values())}
                   for c, cnt in sorted(matrix.items(), key=lambda kv: -sum(kv[1].values()))],
        "unlinkable_stations": dict(unlinkable),
        "note": (
            "explainable_rate = 同工位点上出现**对应错误码**的缺陷占比（分母只算"
            "能落到拧紧点的缺陷）。station_matched_only 表示同工位有异常但错误码"
            "不一致——这既可能是判定口径差异，也可能是缺陷另有原因，不能当成已解释。"),
        "caveats": [
            "correlate 只做共现统计，不做因果推断；能解释不等于就是那个原因。",
            "面漆（P-PAIN-01）与主焊（W-BODY-01/02）在工艺路线里没有拧紧点，"
            "永久 unlinkable，不要把它们算进'无法解释'的分子里。",
            "同一缺陷可能对应多条 NOK 记录，matrix 计数按记录数放大，"
            "outcomes 计数按事件数——两者分母不同。",
        ],
    })


# ══════════════════════════════════════════════════════════════════════════
# check
# ══════════════════════════════════════════════════════════════════════════
def _check(args):
    problems, facts = [], {}

    n_veh = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_VEHICLE}") or 0)
    n_wo = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_WO}") or 0)
    plan_qty = int(jac_db.scalar(f"SELECT COALESCE(SUM(plan_qty),0) FROM {T_WO}") or 0)
    n_def = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_DEFECT}") or 0)
    n_nok = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_TIGHT} WHERE status_code='NOK'") or 0)
    n_rec = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_TIGHT}") or 0)
    n_curve = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_CURVE}") or 0)
    n_curve_bad = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_CURVE} WHERE judge_result <> '正常'") or 0)
    n_ok_curve = n_curve - n_curve_bad

    facts["vehicles"] = n_veh
    facts["work_orders"] = n_wo
    facts["plan_qty"] = plan_qty
    facts["defect_events"] = n_def
    facts["tightening_records"] = n_rec
    facts["tightening_nok"] = n_nok
    facts["curve_rows"] = n_curve

    # 1. 工单计划台数必须等于车辆档案台数（分母自证）
    if plan_qty != n_veh:
        problems.append(f"工单计划台数 {plan_qty} ≠ 车辆档案 {n_veh}，分母不自洽")

    # 2. 生产日：拧紧表与车辆表必须一致
    d_tight = int(jac_db.scalar(
        f"SELECT COUNT(DISTINCT DATE(ts)) FROM {T_TIGHT}") or 0)
    d_veh = int(jac_db.scalar(
        f"SELECT COUNT(DISTINCT produce_date) FROM {T_VEHICLE}") or 0)
    facts["prod_days_tightening"] = d_tight
    facts["prod_days_vehicle"] = d_veh
    if d_tight != d_veh:
        problems.append(f"生产日不一致：拧紧 {d_tight} vs 车辆 {d_veh}")
    sunday = int(jac_db.scalar(
        f"SELECT COUNT(DISTINCT DATE(ts)) FROM {T_TIGHT} WHERE DAYOFWEEK(ts)=1") or 0)
    facts["prod_days_on_sunday"] = sunday
    if sunday:
        problems.append(f"拧紧表里出现 {sunday} 个周日生产日，生产日口径失效")

    # 3. 曲线留存率：OK 只留两成，异常全留
    ratio = _pct(n_ok_curve, n_rec - n_nok)
    facts["curve_ok_ratio"] = ratio
    if ratio is None or abs(ratio - CURVE_OK_RATIO) > 0.02:
        problems.append(f"曲线 OK 留存率 {ratio} 偏离 {CURVE_OK_RATIO}，"
                        "不能用它算产出率")
    if n_curve_bad != n_nok:
        problems.append(f"曲线的异常条数 {n_curve_bad} ≠ 拧紧 NOK {n_nok}，"
                        "异常曲线不是全留")

    # 4. severity 必须由 defect_code 唯一决定
    pairs = jac_db.query(
        f"SELECT defect_code, COUNT(DISTINCT severity) AS n FROM {T_DEFECT} "
        "GROUP BY defect_code", limit=None)
    multi = [r["defect_code"] for r in pairs if int(r["n"]) > 1]
    facts["severity_per_code"] = {r["defect_code"]: int(r["n"]) for r in pairs}
    if multi:
        problems.append(f"这些缺陷码有多个严重度（按严重度聚合≠按代码聚合）：{multi}")

    # 5. 缺陷码数量与是否有 D-SLIP
    codes = [r["defect_code"] for r in jac_db.query(
        f"SELECT DISTINCT defect_code FROM {T_DEFECT}", limit=None)]
    facts["defect_codes"] = sorted(codes)
    if "D-SLIP" in codes:
        problems.append("缺陷码里出现了 D-SLIP，与已知 6 个码不符")

    # 6. 工位→点映射：面漆/焊装无拧紧点
    st_pts = _station_points()
    st_used = [r["station_code"] for r in jac_db.query(
        f"SELECT DISTINCT station_code FROM {T_DEFECT}", limit=None)]
    orphan = sorted(s for s in st_used if s not in st_pts)
    facts["stations_in_defect"] = len(st_used)
    facts["stations_with_points"] = len([s for s in st_used if s in st_pts])
    facts["stations_without_points"] = orphan
    if set(orphan) != set(NON_TIGHTEN_STATIONS):
        problems.append(f"无拧紧点的工位与预期不符：{orphan} vs "
                        f"{list(NON_TIGHTEN_STATIONS)}")

    # 7. 缺陷 vin 必须都在车辆档案里
    orphan_vin = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_DEFECT} d LEFT JOIN {T_VEHICLE} v "
        "ON v.vin = d.vin WHERE v.vin IS NULL") or 0)
    facts["defect_vin_orphans"] = orphan_vin
    if orphan_vin:
        problems.append(f"{orphan_vin} 条缺陷事件的 vin 不在车辆档案里")

    # 8. 帕累托守恒
    for by in ("code", "station", "part", "severity", "method"):
        ns = argparse.Namespace(by=by, top=100, days=0, start=None, end=None,
                                limit=0)
        got = _pareto(ns)["data"]["n_events"]
        if got != n_def:
            problems.append(f"pareto --by {by} 合计 {got} ≠ 事件总数 {n_def}")

    # 9. 日期边界
    facts["defect_date_range"] = jac_cli.to_jsonable(jac_db.query_one(
        f"SELECT MIN(detect_time) AS a, MAX(detect_time) AS b FROM {T_DEFECT}"))
    facts["vehicle_date_range"] = jac_cli.to_jsonable(jac_db.query_one(
        f"SELECT MIN(produce_date) AS a, MAX(produce_date) AS b FROM {T_VEHICLE}"))

    # 10. 分母参考值
    start = _d(facts["vehicle_date_range"]["a"])
    end = _d(facts["vehicle_date_range"]["b"])
    rate = jac_prep.rate_over_production_days(n_def, start, end)
    facts["defect_per_production_day"] = rate
    bad_vin = int(jac_db.scalar(
        f"SELECT COUNT(DISTINCT vin) FROM {T_DEFECT}") or 0)
    facts["ftt_all"] = _pct(n_veh - bad_vin, n_veh)
    facts["dphu_all"] = _r(n_def * DPHU_UNIT / n_veh, 2)

    return jac_cli.ok({
        "status": "ok" if not problems else "drift",
        "problems": problems,
        "facts": facts,
        "denominators": {
            "vehicle_level": "台车数（mes_vehicle）",
            "day_level": "生产日数（剔除周日）",
            "record_level": "拧紧记录数（仅用于过程合格率）",
            "never": "曲线条数（只有 20% 的 OK 留存）",
        },
    })


# ══════════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════════
def build_parser():
    parser = jac_cli.build_parser(
        "产出率与缺陷分析（FTT / DPHU / 帕累托 / 趋势 / 追溯 / 可解释率）",
        with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    def window(p):
        # --days 由 jac_cli.common_parent() 提供（默认 0 = 全窗口）
        p.add_argument("--start", help="窗口起点 YYYY-MM-DD")
        p.add_argument("--end", help="窗口终点 YYYY-MM-DD")
        return p

    p = sub.add_parser("summary", parents=[jac_cli.common_parent()],
                       help="口径总览：FTT / 点级合格率 / DPHU / 分母交叉校验")
    window(p)
    p.set_defaults(func=_summary)

    p = sub.add_parser("pareto", parents=[jac_cli.common_parent()],
                       help="缺陷帕累托（代码/工位/部位/严重度/发现方式/周）")
    p.add_argument("--by", default="code",
                   choices=["code", "station", "part", "severity", "method", "week"],
                   help="聚合维度（默认 code）")
    p.add_argument("--top", type=int, default=15, help="返回前几项（默认 15）")
    window(p)
    p.set_defaults(func=_pareto)

    p = sub.add_parser("trend", parents=[jac_cli.common_parent()],
                       help="缺陷率与 NOK 率的分桶趋势")
    p.add_argument("--bucket", default="week", choices=["week", "day"],
                   help="分桶粒度（默认 week，ISO 周一）")
    window(p)
    p.set_defaults(func=_trend)

    p = sub.add_parser("trace", parents=[jac_cli.common_parent()],
                       help="单台车追溯：缺陷 → 工位 → 拧紧点 → 曲线")
    p.add_argument("--vin", required=True, help="车辆 VIN")
    p.set_defaults(func=_trace)

    p = sub.add_parser("correlate", parents=[jac_cli.common_parent()],
                       help="缺陷码 × 拧紧错误码：可解释率与不可追溯项")
    window(p)
    p.set_defaults(func=_correlate)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="口径自检（10 项断言）")
    p.set_defaults(func=_check)

    return parser


def run(args):
    handler = getattr(args, "func", None)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可选：summary/pareto/trend/trace/correlate/check")
    return handler(args)


def main(argv=None):
    return jac_cli.main(run, description=__doc__, argv=argv,
                        parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(main())
