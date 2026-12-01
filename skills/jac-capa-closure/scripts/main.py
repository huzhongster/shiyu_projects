# -*- coding: utf-8 -*-
"""jac-capa-closure :: scripts/main.py —— 整改工单闭环（CAPA）分析。

真源
----
* MySQL ``jac_poc_mes.mes_rectify_order``（8 条 RW001~RW008）
* 佐证：``mes_spc_event``（30）/ ``mes_tightening_result``（230,048）/
  ``mes_defect_event``（190）/ ``mes_equipment_health``（1,264）/
  ``mes_iqc_inspection``（60）
* 验收口径：``poc_acceptance_metric`` 的 **AC-11 整改闭环 / 工单闭环率**

设计要点
--------
* **闭环率的分母是全部工单**（8），分子是 ``status='已闭环'`` 且
  ``actual_finish`` 非空（7）→ 0.875。这一条正好对上 AC-11 的 87.5%。
* **KB 回流率有两个分母，必须分开报**：占全部工单 = 7/8 = 0.875，
  占已闭环 = 7/7 = 1.0。用错分母会得出"知识沉淀只有 87.5%"的错误结论
  ——那个 87.5% 是闭环率，不是回流率（两者数字相同纯属巧合）。
* **AC-11 口径已修正**：``target=≥95%`` / ``actual=87.5%`` / ``pass_flag=未达标``。
  87.5 < 95 本来就是未达标，旧数据误标"达标"，已在本轮修正（CSV + 生成器
  + 演示库同步）。``summary`` / ``check`` 仍会持续核对 pass_flag 与实测值
  是否一致：一旦回退成"达标"就重新报矛盾。
* ``problem_desc`` 是自由文本，必须靠正则把点位 / 工具 / 批次捞出来才能
  去 SPC / 拧紧 / IQC / 设备健康里找佐证；捞不到的记为 ``unparsed``，
  **不许当成"没有问题"**。
* ``source='缺陷'`` 的工单，佐证可能完全落在 ``mes_tightening_result``
  而不是 ``mes_defect_event``（实测 RW003 当天缺陷事件为 0 条，但
  LH-09/10/11 各有 24 条 NOK）。按 source 猜表名会得出"无证据"的错误结论。
* ``verify_result`` 也存在脏数据：RW002 的值是"合并"两个字，不是可验收的结论。
* ``failure_window`` / ``maintain_window`` 不在本表，别混进来。

子命令
------
    summary   [--days] [--start] [--end]
    list      [--status 已闭环|进行中] [--dept 质量部] [--source SPC判异]
    source
    cycle
    evidence  [--rw RW001]
    recurrence
    kb
    check
"""
from __future__ import annotations

import sys
import re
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

T_RW = "mes_rectify_order"
T_SPC = "mes_spc_event"
T_TIGHT = "mes_tightening_result"
T_DEFECT = "mes_defect_event"
T_HEALTH = "mes_equipment_health"
T_IQC = "mes_iqc_inspection"
T_ACC = "poc_acceptance_metric"

STATUS_CLOSED = "已闭环"
STATUS_OPEN = "进行中"
KNOWN_SOURCES = ("SPC判异", "缺陷", "预测维护")
KNOWN_DEPTS = ("质量部", "设备部", "生产部", "采购部")

# AC-11 真值（poc_acceptance_metric）
AC11_ID = "AC-11"
AC11_TARGET_PCT = 95.0


def _flag_meets(flag) -> bool:
    """pass_flag 是否表示达标。

    注意：不能用 ``"达标" in flag`` —— “未达标” 包含子串 “达标”，CJK
    前缀会把这个判断永远置真（实测过，会让修正后的数据仍被报成矛盾）。
    """
    return str(flag or "").strip() == "达标"

# 期望真值：闭环 7 / 8。写死是为了让 check 能在数据漂移时立刻叫出来。
EXPECT_TOTAL = 8
EXPECT_CLOSED = 7

# ── 自由文本解析 ────────────────────────────────────────────────────────
# 点位是 ``LH-09`` 这种【门 + 两位数字】；工位是 ``LH-SUB-02`` / ``LH-MOUNT-01``
# 这种带 SUB/MOUNT 段的形式。两者必须分开写——拿 SUB|MOUNT 去匹配点位永远 0 命中。
RE_POINT = re.compile(r"\b(?:LH|RH|LR|RR)-\d{2}\b")
RE_STATION = re.compile(r"\b(?:LH|RH|LR|RR)-(?:SUB|MOUNT)-\d{2}\b")
RE_TOOL = re.compile(r"\bTQ-\d{3}\b")
RE_LOT = re.compile(r"\bLOT-\d{4}-[A-Z]\b")
RE_OP = re.compile(r"\bOP-\d{4}\b")
RE_QTY = re.compile(r"(\d+)\s*台")

# 文本 → 拧紧错误码（用于"没有点位信息时按当日同码 NOK 找佐证"）
ERROR_BY_TEXT = (
    ("扭矩偏低", "E-LOW"), ("超下限", "E-LOW"), ("低于下限", "E-LOW"),
    ("扭矩偏高", "E-HIGH"), ("超上限", "E-HIGH"), ("高于上限", "E-HIGH"),
    ("上升", "E-HIGH"),
    ("滑牙", "E-SLIP"), ("角度超差", "E-ANGLE"),
)

# 问题族。顺序即优先级：先匹配到的赢。
# 必须把**更具体的根因词**排在现象词前面，否则 RW006（"扭矩偏低…新员工未按
# 对角顺序"）会被并进批次类"扭矩偏低"，把两条毫不相干的根因算成一次复发。
FAMILIES = (
    ("标定漂移", ("标定",)),
    ("摩擦系数超差", ("摩擦系数",)),
    ("滑牙", ("滑牙",)),
    ("作业顺序", ("对角顺序", "新员工", "员工")),
    ("温度越阈", ("温度", "℃")),
    ("扭矩偏低", ("扭矩偏低", "超下限", "低于下限")),
    ("扭矩上升", ("上升",)),
)

CAVEATS_BASE = [
    "闭环率分母 = 全部工单（8），不是已闭环数；分子要求 status='已闭环' "
    "且 actual_finish 非空，两条缺一不可。",
    "KB 回流率有两个分母：占全部工单 7/8=0.875，占已闭环 7/7=1.0。"
    "报告里必须写清用的是哪个，别把闭环率当成回流率。",
    "整改周期用日历天算（整改是计时动作，跨周日也要计），"
    "和产出率的'生产日'口径不是一回事。",
    "problem_desc / verify_result 是自由文本，点位与工具靠正则解析；"
    "解析不到不等于问题不存在。",
    "source='缺陷' 的订单佐证可能只落在 mes_tightening_result，"
    "mes_defect_event 当日为 0 条不代表没发生。",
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


def _dt(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    raise ValueError(f"无法解析时间：{value!r}")


def _bounds():
    """数据真实边界 (首条创建日, 末条创建日)。窗口锚点必须是它，不是 now()。"""
    row = jac_db.query_one(
        f"SELECT MIN(DATE(create_time)) AS a, MAX(DATE(create_time)) AS b FROM {T_RW}")
    first = _d(row["a"]) if row and row.get("a") else date(2026, 11, 3)
    last = _d(row["b"]) if row and row.get("b") else date(2026, 11, 10)
    return first, last


def _resolve_window(args):
    """→ (start_date, end_date, label)。默认窗口 = 数据真实边界。"""
    first, last = _bounds()
    start = _d(getattr(args, "start", None))
    end = _d(getattr(args, "end", None))
    days = int(getattr(args, "days", 0) or 0)
    if end is None:
        end = last
    if start is None:
        start = end - timedelta(days=days) if days > 0 else first
    if end < start:
        raise ValueError(f"窗口终点早于起点：{start} > {end}")
    label = start.isoformat() if start == end else f"{start} ~ {end}"
    return start, end, label


def _pct(num, den, nd=4):
    if not den:
        return None
    return round(num / den, nd)


def _r(value, nd=2):
    if value is None:
        return None
    try:
        return round(float(value), nd)
    except (TypeError, ValueError):
        return value


def _parse_refs(text):
    """从自由文本里捞出点位 / 工位 / 工具 / 批次 / 操作口径。"""
    text = text or ""
    return {
        "point_ids": sorted(set(RE_POINT.findall(text))),
        "station_codes": sorted(set(RE_STATION.findall(text))),
        "tool_ids": sorted(set(RE_TOOL.findall(text))),
        "lots": sorted(set(RE_LOT.findall(text))),
        "operators": sorted(set(RE_OP.findall(text))),
    }


def _implied_error(text):
    for word, code in ERROR_BY_TEXT:
        if word in (text or ""):
            return code
    return None


def _family(text):
    for name, words in FAMILIES:
        if any(w in (text or "") for w in words):
            return name
    return "未分类"


# ── 取数 ────────────────────────────────────────────────────────────────
def _orders(start=None, end=None):
    sql = (f"SELECT rw_no, source, problem_desc, resp_dept, resp_person, "
           f"create_time, measure, plan_finish, actual_finish, status, "
           f"verify_result, feedback_kb FROM {T_RW}")
    params = []
    if start and end:
        sql += " WHERE DATE(create_time) BETWEEN %s AND %s"
        params += [start.isoformat(), end.isoformat()]
    sql += " ORDER BY create_time, rw_no"
    rows = jac_db.query(sql, params or None, limit=None)
    for r in rows:
        r["create_date"] = _d(r["create_time"])
        r["plan_finish"] = _d(r["plan_finish"])
        r["actual_finish"] = _d(r["actual_finish"])
        r["_refs"] = _parse_refs(r["problem_desc"])
        r["_family"] = _family(r["problem_desc"])
    return rows


def _is_closed(r):
    """闭环 = status 已闭环 **且** actual_finish 非空。两个条件缺一不可。"""
    return r.get("status") == STATUS_CLOSED and r.get("actual_finish") is not None


def _cycle_days(r):
    """→ dict。整改周期一律用**日历天**（跨周日也计）。"""
    create = r["create_date"]
    out = {"planned_days": None, "actual_days": None, "deviation_days": None,
           "verdict": None}
    if create and r.get("plan_finish"):
        out["planned_days"] = (r["plan_finish"] - create).days
    if create and r.get("actual_finish"):
        out["actual_days"] = (r["actual_finish"] - create).days
    if r.get("plan_finish") and r.get("actual_finish"):
        dev = (r["actual_finish"] - r["plan_finish"]).days
        out["deviation_days"] = dev
        out["verdict"] = "提前" if dev < 0 else ("按期" if dev == 0 else "延后")
    return out


# ══════════════════════════════════════════════════════════════════════════
# summary
# ══════════════════════════════════════════════════════════════════════════
def _summary(args):
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)

    closed = [r for r in rows if _is_closed(r)]
    open_orders = [r for r in rows if not _is_closed(r)]
    kb_yes = [r for r in rows if (r.get("feedback_kb") or "").strip() == "是"]
    kb_closed_yes = [r for r in closed if (r.get("feedback_kb") or "").strip() == "是"]

    cycles = [_cycle_days(r) for r in rows]
    actual_days = [c["actual_days"] for c in cycles if c["actual_days"] is not None]
    planned_days = [c["planned_days"] for c in cycles if c["planned_days"] is not None]
    verdicts = Counter(c["verdict"] for c in cycles if c["verdict"])

    closure_rate = _pct(len(closed), len(rows))
    kb_rate_all = _pct(len(kb_yes), len(rows))
    kb_rate_closed = _pct(len(kb_closed_yes), len(closed))

    acc = jac_db.query_one(
        f"SELECT metric_id, metric_name, target_value, actual_value, pass_flag, "
        f"remark FROM {T_ACC} WHERE metric_id = %s", [AC11_ID])
    ac11 = jac_cli.to_jsonable(acc) if acc else None
    contradiction = None
    if acc:
        measured = _pct(len(closed) * 100, len(rows), 1)
        meets_target = measured is not None and measured >= AC11_TARGET_PCT
        flag_meets = _flag_meets(acc["pass_flag"])
        problem = None
        if not meets_target:
            problem = (f"实测闭环率 {measured}% 低于目标 {acc['target_value']}，"
                       + ("pass_flag 也是「未达标」，口径一致。" if not flag_meets else
                          f"但 pass_flag 写的是「{acc['pass_flag']}」。以数据为准："
                          "该项未达标，不许照抄 pass_flag。"))
        contradiction = {
            "metric_id": AC11_ID,
            "target": acc["target_value"],
            "reported_actual": acc["actual_value"],
            "reported_pass_flag": acc["pass_flag"],
            "measured_from_orders_pct": measured,
            "ok": meets_target,
            "pass_flag_matches": meets_target == flag_meets,
            "problem": problem,
        }

    return jac_cli.ok({
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "window_label": label,
        "totals": {
            "n_orders": len(rows),
            "n_closed": len(closed),
            "n_open": len(open_orders),
            "closure_rate": closure_rate,
            "closure_rate_pct": None if closure_rate is None else round(closure_rate * 100, 2),
        },
        "kb_feedback": {
            "yes_of_all": len(kb_yes),
            "yes_of_closed": len(kb_closed_yes),
            "rate_of_all_orders": kb_rate_all,
            "rate_of_closed_orders": kb_rate_closed,
            "note": ("回流率有两个分母：占全部工单 "
                     f"{len(kb_yes)}/{len(rows)}={kb_rate_all}；占已闭环 "
                     f"{len(kb_closed_yes)}/{len(closed)}={kb_rate_closed}。"
                     "报告里必须写明用的是哪个——0.875 这个数字同时也是闭环率，"
                     "两者含义完全不同。"),
            "closed_without_kb": [r["rw_no"] for r in closed
                                  if (r.get("feedback_kb") or "").strip() != "是"],
            "still_open_but_kb": [r["rw_no"] for r in open_orders
                                  if (r.get("feedback_kb") or "").strip() == "是"],
        },
        "cycle": {
            "planned_days_mean": _r(sum(planned_days) / len(planned_days), 2)
            if planned_days else None,
            "actual_days_mean": _r(sum(actual_days) / len(actual_days), 2)
            if actual_days else None,
            "actual_days_max": max(actual_days) if actual_days else None,
            "verdicts": dict(verdicts),
            "deviation_note": "deviation_days 为负表示提前完成。",
        },
        "open_orders": [{"rw_no": r["rw_no"], "resp_dept": r["resp_dept"],
                         "plan_finish": r["plan_finish"],
                         "days_to_plan": (r["plan_finish"] - r["create_date"]).days
                         if r["plan_finish"] and r["create_date"] else None,
                         "problem_desc": r["problem_desc"]}
                        for r in open_orders],
        "acceptance_ac11": ac11,
        "acceptance_ac11_check": contradiction,
        "caveats": CAVEATS_BASE,
    })


# ══════════════════════════════════════════════════════════════════════════
# list
# ══════════════════════════════════════════════════════════════════════════
def _list(args):
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)

    want_status = (getattr(args, "status", "") or "").strip()
    want_dept = (getattr(args, "dept", "") or "").strip()
    want_source = (getattr(args, "source", "") or "").strip()
    if want_status:
        rows = [r for r in rows
                if r["status"] == want_status
                or (want_status == STATUS_OPEN and not _is_closed(r))]
    if want_dept:
        rows = [r for r in rows if (r["resp_dept"] or "").strip() == want_dept]
    if want_source:
        rows = [r for r in rows if (r["source"] or "").strip() == want_source]

    limit = int(getattr(args, "limit", 0) or 0) or 50
    out = []
    for r in rows[:limit]:
        c = _cycle_days(r)
        out.append({
            "rw_no": r["rw_no"],
            "source": r["source"],
            "resp_dept": r["resp_dept"],
            "resp_person": r["resp_person"],
            "status": r["status"],
            "is_closed": _is_closed(r),
            "create_time": r["create_time"],
            "plan_finish": r["plan_finish"],
            "actual_finish": r["actual_finish"],
            "feedback_kb": r["feedback_kb"],
            "family": r["_family"],
            "refs": r["_refs"],
            "problem_desc": r["problem_desc"],
            "measure": r["measure"],
            "verify_result": r["verify_result"],
            **c,
        })

    return jac_cli.ok({
        "window_label": label,
        "filters": {"status": want_status or None, "dept": want_dept or None,
                    "source": want_source or None},
        "n_matched": len(rows),
        "n_returned": len(out),
        "orders": out,
        "note": ("verify_result 也可能不是可验收结论（实测 RW002 的值是「合并」），"
                 "不要把它当成闭环证据。" if any(
                     (r["verify_result"] or "").strip() in ("合并", "无", "见附件")
                     for r in rows) else None),
    })


# ══════════════════════════════════════════════════════════════════════════
# source
# ══════════════════════════════════════════════════════════════════════════
def _source(args):
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)

    by_source = Counter((r["source"] or "未知").strip() for r in rows)
    by_dept = Counter((r["resp_dept"] or "未知").strip() for r in rows)
    cross = defaultdict(Counter)
    for r in rows:
        cross[(r["source"] or "未知").strip()][(r["resp_dept"] or "未知").strip()] += 1

    closed_by_source = defaultdict(int)
    for r in rows:
        if _is_closed(r):
            closed_by_source[(r["source"] or "未知").strip()] += 1

    return jac_cli.ok({
        "window_label": label,
        "n_orders": len(rows),
        "by_source": [{"source": k, "n": v, "share": _pct(v, len(rows)),
                       "closed": closed_by_source.get(k, 0),
                       "closure_rate": _pct(closed_by_source.get(k, 0), v)}
                      for k, v in by_source.most_common()],
        "by_dept": [{"dept": k, "n": v, "share": _pct(v, len(rows))}
                    for k, v in by_dept.most_common()],
        "source_x_dept": [{"source": s, "dept": d, "n": n}
                          for s, counter in cross.items()
                          for d, n in counter.most_common()],
        "facts": {
            "known_sources": list(KNOWN_SOURCES),
            "known_depts": list(KNOWN_DEPTS),
            "unexpected_sources": sorted(set(by_source) - set(KNOWN_SOURCES)),
            "unexpected_depts": sorted(set(by_dept) - set(KNOWN_DEPTS)),
        },
        "interpretation": (
            "一个来源事件可以开出多张工单（整改、验证、采购各一张），"
            "所以「工单数」不等于「问题数」。按问题族看才准（recurrence 子命令）。"),
    })


# ══════════════════════════════════════════════════════════════════════════
# cycle
# ══════════════════════════════════════════════════════════════════════════
def _cycle(args):
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)
    items = []
    for r in rows:
        c = _cycle_days(r)
        items.append({
            "rw_no": r["rw_no"], "source": r["source"], "dept": r["resp_dept"],
            "status": r["status"], "create_date": r["create_date"],
            "plan_finish": r["plan_finish"], "actual_finish": r["actual_finish"],
            **c,
        })
    overdue = [i for i in items if (i["deviation_days"] or 0) > 0]
    return jac_cli.ok({
        "window_label": label,
        "unit": "日历天（跨周日也计；不是生产日）",
        "orders": items,
        "summary": {
            "n": len(items),
            "overdue_closed": [i["rw_no"] for i in overdue],
            "still_open": [i["rw_no"] for i in items if i["actual_finish"] is None],
            "actual_days_mean": _r(
                sum(i["actual_days"] for i in items if i["actual_days"] is not None)
                / max(1, len([i for i in items if i["actual_days"] is not None])), 2),
            "planned_days_mean": _r(
                sum(i["planned_days"] for i in items if i["planned_days"] is not None)
                / max(1, len([i for i in items if i["planned_days"] is not None])), 2),
        },
        "open_note": ("进行中的工单没有 actual_finish，因此不参与 actual_days / "
                      "deviation 统计；用 0 填充会把平均周期算短。"),
        "caveats": ["整改周期是日历天，产出率的生产日是另一套口径，不要互相换算。"],
    })


# ══════════════════════════════════════════════════════════════════════════
# evidence —— 工单声称的问题有没有数据支撑
# ══════════════════════════════════════════════════════════════════════════
EVIDENCE_LOOKBACK_DAYS = 7


def _spc_evidence(points, create_dt):
    if not points:
        return []
    lo = create_dt - timedelta(days=EVIDENCE_LOOKBACK_DAYS)
    marks = ",".join(["%s"] * len(points))
    return jac_cli.to_jsonable(jac_db.query(
        f"SELECT spc_id, point_id, rule_name, chart_type, trigger_time, "
        f"actual_value, ucl, lcl, alarm_level FROM {T_SPC} "
        f"WHERE point_id IN ({marks}) AND trigger_time BETWEEN %s AND %s "
        "ORDER BY trigger_time",
        list(points) + [lo.strftime("%Y-%m-%d %H:%M:%S"),
                        create_dt.strftime("%Y-%m-%d %H:%M:%S")], limit=None))


def _tight_evidence(points, error_code, create_date):
    """点位已知就按点位查；点位未知就按当日同错误码查（**不要跳过**）。"""
    day = create_date.isoformat()
    if points:
        marks = ",".join(["%s"] * len(points))
        rows = jac_db.query(
            f"SELECT point_id, error_code, COUNT(*) AS n, "
            f"COUNT(DISTINCT vin) AS n_vin FROM {T_TIGHT} "
            f"WHERE point_id IN ({marks}) AND status_code = 'NOK' "
            "AND DATE(ts) BETWEEN DATE_SUB(%s, INTERVAL 7 DAY) AND %s "
            "GROUP BY point_id, error_code ORDER BY n DESC",
            list(points) + [day, day], limit=None)
        n_vin = int(jac_db.scalar(
            f"SELECT COUNT(DISTINCT vin) FROM {T_TIGHT} "
            f"WHERE point_id IN ({marks}) AND status_code = 'NOK' "
            "AND DATE(ts) BETWEEN DATE_SUB(%s, INTERVAL 7 DAY) AND %s",
            list(points) + [day, day]) or 0)
        return {"scope": f"点位 {list(points)}（创建日往前 {EVIDENCE_LOOKBACK_DAYS} 天）",
                "rows": jac_cli.to_jsonable(rows),
                "n_vin_distinct": n_vin}
    if error_code:
        rows = jac_db.query(
            f"SELECT point_id, error_code, COUNT(*) AS n, "
            f"COUNT(DISTINCT vin) AS n_vin FROM {T_TIGHT} "
            "WHERE status_code = 'NOK' AND error_code = %s AND DATE(ts) = %s "
            "GROUP BY point_id, error_code ORDER BY n DESC",
            [error_code, day], limit=None)
        n_vin = int(jac_db.scalar(
            f"SELECT COUNT(DISTINCT vin) FROM {T_TIGHT} "
            "WHERE status_code = 'NOK' AND error_code = %s AND DATE(ts) = %s",
            [error_code, day]) or 0)
        return {"scope": (f"全厂当日 {day} 且 error_code={error_code}"
                          "（描述里没有点位，只能全厂口径）"),
                "rows": jac_cli.to_jsonable(rows),
                "n_vin_distinct": n_vin}
    return None


def _defect_evidence(points, create_date):
    """当日缺陷事件。"""
    day = create_date.isoformat()
    if points:
        # station_code → point_id 是一对多，join 会放大行数，必须 COUNT(DISTINCT event_id)
        marks = ",".join(["%s"] * len(points))
        rows = jac_db.query(
            f"SELECT d.defect_code, d.station_code, "
            f"COUNT(DISTINCT d.event_id) AS n FROM {T_DEFECT} d "
            "JOIN mes_process_route pr ON pr.station_code = d.station_code "
            f"WHERE pr.point_id IN ({marks}) AND DATE(d.detect_time) = %s "
            "GROUP BY d.defect_code, d.station_code",
            list(points) + [day], limit=None)
        return jac_cli.to_jsonable(rows)
    return jac_cli.to_jsonable(jac_db.query(
        f"SELECT defect_code, station_code, COUNT(*) AS n FROM {T_DEFECT} "
        "WHERE DATE(detect_time) = %s GROUP BY defect_code, station_code",
        [day], limit=None))


def _iqc_evidence(lots):
    if not lots:
        return None
    marks = ",".join(["%s"] * len(lots))
    rows = jac_db.query(
        f"SELECT inspect_no, material_no, batch_no, supplier_name, inspect_item, "
        f"standard_val, actual_val, judge_result, inspect_date FROM {T_IQC} "
        f"WHERE batch_no IN ({marks}) ORDER BY inspect_no",
        list(lots), limit=None)
    rows = jac_cli.to_jsonable(rows)
    # supplier_name / inspect_item 实测带空格（"宁波紧固件（模 拟）"、"摩擦 系数"），
    # 比对前必须去掉空格，否则会把同一家供应商算成两家。
    bad = [r for r in rows if str(r.get("judge_result") or "").replace(" ", "") == "不合格"]
    return {
        "lots": list(lots),
        "n_rows": len(rows),
        "n_bad": len(bad),
        "bad_items": [f"{r['batch_no']}/{r['inspect_item']}="
                      f"{r['actual_val']}(标准 {r['standard_val']})" for r in bad],
        "rows": rows,
        "note": "supplier_name / inspect_item 含多余空格，比较时必须先 strip 再去内部空格。",
    }


def _health_evidence(tools):
    if not tools:
        return None
    marks = ",".join(["%s"] * len(tools))
    rows = jac_db.query(
        f"SELECT equipment_id, snapshot_date, health_score, degrade_metric, "
        f"current_value, threshold_value, failure_window, maintain_window, "
        f"root_cause_cat, confidence FROM {T_HEALTH} "
        f"WHERE equipment_id IN ({marks}) ORDER BY equipment_id, snapshot_date DESC",
        list(tools), limit=None)
    rows = jac_cli.to_jsonable(rows)
    latest = {}
    for r in rows:  # 已按 snapshot_date DESC 排，首次出现即最新
        latest.setdefault(r["equipment_id"], r)
    return {"latest": list(latest.values()), "n_snapshots": len(rows)}


def _one_evidence(r):
    create_dt = _dt(r["create_time"])
    create_date = create_dt.date()
    refs = r["_refs"]
    err = _implied_error(r["problem_desc"])

    spc = _spc_evidence(refs["point_ids"], create_dt)
    tight = _tight_evidence(refs["point_ids"], err, create_date)
    defect = _defect_evidence(refs["point_ids"], create_date)
    iqc = _iqc_evidence(refs["lots"])
    health = _health_evidence(refs["tool_ids"])

    n_tight = sum(int(x["n"]) for x in (tight or {}).get("rows", []))
    has = {
        "spc_events": len(spc),
        "tightening_nok": n_tight,
        "defect_events": len(defect or []),
        "iqc_bad": (iqc or {}).get("n_bad", 0),
        "health_rows": (health or {}).get("n_snapshots", 0),
    }
    checked = [k for k, v in has.items() if v]
    if not any(has.values()):
        verdict = "no_evidence"
    elif len(checked) == 1:
        verdict = "single_source"
    else:
        verdict = "multi_source"

    # 工单文本里的"N 台"是人工写的，和拧紧表的 distinct VIN 天然不是一个口径：
    # SPC 只记判异发生那一刻的车，拧紧表记的是整天所有 NOK 车。
    # 两者不等**不是**数据错误，别拿它互相证伪。
    qty_match = RE_QTY.search(r["problem_desc"] or "")
    claimed = int(qty_match.group(1)) if qty_match else None
    measured = (tight or {}).get("n_vin_distinct")
    qty = {
        "claimed_in_text": claimed,
        "measured_nok_vin": measured,
        "same_order": (claimed == measured) if (claimed is not None
                                                and measured is not None) else None,
        "note": ("两者的统计口径不同：工单里写的台数来自事发当时的人工判断，"
                 "measured_nok_vin 来自拧紧表全窗口去重。不相等不代表某一方错，"
                 "只能说明「影响面」与「判异面」不是同一个集合。"),
    }

    return {
        "rw_no": r["rw_no"],
        "source": r["source"],
        "create_time": r["create_time"],
        "refs": refs,
        "implied_error_code": err,
        "counts": has,
        "qty": qty,
        "verdict": verdict,
        "verdict_text": {
            "multi_source": "多个数据源同时佐证",
            "single_source": "只有单一数据源佐证，结论要留余地",
            "no_evidence": "没找到任何数据佐证——要么描述里的对象没解析出来，"
                           "要么问题确实无法在数据里复盘",
        }[verdict],
        "spc_events": spc,
        "tightening": tight,
        "defect_events": defect,
        "iqc": iqc,
        "equipment_health": health,
    }


def _evidence(args):
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)
    want = (getattr(args, "rw", "") or "").strip()
    if want:
        rows = [r for r in rows if r["rw_no"] == want]
        if not rows:
            return jac_cli.fail(f"工单 {want!r} 不存在",
                                kind="bad_input",
                                hint="可用 rw_no 形如 RW001~RW008；先跑 list 看看。")
    limit = int(getattr(args, "limit", 0) or 0) or 50
    items = [_one_evidence(r) for r in rows[:limit]]
    return jac_cli.ok({
        "window_label": label,
        "n": len(items),
        "orders": items,
        "unparsed": [
            {"rw_no": it["rw_no"], "problem_desc": r["problem_desc"]}
            for it, r in zip(items, rows[:limit])
            if not any(it["refs"].values())
        ],
        "note": ("unparsed 里的工单在描述里没有任何点位/工具/批次编号，"
                 "只能按日期 + 错误码在全厂范围找佐证。这并不等于「没有问题」。"),
    })


# ══════════════════════════════════════════════════════════════════════════
# recurrence —— 问题族聚合与复发判定
# ══════════════════════════════════════════════════════════════════════════
SAME_INCIDENT_HOURS = 24


def _recurrence(args):
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)
    groups = defaultdict(list)
    for r in rows:
        groups[r["_family"]].append(r)

    families = []
    for name, members in groups.items():
        members.sort(key=lambda x: _dt(x["create_time"]))
        first_dt = _dt(members[0]["create_time"])
        last_dt = _dt(members[-1]["create_time"])
        span_hours = round((last_dt - first_dt).total_seconds() / 3600.0, 2)
        first_closed = next((m for m in members if m.get("actual_finish")), None)

        if len(members) == 1:
            pattern = "single"
            text = "单次发生"
        elif span_hours <= SAME_INCIDENT_HOURS:
            pattern = "same_incident"
            text = (f"{len(members)} 张工单在 {span_hours} 小时内开出，"
                    "属于同一事件的多视角开单（整改/验证/采购各一张），"
                    "不是多次复发；统计问题数时只能算 1 个。")
        elif first_closed and _dt(members[-1]["create_time"]).date() > first_closed["actual_finish"]:
            pattern = "recurrence"
            text = ("后一张工单开在前一张闭环之后，属于真复发——"
                    "要检查前一张的 measure 是否落到了 KB 且被执行。")
        else:
            pattern = "parallel"
            text = "时间上重叠但跨天，属于并行推进，需确认是否同一根因。"

        families.append({
            "family": name,
            "n_orders": len(members),
            "pattern": pattern,
            "pattern_text": text,
            "span_hours": span_hours,
            "rw_nos": [m["rw_no"] for m in members],
            "depts": sorted({(m["resp_dept"] or "").strip() for m in members}),
            "sources": sorted({(m["source"] or "").strip() for m in members}),
            "first_create": members[0]["create_time"],
            "last_create": members[-1]["create_time"],
            "members": [{"rw_no": m["rw_no"], "create_time": m["create_time"],
                         "dept": m["resp_dept"], "source": m["source"],
                         "status": m["status"], "problem_desc": m["problem_desc"]}
                        for m in members],
        })

    families.sort(key=lambda x: (-x["n_orders"], x["first_create"]))
    multi = [f for f in families if f["n_orders"] > 1]
    # 独立事件数：同一事件多单只算 1，真复发/并行按单数算
    incidents = 0
    for f in families:
        incidents += 1 if f["pattern"] in ("single", "same_incident") else f["n_orders"]
    return jac_cli.ok({
        "window_label": label,
        "n_orders": len(rows),
        "n_families": len(families),
        "n_multi_order_families": len(multi),
        "est_distinct_incidents": incidents,
        "families": families,
        "key_point": ("8 张工单不等于 8 个问题。同一族、24 小时内开出的多张工单"
                      "是同一事件，汇报「问题数」时不能直接用工单数。"),
        "family_rules": [{"family": n, "keywords": list(w)} for n, w in FAMILIES],
    })


# ══════════════════════════════════════════════════════════════════════════
# kb —— 知识回流
# ══════════════════════════════════════════════════════════════════════════
def _kb(args):
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)
    closed = [r for r in rows if _is_closed(r)]
    yes_all = [r for r in rows if (r.get("feedback_kb") or "").strip() == "是"]
    yes_closed = [r for r in closed if (r.get("feedback_kb") or "").strip() == "是"]

    gaps = []
    for r in closed:
        if (r.get("feedback_kb") or "").strip() == "是":
            continue
        gaps.append({"rw_no": r["rw_no"], "family": r["_family"],
                     "dept": r["resp_dept"],
                     "problem": "已闭环但未回流知识库",
                     "risk": "同类问题下次会从头查一遍"})

    return jac_cli.ok({
        "window_label": label,
        "n_orders": len(rows),
        "n_closed": len(closed),
        "yes_all": len(yes_all),
        "yes_closed": len(yes_closed),
        "rate_of_all_orders": _pct(len(yes_all), len(rows)),
        "rate_of_closed_orders": _pct(len(yes_closed), len(closed)),
        "denominator_rule": ("回流率的分母应当是**已闭环**工单：在办工单还没产出"
                             "可沉淀的结论，把它算进分母会低估。"),
        "gaps": gaps,
        "kb_items": [{"rw_no": r["rw_no"], "family": r["_family"],
                      "dept": r["resp_dept"], "measure": r["measure"],
                      "verify_result": r["verify_result"]} for r in yes_closed],
        "caution": ("RW007 是进行中且 feedback_kb=否——这是自洽的，"
                    "不要把它当成「未回流」问题；只有已闭环却未回流的才算缺口。"),
    })


# ══════════════════════════════════════════════════════════════════════════
# check —— 口径自检
# ══════════════════════════════════════════════════════════════════════════
def _check(args):
    problems, warnings, facts = [], [], {}

    n_total = int(jac_db.scalar(f"SELECT COUNT(*) FROM {T_RW}") or 0)
    n_closed = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_RW} "
        f"WHERE status = %s AND actual_finish IS NOT NULL", [STATUS_CLOSED]) or 0)
    n_status_closed = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_RW} WHERE status = %s", [STATUS_CLOSED]) or 0)
    n_open = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_RW} WHERE status = %s", [STATUS_OPEN]) or 0)

    facts.update({"n_orders": n_total, "n_closed": n_closed,
                  "n_status_closed": n_status_closed, "n_open": n_open,
                  "closure_rate": _pct(n_closed, n_total)})

    # 1. 期望真值
    if n_total != EXPECT_TOTAL:
        problems.append(f"工单总数 {n_total} ≠ 期望 {EXPECT_TOTAL}")
    if n_closed != EXPECT_CLOSED:
        problems.append(f"闭环数 {n_closed} ≠ 期望 {EXPECT_CLOSED}")

    # 2. status 与 actual_finish 必须一致
    if n_status_closed != n_closed:
        problems.append(
            f"status='已闭环' 有 {n_status_closed} 条，但 actual_finish 非空的只有 "
            f"{n_closed} 条——闭环判定要求两者同时成立")
    bad_open = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_RW} WHERE status = %s AND actual_finish IS NOT NULL",
        [STATUS_OPEN]) or 0)
    facts["open_with_actual_finish"] = bad_open
    if bad_open:
        problems.append(f"{bad_open} 条「进行中」却有 actual_finish，状态口径失效")

    # 3. 闭环必须真的有验收结论
    no_verify = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_RW} WHERE status = %s "
        "AND (verify_result IS NULL OR TRIM(verify_result) = '')", [STATUS_CLOSED]) or 0)
    facts["closed_without_verify"] = no_verify
    if no_verify:
        problems.append(f"{no_verify} 条已闭环工单没有 verify_result")

    # 4. verify_result 是否是可验收的结论（不是"合并"这种）
    thin = jac_db.query(
        f"SELECT rw_no, verify_result FROM {T_RW} WHERE status = %s "
        "AND CHAR_LENGTH(TRIM(COALESCE(verify_result,''))) < 6", [STATUS_CLOSED],
        limit=None)
    facts["thin_verify"] = jac_cli.to_jsonable(thin)
    for r in thin:
        warnings.append(f"{r['rw_no']} 的 verify_result={r['verify_result']!r} 过短，"
                        "不像可验收的结论（实测脏数据）")

    # 5. 日期合理性
    bad_date = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_RW} WHERE actual_finish IS NOT NULL "
        "AND actual_finish < DATE(create_time)") or 0)
    facts["actual_before_create"] = bad_date
    if bad_date:
        problems.append(f"{bad_date} 条实际完成日早于创建日，日期不可信")
    bad_plan = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_RW} WHERE plan_finish < DATE(create_time)") or 0)
    facts["plan_before_create"] = bad_plan
    if bad_plan:
        problems.append(f"{bad_plan} 条计划完成日早于创建日")

    # 6. 枚举合法性
    for col, known in (("source", KNOWN_SOURCES), ("resp_dept", KNOWN_DEPTS),
                       ("status", (STATUS_CLOSED, STATUS_OPEN))):
        vals = {str(r[col] or "").strip() for r in jac_db.query(
            f"SELECT DISTINCT {col} FROM {T_RW}", limit=None)}
        extra = sorted(vals - set(known))
        facts[f"{col}_values"] = sorted(vals)
        if extra:
            problems.append(f"{col} 出现未预期取值 {extra}（已知 {list(known)}）")

    kb_vals = {str(r["feedback_kb"] or "").strip() for r in jac_db.query(
        f"SELECT DISTINCT feedback_kb FROM {T_RW}", limit=None)}
    facts["feedback_kb_values"] = sorted(kb_vals)
    if not kb_vals <= {"是", "否"}:
        problems.append(f"feedback_kb 出现 {sorted(kb_vals)}，应只有 是/否")

    # 7. 主键唯一性
    dup = jac_db.query(
        f"SELECT rw_no, COUNT(*) AS n FROM {T_RW} GROUP BY rw_no HAVING n > 1",
        limit=None)
    facts["duplicate_rw_no"] = jac_cli.to_jsonable(dup)
    if dup:
        problems.append(f"rw_no 重复：{[r['rw_no'] for r in dup]}")

    # 8. AC-11 与实测闭环率是否一致（pass_flag 口径核对）
    acc = jac_db.query_one(
        f"SELECT metric_id, target_value, actual_value, pass_flag FROM {T_ACC} "
        "WHERE metric_id = %s", [AC11_ID])
    if not acc:
        problems.append(f"poc_acceptance_metric 里找不到 {AC11_ID}")
    else:
        measured = _pct(n_closed * 100, n_total, 1)
        try:
            reported = float(str(acc["actual_value"]).replace("%", "").strip())
        except ValueError:
            reported = None
        facts["ac11"] = {
            "target": acc["target_value"], "reported_actual": acc["actual_value"],
            "reported_pass_flag": acc["pass_flag"],
            "measured_pct": measured, "reported_pct": reported,
        }
        if reported is not None and measured is not None and abs(reported - measured) > 0.05:
            problems.append(
                f"AC-11 记录值 {reported}% 与实测闭环率 {measured}% 不一致")
        flag_meets = _flag_meets(acc["pass_flag"])
        facts["ac11"]["pass_flag_matches"] = (
            measured is None or (measured >= AC11_TARGET_PCT) == flag_meets)
        if measured is not None and measured < AC11_TARGET_PCT and flag_meets:
            # 数据修正后正常不该走到这里；一旦回退成"达标"立即报矛盾
            warnings.append(
                f"AC-11 自相矛盾：目标 ≥{AC11_TARGET_PCT}%，实测 {measured}%，"
                f"pass_flag 却是「{acc['pass_flag']}」。按数据判定为**未达标**，"
                "任何汇报都不许照抄 pass_flag。")
            facts["ac11_contradiction"] = True
        else:
            facts["ac11_contradiction"] = False

    # 9. KB 回流两个分母
    n_kb = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_RW} WHERE feedback_kb = '是'") or 0)
    facts["kb_of_all"] = _pct(n_kb, n_total)
    facts["kb_of_closed"] = _pct(n_kb, n_closed)
    if facts["kb_of_all"] is not None and facts["kb_of_closed"] is not None \
            and abs(facts["kb_of_all"] - facts["kb_of_closed"]) > 1e-9:
        warnings.append(
            "KB 回流率两个分母不同值 "
            f"({n_kb}/{n_total}={facts['kb_of_all']} vs "
            f"{n_kb}/{n_closed}={facts['kb_of_closed']})，报告里必须注明分母")

    # 10. summary 与 check 自洽
    ns = argparse.Namespace(days=0, start=None, end=None, limit=0)
    s = _summary(ns)["data"]
    if s["totals"]["n_orders"] != n_total:
        problems.append(f"summary 总数 {s['totals']['n_orders']} ≠ 全表 {n_total}")
    if s["totals"]["n_closed"] != n_closed:
        problems.append(f"summary 闭环数 {s['totals']['n_closed']} ≠ 全表 {n_closed}")

    # 11. 每条工单的文本至少能解析出一个对象，或明确列进 unparsed
    rows = _orders()
    parsed = [r["rw_no"] for r in rows if any(r["_refs"].values())]
    facts["parsed_orders"] = parsed
    facts["unparsed_orders"] = [r["rw_no"] for r in rows if r["rw_no"] not in parsed]

    # 12. 问题族守恒
    fam = Counter(r["_family"] for r in rows)
    facts["families"] = dict(fam)
    if sum(fam.values()) != n_total:
        problems.append(f"问题族合计 {sum(fam.values())} ≠ 工单总数 {n_total}")

    return jac_cli.ok({
        "status": "ok" if not problems else "drift",
        "problems": problems,
        "warnings": warnings,
        "facts": facts,
        "denominators": {
            "closure_rate": "已闭环(status+actual_finish) / 全部工单",
            "kb_rate": "回流「是」/ 全部工单 或 / 已闭环（必须注明是哪个）",
            "cycle_days": "日历天（含周日），不是生产日",
        },
    })


# ══════════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════════
def build_parser():
    parser = jac_cli.build_parser(
        "整改工单闭环（CAPA）分析：闭环率 / 来源分布 / 周期 / 证据 / 复发 / 知识回流",
        with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    def window(p):
        p.add_argument("--start", help="窗口起点 YYYY-MM-DD（按 create_time 日期）")
        p.add_argument("--end", help="窗口终点 YYYY-MM-DD")
        return p

    p = sub.add_parser("summary", parents=[jac_cli.common_parent()],
                       help="口径总览：闭环率 / KB 回流双分母 / 周期 / AC-11 核对")
    window(p)
    p.set_defaults(func=_summary)

    p = sub.add_parser("list", parents=[jac_cli.common_parent()],
                       help="工单明细（可按状态/部门/来源过滤）")
    p.add_argument("--status", default="", choices=["", STATUS_CLOSED, STATUS_OPEN],
                   help="按状态过滤")
    p.add_argument("--dept", default="", help="按责任部门过滤，如 质量部")
    p.add_argument("--source", default="", help="按来源过滤，如 SPC判异")
    window(p)
    p.set_defaults(func=_list)

    p = sub.add_parser("source", parents=[jac_cli.common_parent()],
                       help="来源 × 责任部门交叉分布")
    window(p)
    p.set_defaults(func=_source)

    p = sub.add_parser("cycle", parents=[jac_cli.common_parent()],
                       help="整改周期：计划工期 / 实际周期 / 提前延后")
    window(p)
    p.set_defaults(func=_cycle)

    p = sub.add_parser("evidence", parents=[jac_cli.common_parent()],
                       help="工单声称的问题有没有 SPC/拧紧/IQC/设备健康佐证")
    p.add_argument("--rw", default="", help="只看一张工单，如 RW001")
    window(p)
    p.set_defaults(func=_evidence)

    p = sub.add_parser("recurrence", parents=[jac_cli.common_parent()],
                       help="问题族聚合与复发判定（同一事件多单 vs 真复发）")
    window(p)
    p.set_defaults(func=_recurrence)

    p = sub.add_parser("kb", parents=[jac_cli.common_parent()],
                       help="知识回流：已闭环未回流的缺口")
    window(p)
    p.set_defaults(func=_kb)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="口径自检（12 组断言 + AC-11 口径核对）")
    p.set_defaults(func=_check)

    return parser


def run(args):
    handler = getattr(args, "func", None)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可选：summary/list/source/cycle/evidence/"
                                 "recurrence/kb/check")
    try:
        return handler(args)
    except ValueError as e:
        return jac_cli.fail(str(e), kind="bad_input",
                            hint="日期要 YYYY-MM-DD；窗口不许终点早于起点。")


def main(argv=None):
    return jac_cli.main(run, description=__doc__, argv=argv,
                        parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(main())
