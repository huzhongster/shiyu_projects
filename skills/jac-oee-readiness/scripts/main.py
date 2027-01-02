# -*- coding: utf-8 -*-
"""jac-oee-readiness :: 涂装线 OEE 可算性体检。

**本技能的第一条规则：不报 OEE。**

三项要素里性能（Performance）没有任何数据支撑：``mes_paint_process_spec``
只有 target/lower/upper 与工艺参数，没有 cycle_time / 标准工时 / 设计节拍。
硬算出来的 OEE 是编的。输出的是 readiness 分级：``full`` / ``proxy`` / ``none``。

数据事实
--------
* ``mes_vehicle`` 4,108 台 / 79 个生产日 / 158 个 (日期, 班次) 组，每组 26 台。
* ``mes_equipment_health`` 7,900 行 = 100 台设备 × 79 个快照日；
  其中 ``failure_window`` 非"暂不预警"且未"已处置"的设备日 88 条、涉及 2 台。
* 良品率两套口径：
  - strict：4,108 台中 3,208 台 56 点全 OK → 78.09%
  - loose：4,108 台中 119 台有缺陷事件 → 97.10%
  - point_level：228,969 / 230,048 = 99.531%（**不是良品率**）

子命令
------
    readiness          三要素可算性分级（绝不输出 OEE 值）
    plan_vs_actual     计划班次与整车产出的对账
    availability_proxy 设备健康快照折算的可用性代理
    quality_proxy      strict / loose / point_level 三套口径
    gaps               补齐 OEE 所需的最小加字段清单
    check              6 条口径断言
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
import jac_prep  # noqa: E402

T_VEH = "mes_vehicle"
T_PARAM = "mes_paint_param_result"
T_DEFECT = "mes_defect_event"
T_HEALTH = "mes_equipment_health"
T_SPEC = "mes_paint_process_spec"

EXPECT_VEHICLES = 4108
EXPECT_SLOTS = 158
EXPECT_PROD_DAYS = 79
EXPECT_HEALTH_ROWS = 7900
EXPECT_EQUIPMENT = 100
EXPECT_PARAM_ROWS = 230048
EXPECT_PARAM_NOK = 1079
EXPECT_CLEAN_VINS = 3208
EXPECT_DEFECT_VINS = 119
PLAN_QTY_PER_SLOT = 26
NO_PLAN = "暂不预警"
RESOLVED_PREFIX = "已处置"
NOK = "status_code = 'NOK'"
OEE_FORBIDDEN = ("oee", "oee_value", "oee_pct", "oee_percent", "oee_total")


def _pct(a, b, nd=4):
    if not b:
        return None
    return round(float(a) / float(b), nd)


def _r(x, nd=4):
    if x is None:
        return None
    try:
        return round(float(x), nd)
    except (TypeError, ValueError):
        return None


def _health_stats() -> dict:
    agg = jac_db.query_one(
        f"SELECT COUNT(*) AS n, COUNT(DISTINCT equipment_id) AS eq, "
        f"COUNT(DISTINCT snapshot_date) AS days FROM {T_HEALTH}") or {}
    alert = jac_db.query_one(
        f"SELECT COUNT(*) AS n, COUNT(DISTINCT equipment_id) AS eq FROM {T_HEALTH} "
        "WHERE failure_window <> %s AND failure_window NOT LIKE %s",
        (NO_PLAN, RESOLVED_PREFIX + "%")) or {}
    n = int(agg.get("n") or 0)
    alert_n = int(alert.get("n") or 0)
    return {
        "n_equipment_days": n,
        "n_equipment": int(agg.get("eq") or 0),
        "n_snapshot_days": int(agg.get("days") or 0),
        "n_alert_days": alert_n,
        "n_alert_equipment": int(alert.get("eq") or 0),
        "availability_proxy": _pct(n - alert_n, n),
    }


def _quality_stats() -> dict:
    clean = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(nok = 0) AS clean FROM ("
        "SELECT vin, SUM(" + NOK + ") AS nok FROM " + T_PARAM +
        " GROUP BY vin) t") or {}
    n_veh = int(clean.get("n") or 0)
    n_clean = int(clean.get("clean") or 0)
    pc = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(" + NOK + ") AS nok FROM " + T_PARAM) or {}
    n_param = int(pc.get("n") or 0)
    n_nok = int(pc.get("nok") or 0)
    n_def_vin = int(jac_db.scalar(
        f"SELECT COUNT(DISTINCT vin) FROM {T_DEFECT}") or 0)
    return {
        "n_vehicles": n_veh,
        "strict_clean_vins": n_clean,
        "strict": _pct(n_clean, n_veh),
        "loose_bad_vins": n_def_vin,
        "loose": _pct(n_veh - n_def_vin, n_veh),
        "n_param": n_param, "n_param_nok": n_nok,
        "point_level": _pct(n_param - n_nok, n_param),
    }


def _plan_stats() -> dict:
    slot = jac_db.query_one(
        "SELECT COUNT(*) AS groups_, SUM(n) AS total, MIN(n) AS mn, MAX(n) AS mx, "
        "COUNT(DISTINCT produce_date) AS days FROM ("
        "SELECT produce_date, shift, COUNT(*) AS n FROM " + T_VEH +
        " GROUP BY produce_date, shift) t") or {}
    return {
        "n_slots": int(slot.get("groups_") or 0),
        "plan_qty_sum": int(slot.get("total") or 0),
        "min_per_slot": int(slot.get("mn") or 0),
        "max_per_slot": int(slot.get("mx") or 0),
        "n_prod_days": int(slot.get("days") or 0),
    }


# --------------------------------------------------------------------------- #
# readiness
# --------------------------------------------------------------------------- #
def _readiness(args) -> dict:
    h = _health_stats()
    q = _quality_stats()
    plan = _plan_stats()
    elements = [
        {
            "element": "availability", "name_cn": "可用性",
            "status": "proxy", "formula": "运行时间 / 计划时间",
            "proxy_value": h["availability_proxy"],
            "proxy_text": f"{h['availability_proxy']:.2%}"
            if h["availability_proxy"] is not None else None,
            "denominator": f"{h['n_equipment_days']} 设备日 = "
                           f"{h['n_equipment']} 台 × {h['n_snapshot_days']} 天",
            "why_not_full": [
                "OEE 的可用性是产线级，不是单台设备级",
                "没有停机事件表（stop/downtime），只有 failure_window 自由文本",
                "只覆盖 100 台涂装旋转设备/风机，不覆盖整条涂装线",
                "换型、待料、缺人、计划检修等原因在数据里不存在",
            ],
        },
        {
            "element": "performance", "name_cn": "性能",
            "status": "none", "formula": "理论节拍 × 实际产出 / 运行时间",
            "proxy_value": None, "proxy_text": None, "denominator": None,
            "why_not_full": [
                "mes_paint_process_spec 没有 cycle_time / standard_time / UPH 字段",
                "mes_paint_param_result 有 ts，能算实际节拍但没有理论基线",
                "设备额定转速/链速不是整车节拍，不能直接当性能分母",
                "全库没有任何设计产能或标准工时字段",
            ],
        },
        {
            "element": "quality", "name_cn": "良品率",
            "status": "full", "formula": "合格产出 / 总产出",
            "proxy_value": q["strict"],
            "proxy_text": f"{q['strict']:.2%}" if q["strict"] is not None else None,
            "denominator": f"{q['n_vehicles']} 台整车",
            "why_not_full": [
                f"零 NOK 车占比 = {q['strict']:.2%}（严口径，任一参数点 NOK 即不良）",
                f"缺陷事件 FTT = {q['loose']:.2%}（宽口径，只有登记缺陷才算不良）",
                "两套口径必须同时报，不能用点级 99.53% 冒充良品率",
            ],
        },
    ]
    return jac_cli.ok({
        "oee_computable": False,
        "oee_value": None,
        "oee_refused_reason": "三要素里性能没有任何数据支撑，任何 OEE 整值都是编造的",
        "elements": elements,
        "n_full": sum(1 for e in elements if e["status"] == "full"),
        "n_proxy": sum(1 for e in elements if e["status"] == "proxy"),
        "n_none": sum(1 for e in elements if e["status"] == "none"),
        "context": {
            "n_vehicles": q["n_vehicles"],
            "n_production_slots": plan["n_slots"],
            "n_prod_days": plan["n_prod_days"],
            "n_param_records": q["n_param"],
            "n_param_nok": q["n_param_nok"],
        },
        "forbidden_keys": list(OEE_FORBIDDEN),
        "caveats": [
            "readiness ≠ OEE；full 只说明该要素有字段支撑",
            "涂装车间只有 3 条工艺线体，不存在整车厂级 OEE",
            "性能缺失是硬缺口，补 cycle_time 之前不要报 OEE",
            "生产日/样本过滤使用统一生产日历（手动覆盖优先于 MES 排产日历）；OEE 的 MES 排产分母与健康快照口径分别说明",
        ],
    })


def _plan_vs_actual(args) -> dict:
    plan = _plan_stats()
    rows = jac_db.query(
        "SELECT produce_date, shift, COUNT(*) AS n FROM " + T_VEH +
        " GROUP BY produce_date, shift ORDER BY produce_date, shift", limit=None)
    by_date = Counter()
    for r in rows:
        by_date[str(r["produce_date"])] += int(r["n"])
    dates = sorted(by_date)
    return jac_cli.ok({
        "n_slots": plan["n_slots"],
        "plan_qty_sum": plan["plan_qty_sum"],
        "n_prod_days": plan["n_prod_days"],
        "per_slot": {"min": plan["min_per_slot"], "max": plan["max_per_slot"],
                     "expected": PLAN_QTY_PER_SLOT},
        "by_day": [{"date": d, "n": by_date[d]} for d in dates],
        "achievement_rate": None,
        "achievement_note": "mes_vehicle 没有 actual_qty/plan_qty 两列，"
                            "产出与计划同源；本表只能证明'排了多少'，"
                            "不能证明'做了多少'，因此不给达成率",
        "caveats": ["158 组 = 79 生产日 × 2 班，每组 26 台是造数设定，不是产能上限"],
    })


def _availability_proxy(args) -> dict:
    h = _health_stats()
    rows = jac_db.query(
        "SELECT equipment_id, COUNT(*) AS n, "
        "SUM(failure_window <> %s AND failure_window NOT LIKE %s) AS alert_n, "
        "MIN(health_score) AS min_score, MAX(health_score) AS max_score "
        f"FROM {T_HEALTH} GROUP BY equipment_id ORDER BY alert_n DESC, min_score",
        (NO_PLAN, RESOLVED_PREFIX + "%"), limit=None)
    details = []
    for r in rows[: max(1, int(args.top))]:
        details.append({
            "equipment_id": r["equipment_id"],
            "n_days": int(r["n"]), "n_alert_days": int(r["alert_n"] or 0),
            "health_min": _r(r["min_score"], 1),
            "health_max": _r(r["max_score"], 1),
        })
    return jac_cli.ok({
        **h,
        "proxy_formula": "(设备日 - 预警设备日) / 设备日",
        "proxy_value": h["availability_proxy"],
        "top_equipment": details,
        "limitations": [
            "设备级代理，不是产线可用性",
            "只有 2 台设备出现过预警窗口，样本极端不均",
            "单台风机停机不等于整线停机（并行工位可降速运行）",
            "真实停机原因（换型/待料/缺人/计划检修）不在数据里",
        ],
    })


def _quality_proxy(args) -> dict:
    q = _quality_stats()
    return jac_cli.ok({
        "strict": {
            "definition": "一台车 56 个参数点全部 OK 才算合格",
            "n_clean": q["strict_clean_vins"], "n_vehicles": q["n_vehicles"],
            "value": q["strict"],
        },
        "loose": {
            "definition": "只有登记了 mes_defect_event 才算不良",
            "n_bad": q["loose_bad_vins"], "n_vehicles": q["n_vehicles"],
            "value": q["loose"],
        },
        "point_level": {
            "definition": "合格参数记录 / 总参数记录（分母是 56 倍，不能当良品率）",
            "n_ok": q["n_param"] - q["n_param_nok"], "n_records": q["n_param"],
            "value": q["point_level"],
        },
        "gap_pp": round((q["loose"] - q["strict"]) * 100, 2)
        if q["loose"] is not None and q["strict"] is not None else None,
        "note": "strict 与 loose 差 19 个百分点，因为参数 NOK 与缺陷事件不是逐条对应",
        "caveats": ["报良品率必须注明口径"],
    })


def _gaps(args) -> dict:
    gaps = [
        {"gap": "performance", "blocking": True,
         "need": "mes_paint_process_spec 增加 cycle_time / standard_time（秒/台）",
         "why": "没有理论节拍，性能分子分母都无从谈起"},
        {"gap": "availability", "blocking": True,
         "need": "新增 stop_event(line, start, end, reason_code) 停机事件表",
         "why": "failure_window 是设备级自由文本，不能折算出产线停机时间"},
        {"gap": "output", "blocking": True,
         "need": "工单表增加 actual_qty、工单起止时间、在制数量",
         "why": "当前计划与产出同源，达成率恒等于 100%，没有信息量"},
        {"gap": "scope", "blocking": True,
         "need": "前处理/电泳/中涂/面漆/套色/返修各线体的节拍与停线数据",
         "why": "只有设备健康与车身产出，不足以覆盖整条涂装线"},
        {"gap": "quality_rule", "blocking": False,
         "need": "件级良品口径与返修复判规则",
         "why": "strict 与 loose 相差 19 个百分点，需要业务确认用哪套"},
        {"gap": "calendar", "blocking": False,
         "need": "班次时刻表与计划日历（含停产日）",
         "why": "当前只能从车辆记录反推生产日"},
    ]
    return jac_cli.ok({
        "n_gaps": len(gaps),
        "n_blocking": sum(1 for g in gaps if g["blocking"]),
        "gaps": gaps,
        "minimum_to_compute_oee": [
            "cycle_time（性能）", "stop_event（可用性）",
            "actual_qty（产出）", "整线范围数据（范围）",
        ],
        "oee_value": None,
        "note": "补齐 4 个阻塞项之前，任何 OEE 数字都不得写进报告",
    })


def _check(args) -> dict:
    problems = []
    warnings = []
    q = _quality_stats()
    h = _health_stats()
    plan = _plan_stats()
    try:
        cal = jac_prep.calendar_meta("2026-08-13", "2026-11-12")
    except Exception:  # noqa: BLE001
        cal = None

    # OEE-01 生产日历
    if plan["n_slots"] != EXPECT_SLOTS:
        problems.append(f"OEE-01 生产班次组 {plan['n_slots']} ≠ {EXPECT_SLOTS}")
    if plan["plan_qty_sum"] != EXPECT_VEHICLES:
        problems.append(f"OEE-01 班次台数合计 {plan['plan_qty_sum']} ≠ {EXPECT_VEHICLES}")
    if plan["n_prod_days"] != EXPECT_PROD_DAYS:
        problems.append(f"OEE-01 生产日 {plan['n_prod_days']} ≠ {EXPECT_PROD_DAYS}")
    if cal and cal.get("overriddenDays"):
        warnings.append(
            f"统一生产日历存在 {len(cal['overriddenDays'])} 天手动覆盖；"
            "OEE 的 MES 排产分母与设备健康快照需分别核对，不混用口径"
        )

    # OEE-02 工单/产出对账：mes_vehicle 没有 actual_qty
    cols = {str(c["name"]).lower() for c in jac_db.columns_of(T_VEH)}
    has_actual = "actual_qty" in cols
    if plan["plan_qty_sum"] != EXPECT_VEHICLES:
        problems.append("OEE-02 计划量与整车数不一致")
    if has_actual:
        problems.append("OEE-02 mes_vehicle 出现了 actual_qty，需重写达成率口径")

    # OEE-03 规格表不存在节拍字段
    spec_cols = {str(c["name"]).lower() for c in jac_db.columns_of(T_SPEC)}
    cycle_words = ("cycle", "standard_time", "uph", "jph", "speed", "takt")
    cycle_hits = sorted(c for c in spec_cols if any(w in c for w in cycle_words))
    if cycle_hits:
        problems.append(f"OEE-03 规格表出现疑似节拍字段 {cycle_hits}，性能可算性需重评")

    # OEE-04 健康快照规模（默认种子基线 7,900/100/79；统一日历/重算后允许动态规模）
    baseline_health = (h["n_equipment_days"] == EXPECT_HEALTH_ROWS
                       and h["n_equipment"] == EXPECT_EQUIPMENT
                       and h["n_snapshot_days"] == EXPECT_PROD_DAYS)
    if h["n_equipment"] != EXPECT_EQUIPMENT:
        problems.append(f"OEE-04 设备数 {h['n_equipment']} ≠ {EXPECT_EQUIPMENT}")
    expected_dynamic = h["n_equipment"] * h["n_snapshot_days"]
    if h["n_equipment_days"] != expected_dynamic:
        problems.append(
            f"OEE-04 健康快照 {h['n_equipment_days']} ≠ {h['n_equipment']}×{h['n_snapshot_days']}"
        )
    if not baseline_health:
        warnings.append(
            f"OEE-04 当前动态健康基线 rows={h['n_equipment_days']} "
            f"days={h['n_snapshot_days']}（默认种子 7900/79）"
        )

    # OEE-05 可用性代理（默认种子精确断言；动态基线只核对公式一致性）
    if baseline_health:
        if h["n_alert_days"] != 88:
            problems.append(f"OEE-05 预警设备日 {h['n_alert_days']} ≠ 88")
        if h["n_alert_equipment"] != 2:
            problems.append(f"OEE-05 预警设备 {h['n_alert_equipment']} ≠ 2")
        expected_proxy = round((EXPECT_HEALTH_ROWS - 88) / EXPECT_HEALTH_ROWS, 4)
        if h["availability_proxy"] != expected_proxy:
            problems.append(f"OEE-05 可用性代理 {h['availability_proxy']} ≠ {expected_proxy}")
    elif h["availability_proxy"] is None:
        problems.append("OEE-05 可用性代理为空")
    else:
        warnings.append(
            f"OEE-05 当前为动态可用性代理 {h['availability_proxy']} "
            f"(预警设备日 {h['n_alert_days']})"
        )

    # OEE-06 良品率三口径
    if q["strict_clean_vins"] != EXPECT_CLEAN_VINS:
        problems.append(f"OEE-06 零 NOK 车 {q['strict_clean_vins']} ≠ {EXPECT_CLEAN_VINS}")
    if q["n_param"] != EXPECT_PARAM_ROWS:
        problems.append(f"OEE-06 参数记录 {q['n_param']} ≠ {EXPECT_PARAM_ROWS}")
    if q["n_param_nok"] != EXPECT_PARAM_NOK:
        problems.append(f"OEE-06 参数 NOK {q['n_param_nok']} ≠ {EXPECT_PARAM_NOK}")
    if q["loose_bad_vins"] != EXPECT_DEFECT_VINS:
        problems.append(f"OEE-06 缺陷车 {q['loose_bad_vins']} ≠ {EXPECT_DEFECT_VINS}")

    readiness = _readiness(argparse.Namespace())
    payload = readiness.get("data", {})
    forbidden_filled = [k for k in OEE_FORBIDDEN
                        if k != "oee" and payload.get(k) not in (None, False)]
    if forbidden_filled:
        problems.append(f"readiness 填充了禁止键 {forbidden_filled}")

    return jac_cli.ok({
        "status": "ok" if not problems else "fail",
        "problems": problems,
        "warnings": warnings,
        "n_problems": len(problems),
        "n_warnings": len(warnings),
        "facts": {
            "plan": plan, "health": h,
            "quality": q,
            "calendar": cal,
            "spec_cycle_fields": cycle_hits,
        },
        "assertions": {
            "OEE-01": "158 组 / 4,108 台 / 79 生产日",
            "OEE-02": "mes_vehicle 无 actual_qty，达成率不给值",
            "OEE-03": "mes_paint_process_spec 无 cycle/standard/UPH 字段",
            "OEE-04": "7,900 设备日 = 100 台 × 79 天",
            "OEE-05": "88 预警设备日 / 2 台 / 代理可用性 98.89%",
            "OEE-06": "strict 78.09% / loose 97.10% / point 99.531%",
        },
    })


_HANDLERS = {
    "readiness": _readiness, "plan_vs_actual": _plan_vs_actual,
    "availability_proxy": _availability_proxy, "quality_proxy": _quality_proxy,
    "gaps": _gaps, "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser("江淮涂装线 OEE 可算性体检（永不输出 OEE 值）",
                              with_common=False)

    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")
    sub.add_parser("readiness", parents=[common()], help="三要素可算性分级")
    sub.add_parser("plan_vs_actual", parents=[common()], help="班次计划与整车产出对账")
    p = sub.add_parser("availability_proxy", parents=[common()],
                       help="设备健康快照折算可用性代理")
    p.add_argument("--top", type=int, default=10)
    sub.add_parser("quality_proxy", parents=[common()], help="三套良品率口径")
    sub.add_parser("gaps", parents=[common()], help="OEE 数据缺口清单")
    sub.add_parser("check", parents=[common()], help="6 条口径断言")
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
