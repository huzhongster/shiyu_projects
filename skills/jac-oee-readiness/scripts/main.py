# -*- coding: utf-8 -*-
"""jac-oee-readiness :: scripts/main.py —— OEE 可算性体检：哪些能算、哪些只能代理、哪些数据根本不存在。

设计要点
--------
1. **本技能永不出 OEE 整值。** 三项要素里性能（Performance）没有任何数据支撑，
   硬算出来的 OEE 是编的。输出的是 readiness 分级：`full` / `proxy` / `none`。
2. 良品率有两套口径，必须分开说：
   - 车级「零 NOK 车占比」= 76.12%（拧紧口径，严）
   - 车级 FTT（缺陷事件口径）= 95.64%（`jac-yield-defect` 的口径，宽）
3. 可用性只能做代理：`mes_equipment_health.failure_window` 只覆盖 16 台拧紧工具，
   **不覆盖产线**，而 OEE 的可用性是产线级的。
4. `mes_work_order` 158 行 = 79 天 × 2 班，`plan_qty` 每班 26 台，`SUM(plan_qty)`
   恰好等于 `mes_vehicle` 行数 —— **没有 `actual_qty` 列，计划就是实际**，
   是造数产物，不能算达成率。

子命令
------
readiness          三要素可算性分级（绝不输出 oee_value）
plan_vs_actual     工单计划量与整车产出的对账（附造数告警）
availability_proxy 用设备健康快照折算可用性代理
quality_proxy      车级/点级良品率代理（两套口径并列）
gaps               缺失的数据元素清单
check              6 条口径断言（OEE-01 ~ OEE-06）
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

T_WO = "mes_work_order"
T_VEH = "mes_vehicle"
T_TIGHT = "mes_tightening_result"
T_DEFECT = "mes_defect_event"
T_HEALTH = "mes_equipment_health"

EXPECT_WO_ROWS = 158
EXPECT_PLAN_QTY = 4108
EXPECT_VEHICLES = 4108
EXPECT_PROD_DAYS = 79
EXPECT_TQ_TOOLS = 16
EXPECT_HEALTH_ROWS = 1264
EXPECT_TIGHTENING = 230048
EXPECT_TIGHTENING_NOK = 1181
EXPECT_CLEAN_VIN = 3127
EXPECT_ALERT_ROWS = 90
EXPECT_ALERT_TOOLS = 2
EXPECT_DEFECT_ROWS = 190
PLAN_QTY_PER_SHIFT = 26
LINE_NAME = "总装-车门线"
NO_PLAN = "暂不预警"
RESOLVED_PREFIX = "已处置"
NOK = "status_code <> 'OK'"

OEE_FORBIDDEN = ("oee", "oee_value", "oee_pct", "oee_percent", "oee_total")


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


def _pct(a, b, n=4):
    if not b:
        return None
    return round(float(a) / float(b), n)


# --------------------------------------------------------------------------
# readiness
# --------------------------------------------------------------------------
def _readiness_data(args):
    avail = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT equipment_id) AS n_eq,"
        " COUNT(DISTINCT snapshot_date) AS n_days FROM " + T_HEALTH)
    alert = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT equipment_id) AS n_eq FROM " + T_HEALTH +
        " WHERE failure_window <> %s AND failure_window NOT LIKE %s",
        [NO_PLAN, RESOLVED_PREFIX + "%"])
    tight = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(" + NOK + ") AS nok FROM " + T_TIGHT)
    clean = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(nok = 0) AS clean FROM ("
        "SELECT vin, SUM(" + NOK + ") AS nok FROM " + T_TIGHT + " GROUP BY vin) t")
    wo = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(plan_qty) AS pq, COUNT(DISTINCT DATE(plan_date)) AS nd"
        " FROM " + T_WO)
    n_veh = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_VEH) or 0)
    n_def_vin = int(jac_db.scalar(
        "SELECT COUNT(DISTINCT vin) FROM " + T_DEFECT) or 0)

    eq_days = int(avail["n"])
    alert_days = int(alert["n"] or 0)
    avail_proxy = _pct(eq_days - alert_days, eq_days)
    q_clean = _pct(int(clean["clean"] or 0), int(clean["n"] or 0))
    q_ftt = _pct(n_veh - n_def_vin, n_veh)

    elements = [
        {
            "element": "availability",
            "name_cn": "可用性",
            "status": "proxy",
            "formula": "运行时间 / 计划时间",
            "computable": "只能代理",
            "basis": ("mes_equipment_health.failure_window 给出 16 台拧紧工具的"
                      "预警窗口，可折算「设备日可用率」"),
            "proxy_value": avail_proxy,
            "proxy_text": f"{avail_proxy:.2%}" if avail_proxy is not None else None,
            "denominator": f"{eq_days} 设备日 = {int(avail['n_eq'])} 台 × {int(avail['n_days'])} 生产日",
            "why_not_full": [
                "OEE 的可用性是**产线级**（计划时间 vs 运行时间），不是单台设备级",
                "没有停机事件表（stop/downtime），只有自由文本 failure_window",
                "只有 16 台拧紧工具，不覆盖焊装/涂装/总装整线",
                "换型、待料、缺人这些真实停机原因在数据里完全不存在",
            ],
        },
        {
            "element": "performance",
            "name_cn": "性能",
            "status": "none",
            "formula": "理论节拍 × 实际产出 / 运行时间",
            "computable": "不可算",
            "basis": None,
            "proxy_value": None,
            "proxy_text": None,
            "denominator": None,
            "why_not_full": [
                "没有任何理论节拍 / 标准工时 / 设计产能字段",
                "mes_process_route 只有扭矩与角度目标，没有 cycle_time",
                "mes_tightening_result 只有时间戳，能算出实际节拍但没有理论基线",
                "产线速度、设备额定 UPH 全表皆无",
            ],
        },
        {
            "element": "quality",
            "name_cn": "良品率",
            "status": "full",
            "formula": "合格产出 / 总产出",
            "computable": "可算（但有两套口径）",
            "basis": ("mes_tightening_result.status_code 可判「零 NOK 车」；"
                      "mes_defect_event 可判「有缺陷事件的车」"),
            "proxy_value": q_clean,
            "proxy_text": f"{q_clean:.2%}" if q_clean is not None else None,
            "denominator": f"{int(clean['n'])} 台整车",
            "why_not_full": [
                "「零 NOK 车占比」= %s，口径严（任一拧紧点 NOK 即算不良）"
                % (f"{q_clean:.2%}" if q_clean is not None else "n/a"),
                "「缺陷事件 FTT」= %s，口径宽（只有登记了缺陷事件才算不良）"
                % (f"{q_ftt:.2%}" if q_ftt is not None else "n/a"),
                "两个数差 19.5 个百分点，报数时必须说清用的是哪一个",
            ],
        },
    ]

    return jac_cli.ok({
        "oee_computable": False,
        "oee_value": None,
        "oee_refused_reason": (
            "三要素里性能（Performance）没有任何数据支撑，"
            "任何 OEE 整值都是编造的，本技能拒绝输出"),
        "elements": elements,
        "n_full": sum(1 for e in elements if e["status"] == "full"),
        "n_proxy": sum(1 for e in elements if e["status"] == "proxy"),
        "n_none": sum(1 for e in elements if e["status"] == "none"),
        "context": {
            "n_vehicles": n_veh,
            "n_work_orders": int(wo["n"]),
            "plan_qty_sum": int(wo["pq"] or 0),
            "n_prod_days": int(wo["nd"]),
            "n_tightening": int(tight["n"]),
            "n_tightening_nok": int(tight["nok"] or 0),
            "n_defect_events": EXPECT_DEFECT_ROWS,
            "line_name": LINE_NAME,
        },
        "caveats": [
            "readiness ≠ OEE。status=full 只说明该要素有字段支撑，不代表整条产线可算 OEE",
            "只有 1 条产线（总装-车门线），不存在多产线对比",
            "performance 要素缺失是本项目最大的 OEE 缺口，补数前不要报 OEE",
        ],
        "forbidden_keys": list(OEE_FORBIDDEN),
    })


def _readiness(args):
    return _readiness_data(args)


# --------------------------------------------------------------------------
# plan_vs_actual
# --------------------------------------------------------------------------
def _plan_vs_actual_data(args):
    wo = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(plan_qty) AS pq, MIN(DATE(plan_date)) AS d0,"
        " MAX(DATE(plan_date)) AS d1, COUNT(DISTINCT DATE(plan_date)) AS nd,"
        " COUNT(DISTINCT shift) AS n_shift, COUNT(DISTINCT line_name) AS n_line"
        " FROM " + T_WO)
    by_shift = jac_db.query(
        "SELECT shift, COUNT(*) AS n, SUM(plan_qty) AS pq,"
        " MIN(plan_qty) AS qmin, MAX(plan_qty) AS qmax"
        " FROM " + T_WO + " GROUP BY shift ORDER BY shift")
    by_day = jac_db.query(
        "SELECT DATE(plan_date) AS day, COUNT(*) AS n, SUM(plan_qty) AS pq"
        " FROM " + T_WO + " GROUP BY DATE(plan_date) ORDER BY day")
    veh = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT DATE(produce_date)) AS nd"
        " FROM " + T_VEH)
    veh_by_day = {str(r["day"]): int(r["n"]) for r in jac_db.query(
        "SELECT DATE(produce_date) AS day, COUNT(*) AS n FROM " + T_VEH +
        " GROUP BY DATE(produce_date) ORDER BY day")}
    plan_by_day = {str(r["day"]): int(r["pq"]) for r in by_day}
    days = sorted(set(plan_by_day) | set(veh_by_day))
    mismatch = [{"day": d, "plan_qty": plan_by_day.get(d, 0),
                 "vehicles": veh_by_day.get(d, 0)}
                for d in days if plan_by_day.get(d, 0) != veh_by_day.get(d, 0)]
    return jac_cli.ok({
        "work_orders": {
            "n_rows": int(wo["n"]),
            "plan_qty_sum": int(wo["pq"] or 0),
            "first_day": str(wo["d0"]),
            "last_day": str(wo["d1"]),
            "n_prod_days": int(wo["nd"]),
            "n_shifts": int(wo["n_shift"]),
            "n_lines": int(wo["n_line"]),
            "by_shift": by_shift,
        },
        "vehicles": {"n_rows": int(veh["n"]), "n_prod_days": int(veh["nd"])},
        "reconciliation": {
            "plan_equals_output": int(wo["pq"] or 0) == int(veh["n"]),
            "n_mismatch_days": len(mismatch),
            "mismatch_days": mismatch[:20],
            "daily_plan": [{"day": d, "plan_qty": plan_by_day.get(d, 0),
                            "vehicles": veh_by_day.get(d, 0)} for d in days],
        },
        "achievement_rate": None,
        "achievement_note": (
            "不存在 actual_qty 列，plan_qty 是唯一的数量字段；"
            "计划量恰好等于整车行数，达成率恒为 100%，没有信息量"),
        "caveats": [
            "plan_qty 每班恒为 26 台，79 天 × 2 班 × 26 = 4108 = mes_vehicle 行数 —— 造数产物",
            "mes_work_order 没有 actual_qty / start_time / end_time / 停机字段",
            "status 全为「已完成」，不存在在制/挂起工单",
            "line_name 恒为「总装-车门线」，单线场景无法做线间对比",
        ],
    })


def _plan_vs_actual(args):
    return _plan_vs_actual_data(args)


# --------------------------------------------------------------------------
# availability_proxy
# --------------------------------------------------------------------------
def _availability_data(args):
    rows = jac_db.query(
        "SELECT equipment_id, snapshot_date, health_score, failure_window,"
        " maintain_window FROM " + T_HEALTH + " ORDER BY equipment_id, snapshot_date")
    total = len(rows)
    if not total:
        return jac_cli.fail("mes_equipment_health 为空", kind="not_found")
    per_eq = defaultdict(lambda: {"n": 0, "alert": 0, "resolved": 0, "planned": 0,
                                  "score_min": None, "score_max": None})
    window_kind = Counter()
    for r in rows:
        eq = str(r["equipment_id"]).strip()
        cell = per_eq[eq]
        cell["n"] += 1
        fw = str(r["failure_window"] or "").strip()
        if fw.startswith(RESOLVED_PREFIX):
            window_kind["resolved"] += 1
            cell["resolved"] += 1
        elif fw and fw != NO_PLAN:
            window_kind["alert"] += 1
            cell["alert"] += 1
        else:
            window_kind["none"] += 1
        mw = str(r["maintain_window"] or "").strip()
        # 只数「有具体保养安排」的天，通用占位词「计划保养」不算
        cell["planned"] += 1 if mw and mw != "计划保养" else 0
        s = _r(r["health_score"], 2)
        if s is not None:
            cell["score_min"] = s if cell["score_min"] is None else min(cell["score_min"], s)
            cell["score_max"] = s if cell["score_max"] is None else max(cell["score_max"], s)
    table = []
    for eq in sorted(per_eq):
        c = per_eq[eq]
        # 「已处置」的日子工具是好的 → 只把 alert 算作停机
        down = c["alert"]
        table.append({
            "equipment_id": eq,
            "n_days": c["n"],
            "n_alert_days": c["alert"],
            "n_resolved_days": c["resolved"],
            "proxy_availability": _pct(c["n"] - down, c["n"]),
            "n_specific_maintain_days": c["planned"],
            "health_score_range": [c["score_min"], c["score_max"]],
        })
    fleet_down = window_kind["alert"]
    deploy_days = sum(c["n"] for c in per_eq.values())
    eq_names = sorted(per_eq)
    return jac_cli.ok({
        "n_equipment_days": deploy_days,
        "n_tools": len(eq_names),
        "window_kind": dict(window_kind),
        "fleet_proxy_availability": _pct(deploy_days - fleet_down, deploy_days),
        "fleet_proxy_availability_note": (
            "把所有拧紧工具的设备日汇总成一个数。这是设备级代理，不是产线可用性"),
        "n_tools_ever_alerted": sum(1 for c in per_eq.values() if c["alert"] or c["resolved"]),
        "tools_ever_alerted": [e for e in eq_names
                               if per_eq[e]["alert"] or per_eq[e]["resolved"]],
        "by_equipment": table,
        "caveats": [
            "16 台工具里只有 2 台出现过 failure_window，样本严重不均",
            "failure_window 是自由文本（暂不预警 / YYYY-MM-DD ~ MM-DD / 已处置（…）），本技能只按形态分类，不解析日期",
            "计划保养（maintain_window='计划保养'）不计入停机，因为没有保养时长",
            "`已处置（…）` 之后的日子算工具是好的，不计入停机日",
            "设备日 ≠ 产线日：一台工具停机不等于整线停机",
            "OEE 可用性 = 运行时间/计划时间，本代理是 设备日/总设备日，量纲不同",
        ],
    })


def _availability_proxy(args):
    return _availability_data(args)


# --------------------------------------------------------------------------
# quality_proxy
# --------------------------------------------------------------------------
def _quality_data(args):
    tight = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(" + NOK + ") AS nok FROM " + T_TIGHT)
    n_t = int(tight["n"])
    n_nok = int(tight["nok"] or 0)
    per_vin = jac_db.query(
        "SELECT vin, SUM(" + NOK + ") AS nok FROM " + T_TIGHT +
        " GROUP BY vin ORDER BY nok DESC")
    n_veh = len(per_vin)
    n_clean = sum(1 for r in per_vin if int(r["nok"] or 0) == 0)
    hist = Counter(int(r["nok"] or 0) for r in per_vin)
    def_vin = {str(r["vin"]) for r in jac_db.query(
        "SELECT DISTINCT vin FROM " + T_DEFECT)}
    n_def_vin = len(def_vin & {str(r["vin"]) for r in per_vin})
    by_part = jac_db.query(
        "SELECT part_name, COUNT(*) AS n FROM " + T_TIGHT +
        " WHERE " + NOK + " GROUP BY part_name ORDER BY n DESC")
    by_code = jac_db.query(
        "SELECT error_code, COUNT(*) AS n FROM " + T_TIGHT +
        " WHERE " + NOK + " GROUP BY error_code ORDER BY n DESC")
    return jac_cli.ok({
        "strict": {
            "definition": "车级一次通过（拧紧口径）：一台车的全部点位全部 OK 才算合格",
            "n_vehicles": n_veh,
            "n_clean": n_clean,
            "yield": _pct(n_clean, n_veh),
            "yield_text": f"{_pct(n_clean, n_veh):.2%}" if n_veh else None,
            "nok_histogram": {str(k): v for k, v in sorted(hist.items())},
        },
        "loose": {
            "definition": "车级 FTT（缺陷事件口径）：只有登记了 mes_defect_event 才算不良",
            "n_vehicles": n_veh,
            "n_with_defect": n_def_vin,
            "yield": _pct(n_veh - n_def_vin, n_veh),
            "yield_text": f"{_pct(n_veh - n_def_vin, n_veh):.2%}" if n_veh else None,
            "owner": "jac-yield-defect",
        },
        "point_level": {
            "definition": "点级拧紧合格率：合格记录数 / 总记录数",
            "n_records": n_t,
            "n_nok": n_nok,
            "pass_rate": _pct(n_t - n_nok, n_t, 6),
            "pass_rate_text": f"{_pct(n_t - n_nok, n_t, 6):.2%}" if n_t else None,
        },
        "gap_between_definitions": _r(
            (_pct(n_clean, n_veh) or 0) - (_pct(n_veh - n_def_vin, n_veh) or 0)),
        "nok_by_part": by_part,
        "nok_by_error_code": by_code,
        "caveats": [
            "strict 与 loose 差约 19.5 个百分点，不是矛盾，是两个不同事实的投影",
            "拧紧 NOK 与缺陷事件在本数据里几乎不相交（190 条缺陷事件对应 98 台车，"
            "其中绝大多数没有拧紧 NOK）",
            "OEE 的良品率通常用「合格件数/总件数」，本数据的件是整车，不是工序件",
            "点级合格率 99.49% 不能当良品率用——分母是 56 倍",
        ],
    })


def _quality_proxy(args):
    return _quality_data(args)


# --------------------------------------------------------------------------
# gaps
# --------------------------------------------------------------------------
GAPS = [
    {"element": "performance", "missing": ["理论节拍", "标准工时", "设计 UPH / JPH",
                                          "设备额定速度"],
     "impact": "性能要素完全不可算，OEE 整值因此不可得", "closable": False},
    {"element": "availability", "missing": ["停机事件表", "停机原因码", "换型时长",
                                           "待料/缺人记录"],
     "impact": "只能拿 16 台拧紧工具的健康快照做设备级代理，产线级不可得",
     "closable": False},
    {"element": "output", "missing": ["actual_qty", "工单开始/结束时间", "在制数量"],
     "impact": "工单达成率恒为 100%，无信息量", "closable": False},
    {"element": "quality", "missing": ["缺陷件数口径（按件还是按事件）", "返修后复判结果"],
        "impact": "两套良品率口径差 19.5 个百分点，无法收敛到一个数", "closable": True},
    {"element": "scope", "missing": ["焊装线 / 涂装线 / 总装主线数据"],
     "impact": "只有 1 条产线（总装-车门线），无法做线间对比或整车厂 OEE",
     "closable": False},
    {"element": "calendar", "missing": ["计划日历（班次时刻表）"],
     "impact": "计划时间只能按「79 个有产出的日子 × 2 班」近似", "closable": True},
]


def _gaps_data(args):
    readiness = _readiness_data(args)["data"]
    return jac_cli.ok({
        "n_gaps": len(GAPS),
        "n_blocking": sum(1 for g in GAPS if not g["closable"]),
        "gaps": GAPS,
        "readiness_summary": {
            "n_full": readiness["n_full"],
            "n_proxy": readiness["n_proxy"],
            "n_none": readiness["n_none"],
            "oee_computable": False,
        },
        "minimum_addition_to_enable_oee": [
            "1) 加 cycle_time / standard_time 到 mes_process_route（性能要素）",
            "2) 加 stop_event 表：产线、开始、结束、原因码（可用性要素）",
            "3) 加 actual_qty 与工单起止时间（产出对账）",
            "4) 明确良品率的件级口径与返修复判规则",
        ],
        "caveats": [
            "这 6 个缺口里 4 个阻塞、2 个可通过口径约定解决",
            "把 performance 补上之前，任何 OEE 数字都不要出现在报告里",
        ],
    })


def _gaps(args):
    return _gaps_data(args)


# --------------------------------------------------------------------------
# check
# --------------------------------------------------------------------------
def _check(args):
    problems = []
    warnings = []
    facts = {}

    # OEE-01 工单规模
    wo = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(plan_qty) AS pq, COUNT(DISTINCT DATE(plan_date)) AS nd"
        " FROM " + T_WO)
    facts["OEE-01"] = {"n_rows": int(wo["n"]), "plan_qty_sum": int(wo["pq"] or 0),
                       "n_prod_days": int(wo["nd"])}
    if int(wo["n"]) != EXPECT_WO_ROWS:
        problems.append(f"OEE-01 工单数 {wo['n']} ≠ {EXPECT_WO_ROWS}")
    if int(wo["pq"] or 0) != EXPECT_PLAN_QTY:
        problems.append(f"OEE-01 plan_qty 合计 {wo['pq']} ≠ {EXPECT_PLAN_QTY}")
    if int(wo["nd"]) != EXPECT_PROD_DAYS:
        problems.append(f"OEE-01 生产日 {wo['nd']} ≠ {EXPECT_PROD_DAYS}")

    # OEE-02 计划 = 实际（造数痕迹）
    n_veh = int(jac_db.scalar("SELECT COUNT(*) FROM " + T_VEH) or 0)
    cols = {c["name"] for c in jac_db.columns_of(T_WO)}
    has_actual = "actual_qty" in cols
    facts["OEE-02"] = {"plan_qty_sum": int(wo["pq"] or 0), "vehicles": n_veh,
                       "has_actual_qty": has_actual}
    if n_veh != EXPECT_VEHICLES:
        problems.append(f"OEE-02 整车数 {n_veh} ≠ {EXPECT_VEHICLES}")
    if int(wo["pq"] or 0) != n_veh:
        problems.append("OEE-02 plan_qty 合计 ≠ 整车数，历史结论需重算")
    if has_actual:
        warnings.append("OEE-02 工单表出现了 actual_qty，达成率可以算了，需重写本技能")

    # OEE-03 性能要素确实缺失
    route_cols = {c["name"] for c in jac_db.columns_of("mes_process_route")}
    perf_cols = [c for c in route_cols
                 if any(k in c.lower() for k in ("cycle", "standard", "uph", "jph", "speed"))]
    facts["OEE-03"] = {"route_columns": sorted(route_cols),
                       "performance_columns_found": perf_cols}
    if perf_cols:
        problems.append(f"OEE-03 出现节拍类字段 {perf_cols}，性能要素已可算，需改写 readiness")
    else:
        warnings.append("OEE-03 性能要素无字段支撑 → OEE 整值不可得（这是设计如此，不是缺陷）")

    # OEE-04 设备健康快照规模
    avail = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT equipment_id) AS n_eq,"
        " COUNT(DISTINCT snapshot_date) AS n_days FROM " + T_HEALTH)
    facts["OEE-04"] = {"n_rows": int(avail["n"]), "n_tools": int(avail["n_eq"]),
                       "n_days": int(avail["n_days"])}
    if int(avail["n"]) != EXPECT_HEALTH_ROWS:
        problems.append(f"OEE-04 健康快照 {avail['n']} ≠ {EXPECT_HEALTH_ROWS}")
    if int(avail["n_eq"]) != EXPECT_TQ_TOOLS:
        problems.append(f"OEE-04 工具数 {avail['n_eq']} ≠ {EXPECT_TQ_TOOLS}")
    if int(avail["n_eq"]) * int(avail["n_days"]) != int(avail["n"]):
        warnings.append("OEE-04 快照不是完整笛卡尔积，可用性代理的分母要重算")

    # OEE-05 可用性代理
    alert = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT equipment_id) AS n_eq FROM " + T_HEALTH +
        " WHERE failure_window <> %s AND failure_window NOT LIKE %s",
        [NO_PLAN, RESOLVED_PREFIX + "%"])
    n_alert = int(alert["n"] or 0)
    facts["OEE-05"] = {"n_alert_days": n_alert,
                       "n_alert_tools": int(alert["n_eq"] or 0),
                       "proxy_availability": _pct(int(avail["n"]) - n_alert,
                                                  int(avail["n"]))}
    if n_alert != EXPECT_ALERT_ROWS:
        problems.append(f"OEE-05 预警设备日 {n_alert} ≠ {EXPECT_ALERT_ROWS}")
    if int(alert["n_eq"] or 0) != EXPECT_ALERT_TOOLS:
        problems.append(f"OEE-05 预警工具数 {alert['n_eq']} ≠ {EXPECT_ALERT_TOOLS}")

    # OEE-06 良品率两套口径
    q = _quality_data(args)["data"]
    facts["OEE-06"] = {"strict": q["strict"]["yield"], "loose": q["loose"]["yield"],
                       "point_level": q["point_level"]["pass_rate"],
                       "gap": q["gap_between_definitions"],
                       "n_clean": q["strict"]["n_clean"],
                       "n_nok": q["point_level"]["n_nok"]}
    if q["strict"]["n_clean"] != EXPECT_CLEAN_VIN:
        problems.append(f"OEE-06 零 NOK 车 {q['strict']['n_clean']} ≠ {EXPECT_CLEAN_VIN}")
    if q["point_level"]["n_nok"] != EXPECT_TIGHTENING_NOK:
        problems.append(f"OEE-06 拧紧 NOK {q['point_level']['n_nok']} ≠ {EXPECT_TIGHTENING_NOK}")
    if q["point_level"]["n_records"] != EXPECT_TIGHTENING:
        problems.append(f"OEE-06 拧紧记录 {q['point_level']['n_records']} ≠ {EXPECT_TIGHTENING}")
    if q["strict"]["yield"] is not None and q["loose"]["yield"] is not None:
        if abs(q["strict"]["yield"] - q["loose"]["yield"]) < 0.05:
            problems.append("OEE-06 两套良品率口径差异 < 5pp，历史结论的前提已变")

    # 禁词自检
    payload = _readiness_data(args)["data"]
    leaked = [k for k in payload if k.lower() in OEE_FORBIDDEN and payload[k] is not None]
    facts["forbidden"] = {"keys_checked": list(OEE_FORBIDDEN), "leaked_truthy": leaked}
    if leaked:
        problems.append(f"readiness 泄漏了非空 OEE 整值字段 {leaked}")
    if payload.get("oee_value") is not None:
        problems.append("readiness.oee_value 非空，违反永不输出 OEE 整值的约束")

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

    p = sub.add_parser("readiness", parents=[jac_cli.common_parent()],
                       help="三要素可算性分级（绝不输出 oee_value）")
    p.set_defaults(func=_readiness)

    p = sub.add_parser("plan_vs_actual", parents=[jac_cli.common_parent()],
                       help="工单计划量与整车产出对账")
    p.set_defaults(func=_plan_vs_actual)

    p = sub.add_parser("availability_proxy", parents=[jac_cli.common_parent()],
                       help="用设备健康快照折算可用性代理")
    p.set_defaults(func=_availability_proxy)

    p = sub.add_parser("quality_proxy", parents=[jac_cli.common_parent()],
                       help="车级/点级良品率代理（两套口径并列）")
    p.set_defaults(func=_quality_proxy)

    p = sub.add_parser("gaps", parents=[jac_cli.common_parent()],
                       help="缺失的数据元素清单")
    p.set_defaults(func=_gaps)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="6 条口径断言（OEE-01 ~ OEE-06）")
    p.set_defaults(func=_check)

    return parser


def run(args):
    handler = getattr(args, "func", None)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可用子命令：readiness / plan_vs_actual / "
                                 "availability_proxy / quality_proxy / gaps / check")
    return handler(args)


def main(argv=None):
    return jac_cli.main(run, description=__doc__, argv=argv, parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(main())
