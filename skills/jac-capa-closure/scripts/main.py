# -*- coding: utf-8 -*-
"""jac-capa-closure :: 涂装整改闭环（CAPA）分析。

回答一个问题——**问题整改到位了吗，还是只是把工单关掉了**。

真源
----
``mes_rectify_order``（17 条：RW001~RW008 + RW101~RW109）。
佐证：``mes_spc_event`` / ``mes_paint_param_result`` / ``mes_defect_event`` /
``mes_equipment_health`` / ``mes_iqc_inspection``。

设计要点
--------
* **闭环 = status='已闭环' 且 actual_finish 非空**，两个条件缺一不可。
* 闭环率分母是全部工单；KB 回流率有两个分母（全部 / 已闭环），报数必须注明。
* 核心 8 单（RW001~RW008）的闭环率是 POC 验收 AC-11 的口径（7/8=87.5%，
  目标 ≥95%，未达标）；全表 17 单是 14/17=82.35%。两个数都要报。
* 整改周期用日历天；在办工单不参与 actual_days / deviation 统计。
* 工单数 ≠ 问题数：RW001/RW002/RW003 是同一事件（LOT-MQ-2610-B 色差/膜厚）
  的三个视角；`recurrence` 会把它们聚成一个 incident。
* `source` 不能直接映射成表名：source='缺陷' 的证据可能落在参数结果表。
* `verify_result` 可能是"合并"这类不可采信的短文本，不用它判闭环。

子命令
------
    summary / list / source / cycle / evidence / recurrence / kb / check
"""
from __future__ import annotations

import pathlib
import re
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
import jac_ops  # noqa: E402

T_RW = "mes_rectify_order"
T_SPC = "mes_spc_event"
T_PARAM = "mes_paint_param_result"
T_DEFECT = "mes_defect_event"
T_HEALTH = "mes_equipment_health"
T_IQC = "mes_iqc_inspection"

STATUS_CLOSED = "已闭环"
STATUS_OPEN = "进行中"
KNOWN_SOURCES = ("SPC判异", "缺陷", "预测维护", "供应商")
KNOWN_DEPTS = ("质量部", "设备部", "生产部", "采购部")
AC11_ID = "AC-11"
AC11_TARGET_PCT = 95.0
AC11_CORE_ORDERS = tuple(f"RW{i:03d}" for i in range(1, 9))

#: 自由文本里的对象
RE_POINT = re.compile(r"\b(?:PT|ED|OV|ZT|MQ|TS|RW|QC|SJ|SS)-\d{2}\b")
RE_STATION = re.compile(r"\b(?:PT-LINE|ED-TANK|OV-ED|ZT-BOOTH|ZT-OVEN|MQ-BOOTH|"
                        r"MQ-OVEN|TS-BOOTH|TS-OVEN|RW-BOOTH|QC-STATION|SJ-ROOM|"
                        r"SS-CONVEYOR)-\d{2}\b")
RE_DEVICE = re.compile(r"\b(?:EAU|ASU|ARU|EW|PE|OE|M12|M16|BWD)\d{3}[A-Za-z0-9_]*\b")
RE_EQ_UID = re.compile(r"[A-Z0-9]+(?:/[A-Za-z0-9_.-]+){2,}")
RE_LOT = re.compile(r"\bLOT-[A-Z]{2}-\d{4}-[A-Z]\b")
RE_OP = re.compile(r"\bOP-\d{4}\b")
RE_QTY = re.compile(r"(\d+)\s*台")

#: 问题族：顺序即优先级，先匹配到的赢
FAMILIES = (
    ("施工黏度/固体分", ("黏度", "固体分", "色浆", "细度")),
    ("PMT/炉温", ("PMT", "炉温", "轴承")),
    ("断面风速/桔皮", ("风速", "桔皮", "叶轮")),
    ("面漆膜厚/色差", ("膜厚", "色差")),
    ("光泽/闪干清线", ("光泽", "闪干", "清线")),
    ("附着力", ("附着力",)),
    ("前处理槽液", ("磷化", "总酸", "脱脂", "游离碱")),
    ("供应商来料", ("供应商", "来料", "8D", "包装", "过滤", "密封胶")),
)

CAVEATS = [
    "闭环率分母 = 全部工单；分子要求 status='已闭环' 且 actual_finish 非空",
    "KB 回流率有两个分母：占全部 14/17=82.35%，占已闭环 14/14=100%",
    "AC-11 口径只看核心 8 单（RW001~RW008），与全表 17 单不是一个分母",
    "整改周期用日历天，和产出率的'生产日'口径不是一回事",
    "problem_desc 是自由文本，对象靠正则解析；解析不到不等于问题不存在",
    "source='缺陷' 的证据可能只落在参数结果表，不能按 source 猜表名",
    "平台运行期整改单（jac_rectify_ticket）与 MES 历史 mes_rectify_order 是两套口径；平台新单不进入 AC-11 历史分母",
]


def _s(value):
    return str(value).strip() if value is not None else None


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
        return None


def _dt(value) -> datetime | None:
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
    return None


def _bounds() -> tuple[date, date]:
    row = jac_db.query_one(
        f"SELECT MIN(DATE(create_time)) AS a, MAX(DATE(create_time)) AS b FROM {T_RW}")
    return (_d(row["a"]) or date(2026, 11, 3)), (_d(row["b"]) or date(2026, 11, 10))


def _resolve_window(args) -> tuple[date, date, str]:
    first, last = _bounds()
    start = _d(getattr(args, "start", None))
    end = _d(getattr(args, "end", None)) or last
    days = int(getattr(args, "days", 0) or 0)
    if start is None:
        start = end - timedelta(days=days) if days > 0 else first
    if end < start:
        raise ValueError(f"窗口终点早于起点：{start} > {end}")
    return start, end, f"{start} ~ {end}"


def _orders(start: date | None = None, end: date | None = None) -> list[dict]:
    sql = ("SELECT rw_no, source, problem_desc, resp_dept, resp_person, "
           "supplier_code, owner_type, d8_stage, d8_due, create_time, measure, "
           "plan_finish, actual_finish, status, verify_result, feedback_kb "
           f"FROM {T_RW}")
    params: list = []
    if start and end:
        sql += " WHERE DATE(create_time) BETWEEN %s AND %s"
        params += [start.isoformat(), end.isoformat()]
    sql += " ORDER BY rw_no"
    return jac_db.query(sql, params, limit=None)


def _platform_orders(start: date | None = None, end: date | None = None) -> list[dict]:
    """平台运行期整改单（归档 jac_rectify_ticket），映射成 MES 工单字段便于统一统计。"""
    rows = jac_ops.platform_rectify_orders(
        start=start, end=end, limit=500,
    )
    out = []
    for r in rows:
        out.append({
            "rw_no": r.get("rwNo"),
            "source": r.get("source") or "平台",
            "problem_desc": r.get("problemDesc") or "",
            "resp_dept": r.get("respDept") or "",
            "resp_person": r.get("respPerson") or "",
            "supplier_code": r.get("supplierCode"),
            "d8_stage": r.get("d8Stage"),
            "create_time": r.get("createdAt"),
            "actual_finish": r.get("actualFinish"),
            "status": r.get("status") or "",
            "verify_result": r.get("verifyResult") or "",
            "feedback_kb": r.get("feedbackKb") or "否",
            "link_type": r.get("linkType"),
            "link_ref": r.get("linkRef"),
        })
    return out


def _is_closed(r: dict) -> bool:
    return (str(r.get("status") or "").strip() == STATUS_CLOSED
            and r.get("actual_finish") is not None)


def _summary_rows(rows: list[dict]) -> dict:
    total = len(rows)
    closed = [r for r in rows if _is_closed(r)]
    open_rows = [r for r in rows if not _is_closed(r)]
    kb_yes = [r for r in rows if str(r.get("feedback_kb") or "").strip() == "是"]
    core = [r for r in rows if str(r.get("rw_no")) in AC11_CORE_ORDERS]
    core_closed = [r for r in core if _is_closed(r)]
    return {
        "n_orders": total, "n_closed": len(closed), "n_open": len(open_rows),
        "closure_rate": round(len(closed) / total, 4) if total else None,
        "kb_yes": len(kb_yes),
        "kb_rate_all": round(len(kb_yes) / total, 4) if total else None,
        "kb_rate_closed": round(len(kb_yes) / len(closed), 4) if closed else None,
        "core8": {
            "n_orders": len(core), "n_closed": len(core_closed),
            "closure_rate": round(len(core_closed) / len(core), 4) if core else None,
            "target_pct": AC11_TARGET_PCT,
            "actual_pct": round(len(core_closed) / len(core) * 100, 2)
            if core else None,
            "pass_flag": ("达标" if core
                          and len(core_closed) / len(core) * 100 >= AC11_TARGET_PCT
                          else "未达标"),
            "note": "AC-11 口径只看 RW001~RW008",
        },
        "open_orders": [r["rw_no"] for r in open_rows],
    }


def _summary(args) -> dict:
    start, end, label = _resolve_window(args)
    source_mode = getattr(args, "source", None) or "mes"
    if source_mode == "platform":
        rows = _platform_orders(start, end)
        s = _summary_rows(rows)
        s["core8"] = {
            "n_orders": None,
            "note": "平台运行期整改单不参与 AC-11 核心 8 单历史口径",
        }
        return jac_cli.ok({
            "source": "platform",
            "window": label,
            **s,
            "n_orders": len(rows),
            "note": "平台运行期整改单口径（jac_rectify_ticket）；不进入 POC AC-11 历史分母",
            "caveats": CAVEATS,
        })
    rows = _orders(start, end)
    s = _summary_rows(rows)
    platform_rows = _platform_orders(start, end) if source_mode == "all" else []
    by_source = Counter(str(r.get("source") or "—") for r in rows)
    by_dept = Counter(str(r.get("resp_dept") or "—") for r in rows)
    closed = [r for r in rows if _is_closed(r)]
    cycles = [(_d(r["actual_finish"]) - _d(str(r["create_time"])[:10])).days
              for r in closed if r.get("actual_finish") and r.get("create_time")]
    return jac_cli.ok({
        "window": label,
        **s,
        "by_source": dict(by_source.most_common()),
        "by_dept": dict(by_dept.most_common()),
        "cycle": {"n_closed": len(cycles),
                  "avg_calendar_days": round(sum(cycles) / len(cycles), 2)
                  if cycles else None,
                  "max_calendar_days": max(cycles) if cycles else None,
                  "min_calendar_days": min(cycles) if cycles else None},
        "ac11_check": {
            "id": AC11_ID, "target_pct": AC11_TARGET_PCT,
            "actual_pct": s["core8"]["actual_pct"],
            "pass_flag": s["core8"]["pass_flag"],
            "consistent": (s["core8"]["actual_pct"] is not None
                           and (s["core8"]["actual_pct"] >= AC11_TARGET_PCT)
                           == (s["core8"]["pass_flag"] == "达标")),
        },
        **({"platform_runtime": {
            "n_orders": len(platform_rows),
            "orders": platform_rows[:20],
            "note": "平台运行期整改单单独列示，不与 MES 17 单混算 AC-11",
        }} if source_mode == "all" else {}),
        "caveats": CAVEATS,
    })


def _list(args) -> dict:
    start, end, _ = _resolve_window(args)
    scope_mode = getattr(args, "scope", None) or "mes"
    rows = _platform_orders(start, end) if scope_mode == "platform" else _orders(start, end)
    if args.status:
        rows = [r for r in rows if str(r.get("status") or "") == args.status]
    if args.dept:
        rows = [r for r in rows if str(r.get("resp_dept") or "") == args.dept]
    if args.source:
        rows = [r for r in rows if str(r.get("source") or "") == args.source]
    out = []
    for r in rows[: max(1, int(args.limit))]:
        item = {k: r.get(k) for k in (
            "rw_no", "source", "problem_desc", "resp_dept", "resp_person",
            "supplier_code", "owner_type", "d8_stage", "d8_due", "create_time",
            "measure", "plan_finish", "actual_finish", "status",
            "verify_result", "feedback_kb")}
        item["closed"] = _is_closed(r)
        out.append(item)
    return jac_cli.ok({
        "n": len(rows), "shown": len(out), "orders": out,
        "filters": {"status": args.status, "dept": args.dept,
                    "source": args.source},
        "caveats": CAVEATS,
    })


def _source(args) -> dict:
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)
    table: dict[str, dict] = {}
    for r in rows:
        src = str(r.get("source") or "—")
        dept = str(r.get("resp_dept") or "—")
        t = table.setdefault(src, {"source": src, "n": 0, "closed": 0,
                                   "by_dept": Counter()})
        t["n"] += 1
        t["closed"] += 1 if _is_closed(r) else 0
        t["by_dept"][dept] += 1
    out = []
    for t in table.values():
        t = dict(t)
        t["closure_rate"] = round(t["closed"] / t["n"], 4) if t["n"] else None
        t["by_dept"] = dict(t["by_dept"].most_common())
        out.append(t)
    out.sort(key=lambda x: (-x["n"], x["source"]))
    return jac_cli.ok({"window": label, "n_orders": len(rows),
                       "by_source": out, "caveats": CAVEATS})


def _cycle(args) -> dict:
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)
    out = []
    for r in rows:
        created = _d(str(r["create_time"])[:10]) if r.get("create_time") else None
        plan = _d(r.get("plan_finish"))
        actual = _d(r.get("actual_finish"))
        plan_days = (plan - created).days if created and plan else None
        actual_days = (actual - created).days if created and actual else None
        deviation = (actual_days - plan_days
                     if actual_days is not None and plan_days is not None else None)
        if not _is_closed(r):
            verdict = "open"
        elif deviation is None:
            verdict = "unknown"
        elif deviation < 0:
            verdict = "early"
        elif deviation == 0:
            verdict = "on_time"
        else:
            verdict = "late"
        out.append({"rw_no": r["rw_no"], "status": r.get("status"),
                    "closed": _is_closed(r), "create": str(created) if created else None,
                    "plan_finish": str(plan) if plan else None,
                    "actual_finish": str(actual) if actual else None,
                    "plan_days": plan_days, "actual_days": actual_days,
                    "deviation_days": deviation, "verdict": verdict})
    closed = [x for x in out if x["actual_days"] is not None]
    return jac_cli.ok({
        "window": label, "n_orders": len(out),
        "avg_actual_days": round(sum(x["actual_days"] for x in closed) / len(closed), 2)
        if closed else None,
        "verdicts": dict(Counter(x["verdict"] for x in out).most_common()),
        "orders": out,
        "note": "在办工单不参与 actual_days/deviation 统计",
        "caveats": CAVEATS,
    })


# --------------------------------------------------------------------------- #
# evidence
# --------------------------------------------------------------------------- #
def _parse_refs(text: str) -> dict:
    text = text or ""
    # 设备 uid 形如 区域/系统/设备；点号串（MQ-01/MQ-03/MQ-06）也会被
    # 斜杠正则命中，必须把含点号段的候选剔掉。
    uids = sorted({
        u for u in RE_EQ_UID.findall(text)
        if len(u.split("/")) >= 2
        and not any(RE_POINT.fullmatch(seg) for seg in u.split("/"))
    })
    devices = sorted(set(RE_DEVICE.findall(text)))
    return {
        "point_ids": sorted(set(RE_POINT.findall(text))),
        "station_codes": sorted(set(RE_STATION.findall(text))),
        "equipment_uids": uids,
        "device_codes": devices,
        "lots": sorted(set(RE_LOT.findall(text))),
        "operators": sorted(set(RE_OP.findall(text))),
        "qty": [int(x) for x in RE_QTY.findall(text)],
    }


def _family(text: str) -> str:
    for name, words in FAMILIES:
        if any(w in (text or "") for w in words):
            return name
    return "未分类"


def _evidence_one(r: dict) -> dict:
    refs = _parse_refs(str(r.get("problem_desc") or ""))
    created = _dt(r.get("create_time"))
    since = (created - timedelta(days=2)) if created else None
    until = (created + timedelta(days=7)) if created else None
    evidence = []

    # SPC 判异
    if refs["point_ids"] and created:
        marks = ",".join(["%s"] * len(refs["point_ids"]))
        rows = jac_db.query(
            "SELECT spc_id, point_id, rule_name, trigger_time, actual_value, "
            f"alarm_level FROM {T_SPC} WHERE point_id IN ({marks}) "
            "AND trigger_time BETWEEN %s AND %s",
            refs["point_ids"] + [since.strftime("%Y-%m-%d %H:%M:%S"),
                                 until.strftime("%Y-%m-%d %H:%M:%S")],
            limit=None)
        if rows:
            evidence.append({"source": "spc_event", "n": len(rows),
                             "detail": f"{len(rows)} 条判异，最近 "
                                       f"{rows[0].get('rule_name')}"})
    # 参数 NOK
    conds, params = [], []
    if refs["point_ids"]:
        conds.append("point_id IN (" + ",".join(["%s"] * len(refs["point_ids"])) + ")")
        params += refs["point_ids"]
    if refs["lots"]:
        conds.append("batch_no IN (" + ",".join(["%s"] * len(refs["lots"])) + ")")
        params += refs["lots"]
    if refs["operators"]:
        conds.append("operator_id IN (" + ",".join(["%s"] * len(refs["operators"])) + ")")
        params += refs["operators"]
    if conds and created:
        rows = jac_db.query(
            "SELECT COUNT(*) AS n, COUNT(DISTINCT point_id) AS points FROM " + T_PARAM +
            " WHERE status_code = 'NOK' AND (" + " OR ".join(conds) + ")"
            " AND ts BETWEEN %s AND %s",
            params + [since.strftime("%Y-%m-%d %H:%M:%S"),
                      until.strftime("%Y-%m-%d %H:%M:%S")], limit=1)
        if rows and int(rows[0].get("n") or 0):
            evidence.append({"source": "param_nok", "n": int(rows[0]["n"]),
                             "detail": f"{rows[0]['n']} 条参数 NOK"
                                       f"（{rows[0]['points']} 个点）"})
    # 缺陷事件（按工位 + 日期）
    if refs["station_codes"] and created:
        marks = ",".join(["%s"] * len(refs["station_codes"]))
        rows = jac_db.query(
            "SELECT COUNT(*) AS n FROM " + T_DEFECT +
            f" WHERE station_code IN ({marks}) AND DATE(detect_time) BETWEEN %s AND %s",
            refs["station_codes"] + [since.date().isoformat(),
                                     until.date().isoformat()], limit=1)
        if rows and int(rows[0].get("n") or 0):
            evidence.append({"source": "defect_event", "n": int(rows[0]["n"]),
                             "detail": f"{rows[0]['n']} 条同工位缺陷事件"})
    # IQC（批次或供应商）
    iqc_params, iqc_where = [], []
    if refs["lots"]:
        iqc_where.append("batch_no IN (" + ",".join(["%s"] * len(refs["lots"])) + ")")
        iqc_params += refs["lots"]
    if r.get("supplier_code"):
        iqc_where.append("supplier_code = %s")
        iqc_params.append(r["supplier_code"])
    if iqc_where:
        rows = jac_db.query(
            "SELECT COUNT(*) AS n, SUM(judge_result = '不合格') AS bad FROM " + T_IQC +
            " WHERE (" + " OR ".join(iqc_where) + ") AND inspect_date <= %s",
            iqc_params + [(created.date().isoformat() if created else "2099-12-31")],
            limit=1)
        if rows and int(rows[0].get("n") or 0):
            evidence.append({"source": "iqc", "n": int(rows[0]["n"]),
                             "bad": int(rows[0].get("bad") or 0),
                             "detail": f"IQC {rows[0]['n']} 项，"
                                       f"不合格 {int(rows[0].get('bad') or 0)} 项"})
    # 设备健康（按 uid 或 device_code）
    eq_want = refs["equipment_uids"] + refs["device_codes"]
    if eq_want and created:
        marks = ",".join(["%s"] * len(eq_want))
        rows = jac_db.query(
            "SELECT equipment_id, health_score, current_value, threshold_value, "
            "failure_window, root_cause_cat, snapshot_date FROM " + T_HEALTH +
            f" WHERE (equipment_id IN ({marks}) OR equipment_id LIKE %s) "
            "AND snapshot_date <= %s ORDER BY snapshot_date DESC",
            eq_want + [f"%{eq_want[0]}%", created.date().isoformat()], limit=5)
        if rows:
            last = rows[0]
            breach = (last.get("current_value") is not None
                      and last.get("threshold_value") is not None
                      and float(last["current_value"]) > float(last["threshold_value"]))
            evidence.append({"source": "equipment_health", "n": len(rows),
                             "detail": f"健康分 {last.get('health_score')}，"
                                       f"{last.get('degrade_metric')}，"
                                       f"越阈={breach}，{last.get('root_cause_cat')}"})
    refs_any = any(refs[k] for k in ("point_ids", "station_codes",
                                     "equipment_uids", "device_codes",
                                     "lots", "operators"))
    if evidence:
        verdict = "supported"
    elif refs_any:
        verdict = "no_evidence"
    else:
        verdict = "unparsed"
    return {
        "rw_no": r["rw_no"], "source": r.get("source"),
        "problem_desc": r.get("problem_desc"), "refs": refs,
        "n_evidence": len(evidence), "evidence": evidence,
        "verdict": verdict,
        "note": None if verdict != "unparsed"
                else "描述里没有点位/批次/设备/人员编号，无法自动找佐证",
    }


def _evidence(args) -> dict:
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)
    if args.rw:
        rows = [r for r in rows if str(r.get("rw_no")) == args.rw.strip().upper()]
        if not rows:
            return jac_cli.fail(f"工单 {args.rw!r} 不存在", kind="not_found")
    out = [_evidence_one(r) for r in rows]
    verdicts = Counter(x["verdict"] for x in out)
    return jac_cli.ok({
        "window": label, "n_orders": len(out),
        "counts": dict(verdicts.most_common()),
        "orders": out,
        "caveats": CAVEATS,
    })


def _recurrence(args) -> dict:
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[_family(str(r.get("problem_desc") or ""))].append(r)
    out = []
    for fam, rs in sorted(groups.items()):
        dates = sorted(_d(str(r["create_time"])[:10]) for r in rs
                       if r.get("create_time"))
        # 同族 3 天内的工单视为同一事件的多张单
        incidents = 0
        last = None
        for d in dates:
            if last is None or (d - last).days > 3:
                incidents += 1
            last = d
        out.append({
            "family": fam, "n_orders": len(rs),
            "n_incidents": incidents,
            "orders": [r["rw_no"] for r in rs],
            "same_incident_note": "同族 3 天内多张单按同一事件计",
        })
    out.sort(key=lambda x: (-x["n_orders"], x["family"]))
    return jac_cli.ok({
        "window": label, "n_orders": len(rows),
        "est_distinct_incidents": sum(x["n_incidents"] for x in out),
        "families": out,
        "caveats": CAVEATS,
    })


def _kb(args) -> dict:
    start, end, label = _resolve_window(args)
    rows = _orders(start, end)
    closed = [r for r in rows if _is_closed(r)]
    gaps = [r for r in closed if str(r.get("feedback_kb") or "").strip() != "是"]
    open_no_kb = [r for r in rows if not _is_closed(r)
                  and str(r.get("feedback_kb") or "").strip() != "是"]
    return jac_cli.ok({
        "window": label,
        "n_orders": len(rows), "n_closed": len(closed),
        "kb_yes": sum(1 for r in rows if str(r.get("feedback_kb") or "") == "是"),
        "kb_rate_all": round(sum(1 for r in rows
                                 if str(r.get("feedback_kb") or "") == "是")
                             / len(rows), 4) if rows else None,
        "kb_rate_closed": round((len(closed) - len(gaps)) / len(closed), 4)
        if closed else None,
        "gaps": [{"rw_no": r["rw_no"], "status": r.get("status"),
                  "feedback_kb": r.get("feedback_kb")} for r in gaps],
        "open_without_kb": [r["rw_no"] for r in open_no_kb],
        "note": "报回流率时必须同时说明分母：全部工单 / 已闭环工单",
        "caveats": CAVEATS,
    })


def _check(args) -> dict:
    problems = []
    rows = _orders()
    s = _summary_rows(rows)
    facts = {
        "n_orders": s["n_orders"], "n_closed": s["n_closed"],
        "n_open": s["n_open"], "closure_rate": s["closure_rate"],
        "kb_yes": s["kb_yes"], "kb_rate_all": s["kb_rate_all"],
        "kb_rate_closed": s["kb_rate_closed"],
        "core8": s["core8"],
    }
    if s["n_orders"] != 17:
        problems.append(f"整改工单 {s['n_orders']} ≠ 17")
    if s["n_closed"] != 14:
        problems.append(f"已闭环 {s['n_closed']} ≠ 14")
    if s["n_open"] != 3:
        problems.append(f"在办 {s['n_open']} ≠ 3")
    if s["kb_yes"] != 14:
        problems.append(f"KB 回流 {s['kb_yes']} ≠ 14")
    if s["core8"]["n_orders"] != 8:
        problems.append(f"核心 8 单数量 {s['core8']['n_orders']} ≠ 8")
    if s["core8"]["n_closed"] != 7:
        problems.append(f"核心 8 单闭环 {s['core8']['n_closed']} ≠ 7")
    if s["core8"]["actual_pct"] != 87.5:
        problems.append(f"AC-11 实测 {s['core8']['actual_pct']} ≠ 87.5")
    if s["core8"]["pass_flag"] != "未达标":
        problems.append(f"AC-11 应未达标，实际 {s['core8']['pass_flag']}")
    unknown_src = {str(r.get("source")) for r in rows} - set(KNOWN_SOURCES)
    if unknown_src:
        problems.append(f"未知来源 {sorted(unknown_src)}")
    unknown_dept = {str(r.get("resp_dept")) for r in rows} - set(KNOWN_DEPTS)
    if unknown_dept:
        problems.append(f"未知责任部门 {sorted(unknown_dept)}")
    return jac_cli.ok({
        "status": "ok" if not problems else "issues",
        "problems": problems,
        "facts": facts,
        "ac11_note": "AC-11 的分母是核心 8 单，不是全表 17 单；"
                     "全表闭环率 14/17=82.35% 另行报告",
        "n_problems": len(problems),
    })


_HANDLERS = {
    "summary": _summary, "list": _list, "source": _source, "cycle": _cycle,
    "evidence": _evidence, "recurrence": _recurrence, "kb": _kb, "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser("江淮涂装车间整改闭环（CAPA）分析", with_common=False)

    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    def window(p) -> None:
        p.add_argument("--start", help="YYYY-MM-DD")
        p.add_argument("--end", help="YYYY-MM-DD")

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("summary", parents=[common()], help="闭环率/KB/AC-11（默认入口）")
    p.set_defaults(days=0)
    p.add_argument("--source", choices=["mes", "platform", "all"], default="mes",
                   help="mes=MES历史17单(默认，AC-11口径); platform=平台运行期整改单; all=同时展示")
    window(p)

    p = sub.add_parser("list", parents=[common()], help="工单明细")
    p.set_defaults(days=0)
    p.add_argument("--status", choices=[STATUS_CLOSED, STATUS_OPEN])
    p.add_argument("--dept", choices=list(KNOWN_DEPTS))
    p.add_argument("--source", choices=list(KNOWN_SOURCES))
    p.add_argument("--scope", choices=["mes", "platform"], default="mes",
                   help="mes=MES历史工单(默认); platform=平台运行期整改单")
    window(p)

    p = sub.add_parser("source", parents=[common()], help="来源 × 责任部门")
    p.set_defaults(days=0)
    window(p)

    p = sub.add_parser("cycle", parents=[common()], help="计划工期 / 实际周期")
    p.set_defaults(days=0)
    window(p)

    p = sub.add_parser("evidence", parents=[common()], help="工单问题描述的数据佐证")
    p.set_defaults(days=0)
    p.add_argument("--rw", help="只看一张单，如 RW001")
    window(p)

    p = sub.add_parser("recurrence", parents=[common()], help="问题族与复发判定")
    p.set_defaults(days=0)
    window(p)

    p = sub.add_parser("kb", parents=[common()], help="知识库回流缺口")
    p.set_defaults(days=0)
    window(p)

    sub.add_parser("check", parents=[common()], help="口径自检 + AC-11 核对")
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
