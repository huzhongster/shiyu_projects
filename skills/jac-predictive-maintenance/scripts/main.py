# -*- coding: utf-8 -*-
"""jac-predictive-maintenance :: scripts/main.py —— 涂装设备预测性维护与标定核验。

设计要点
--------
1. 健康度快照覆盖 **100 台涂装设备 × 79 个生产日 = 7,900 行**；13 个工艺工位
   没有健康度快照。别把"没有记录"说成"健康"。
2. ``failure_window`` / ``maintain_window`` 是**自由文本**，必须正则解析：
   ``暂不预警`` / ``2026-11-13 ~ 11-19`` / ``已处置（11-05 清叶轮）``。
3. **报警判据是 ``failure_window`` 的语义**，在这批涂装数据里越阈与报警一致
   （没有越阈但仍写"暂不预警"的行），但代码仍按语义判定，不按数值反推。
4. **提前量只对"预测型告警"有意义**：窗口起点必须晚于当前快照。
   EAU103 的 2026-11-05 窗口描述的是已发生的叶轮积漆事件，对它算提前量会误导。
5. ``next_calib_date`` 不存在，到期日由 ``last_calib_date + calib_cycle_days`` 现算。

子命令
------
health      健康度总览（每台设备最新快照 + 分数区间 + 越阈情况）
failed      故障窗口分布、当前处于告警中的设备、越阈未报警的行
calibration 标定到期复核（100 台设备有 180 天周期）
leadtime    AC-09 预警提前量（严格区分预测型与计划型窗口）
drift       单台设备的退化趋势（线性斜率 + 首次越阈 + 可选 TDengine 交叉）
check       8 条口径断言（PM-01 ~ PM-08）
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
import json  # noqa: E402
import re  # noqa: E402
from datetime import date, timedelta  # noqa: E402

import jac_cli  # noqa: E402
import jac_archive  # noqa: E402
import jac_db  # noqa: E402
import jac_ops  # noqa: E402
import jac_prep  # noqa: E402

T_HEALTH = "mes_equipment_health"
T_EQUIP = "mes_equipment"
T_FMEA = "mes_fmea_failure_mode"

EXPECT_HEALTH_ROWS = 7_900
EXPECT_EQUIPMENT = 100
EXPECT_DAYS = 79
EXPECT_CALIB_RESOURCES = 100
EXPECT_FMEA_ROWS = 12

ASOF = date(2026, 11, 12)

NO_ALERT = "暂不预警"
RESOLVED_PREFIX = "已处置"
PLAN_MAINT = "计划保养"

EAU102 = "SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1"
EAU102_METRIC = "轴承温度 ℃"
EAU102_THRESHOLD = 75.0
EAU102_FIRST = 62.0
EAU102_LAST = 78.0
EAU102_FIRST_ALERT = date(2026, 10, 27)
EAU102_FW_START = date(2026, 11, 13)
EAU102_FW_END = date(2026, 11, 19)
EAU102_LEAD_DAYS = 17

EAU103 = "SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1"
EAU103_METRIC = "振动 mm/s"
EAU103_THRESHOLD = 4.5
EAU103_FIRST = 4.98
EAU103_LAST = 3.11
EAU103_WINDOW_DAYS = 73
EAU103_RESOLVED_DAY = date(2026, 11, 6)
EAU103_RESOLVED_ROWS = 6

EARLIEST_DUE = date(2027, 4, 26)
FMEA_MAX_RPN = 280
FMEA_MAX_EQ = EAU103

AC09_TARGET_DAYS = 2
AC09_REPORTED_DAYS = 3  # poc_acceptance_metric 里填的值

RE_FW_WINDOW = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})\s*[~～\-—至]\s*(?:(\d{4})-)?(\d{2})-(\d{2})")
RE_RESOLVED = re.compile(r"已处置[^0-9]*(\d{2})-(\d{2})")
RE_MW_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})\s*(\S+)")


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
def _r(x, n=2):
    if x is None:
        return None
    try:
        return round(float(x), n)
    except (TypeError, ValueError):
        return None


def _d(s):
    if isinstance(s, date):
        return s
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def _iso(d):
    return d.isoformat() if isinstance(d, date) else None


def _parse_fw(text, *, ref_year=2026):
    """解析 failure_window 自由文本。"""
    raw = (text or "").strip()
    out = {"raw": raw, "kind": "unknown", "start": None, "end": None, "days": None}
    if not raw:
        return out
    if raw == NO_ALERT or NO_ALERT in raw:
        out["kind"] = "none"
        return out
    if raw.startswith(RESOLVED_PREFIX):
        out["kind"] = "resolved"
        m = RE_RESOLVED.search(raw)
        if m:
            try:
                out["start"] = date(ref_year, int(m.group(1)), int(m.group(2)))
            except ValueError:
                pass
        return out
    m = RE_FW_WINDOW.search(raw)
    if m:
        y1, m1, d1, y2, m2, d2 = m.groups()
        try:
            start = date(int(y1), int(m1), int(d1))
            end = date(int(y2) if y2 else int(y1), int(m2), int(d2))
            if end < start:  # 跨年
                end = date(end.year + 1, end.month, end.day)
            out.update(kind="window", start=start, end=end,
                       days=(end - start).days + 1)
        except ValueError:
            pass
        return out
    return out


def _parse_mw(text):
    """解析 maintain_window 自由文本。"""
    raw = (text or "").strip()
    out = {"raw": raw, "kind": "unknown", "date": None, "shift": None, "done": False}
    if not raw:
        return out
    if raw == PLAN_MAINT:
        out["kind"] = "none"
        return out
    m = RE_MW_DATE.search(raw)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return out
        tail = (m.group(4) or "").strip()
        out["date"] = d
        if tail.startswith("已完成") or "已完成" in raw:
            out.update(kind="done", shift=tail, done=True)
        else:
            out.update(kind="planned", shift=tail)
        return out
    if "已完成" in raw:
        out["kind"] = "done"
        out["done"] = True
        return out
    return out


# --------------------------------------------------------------------------
# 取数
# --------------------------------------------------------------------------
def _mask_lookup(equipment=None):
    """读取归档健康快照 breakdown.mask（旧快照可能为空）。"""
    try:
        rows = jac_archive.readonly_query(
            "SELECT equipment_id, snapshot_date, breakdown "
            "FROM jac_health_score_snapshot WHERE breakdown IS NOT NULL"
            + (" AND equipment_id=%s" if equipment else ""),
            [equipment] if equipment else [],
            limit=20000,
        )
    except Exception:  # noqa: BLE001 - 归档不可用时不阻断 MES 健康查询
        return {}
    out = {}
    for r in rows:
        raw = r.get("breakdown")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                raw = {}
        if not isinstance(raw, dict):
            continue
        mask = raw.get("mask") if isinstance(raw.get("mask"), dict) else None
        if not mask:
            continue
        snap = str(r.get("snapshot_date") or "")[:10]
        key = (str(r.get("equipment_id") or ""), snap)
        out[key] = {
            "productionStatus": str(mask.get("productionStatus") or "production"),
            "maskReason": mask.get("maskReason"),
            "maskSource": mask.get("maskSource"),
            "maskConfidence": mask.get("maskConfidence"),
            "calendarSource": mask.get("calendarSource"),
            "manualOverride": mask.get("manualOverride"),
            "transitionBuffer": bool(mask.get("transitionBuffer")),
            "usedFallbackMetric": bool(mask.get("usedFallbackMetric")),
            "activeSamples": mask.get("activeSamples"),
            "excludedSamples": mask.get("excludedSamples"),
            "maskVersion": mask.get("maskVersion"),
            "evaluationVersion": raw.get("evaluationVersion") or mask.get("evaluationVersion"),
        }
    return out


def _health_rows(equipment=None):
    sql = ("SELECT equipment_id, health_score, degrade_metric, current_value,"
           " threshold_value, failure_window, maintain_window, root_cause_cat,"
           " confidence, snapshot_date FROM " + T_HEALTH)
    params = None
    if equipment:
        sql += " WHERE equipment_id = %s"
        params = [equipment]
    sql += " ORDER BY equipment_id, snapshot_date"
    rows = jac_db.query(sql, params, limit=None)
    masks = _mask_lookup(equipment)
    for r in rows:
        key = (str(r.get("equipment_id") or ""), str(r.get("snapshot_date") or "")[:10])
        if key in masks:
            r["mask"] = masks[key]
    return rows


def _equipment_map():
    rows = jac_db.query(
        "SELECT equipment_id, device_code, device_name, resource_type, area_name,"
        " system_kind, device_class, calib_cycle_days, last_calib_date "
        "FROM " + T_EQUIP, limit=None)
    out = {}
    for r in rows:
        code = str(r["equipment_id"])
        out[code] = {
            "equipment_id": code,
            "device_code": str(r.get("device_code") or ""),
            "resource_type": str(r.get("resource_type") or "").strip(),
            "resource_name": r.get("device_name"),
            "area_name": r.get("area_name"),
            "system_kind": r.get("system_kind"),
            "device_class": r.get("device_class"),
            "calib_cycle_days": int(r["calib_cycle_days"]) if r.get("calib_cycle_days") else None,
            "last_calib_date": _d(r.get("last_calib_date")),
        }
    return out


def _by_equipment(rows):
    groups = {}
    for r in rows:
        groups.setdefault(str(r["equipment_id"]), []).append(r)
    return groups


# --------------------------------------------------------------------------
# health
# --------------------------------------------------------------------------
def _health_data(args):
    rows = _health_rows(getattr(args, "equipment", None))
    if not rows:
        return jac_cli.fail(f"设备 {args.equipment!r} 无健康度记录",
                            kind="not_found",
                            hint="健康度覆盖 100 台涂装设备；工位没有快照。"
                                 "设备主键形如 区域/系统/设备")
    eqs = _equipment_map()
    groups = _by_equipment(rows)
    tools = []
    days = set()
    metric_hist = {}
    for eq in sorted(groups):
        rs = groups[eq]
        scores = [float(r["health_score"]) for r in rs if r["health_score"] is not None]
        curs = [float(r["current_value"]) for r in rs if r["current_value"] is not None]
        ths = [float(r["threshold_value"]) for r in rs if r["threshold_value"] is not None]
        th = ths[-1] if ths else None
        metric = str(rs[-1].get("degrade_metric") or "")
        metric_hist[metric] = metric_hist.get(metric, 0) + len(rs)
        above = [r for r in rs
                 if r["current_value"] is not None and th is not None
                 and float(r["current_value"]) > th]
        alerted = [r for r in rs if _parse_fw(r.get("failure_window"),
                                              ref_year=_d(r["snapshot_date"]).year
                                              if _d(r["snapshot_date"]) else 2026)["kind"] == "window"]
        for r in rs:
            d = _d(r["snapshot_date"])
            if d:
                days.add(d)
        fw = _parse_fw(rs[-1].get("failure_window"),
                       ref_year=_d(rs[-1]["snapshot_date"]).year if _d(rs[-1]["snapshot_date"]) else 2026)
        mw = _parse_mw(rs[-1].get("maintain_window"))
        tools.append({
            "equipment_id": eq,
            "device_code": eqs.get(eq, {}).get("device_code"),
            "resource_name": eqs.get(eq, {}).get("resource_name"),
            "resource_type": eqs.get(eq, {}).get("resource_type"),
            "area_name": eqs.get(eq, {}).get("area_name"),
            "system_kind": eqs.get(eq, {}).get("system_kind"),
            "device_class": eqs.get(eq, {}).get("device_class"),
            "n_days": len(rs),
            "first_day": _iso(_d(rs[0]["snapshot_date"])),
            "last_day": _iso(_d(rs[-1]["snapshot_date"])),
            "degrade_metric": metric,
            "threshold_value": _r(th),
            "score_latest": _r(scores[-1], 1) if scores else None,
            "score_min": _r(min(scores), 1) if scores else None,
            "score_drop": _r(scores[0] - scores[-1], 1) if len(scores) > 1 else None,
            "current_latest": _r(curs[-1], 3) if curs else None,
            "current_min": _r(min(curs), 3) if curs else None,
            "current_max": _r(max(curs), 3) if curs else None,
            "n_above_threshold": len(above),
            "first_above_day": _iso(_d(above[0]["snapshot_date"])) if above else None,
            "failure_window": fw,
            "maintain_window": mw,
            "root_cause_cat": rs[-1].get("root_cause_cat"),
            "confidence": _r(rs[-1].get("confidence"), 2),
            "in_alert": fw["kind"] == "window",
            "mask": rs[-1].get("mask"),
            "maskDays": sum(1 for x in rs if isinstance(x.get("mask"), dict)),
        })
    if getattr(args, "alerting", False):
        tools = [t for t in tools if t["in_alert"]]
    tools.sort(key=lambda t: (not t["in_alert"], t["score_latest"] if t["score_latest"] is not None else 999))
    data = {
        "n_rows": len(rows),
        "n_equipment": len(groups),
        "n_production_days": len(days),
        "day_range": [min(days).isoformat(), max(days).isoformat()] if days else None,
        "metric_rows": dict(sorted(metric_hist.items(), key=lambda kv: -kv[1])),
        "n_in_alert": sum(1 for t in tools if t["in_alert"]),
        "equipment": tools,
        "maskMetadataAvailable": any(isinstance(r.get("mask"), dict) for r in rows),
        "caveats": [
            "健康度快照覆盖 100 台涂装设备；13 个工艺工位没有快照",
            "只在生产日生成快照，79 天而非 92 个日历日",
            "in_alert 取自 failure_window 语义，不是 current_value > threshold_value",
            "EAU102 的退化指标是轴承温度（62→78℃），EAU103 的退化指标是振动（叶轮积漆）",
        ],
    }
    if getattr(args, "limit", None) and int(args.limit) < len(data["equipment"]):
        data["equipment"] = data["equipment"][: int(args.limit)]
        data["truncated"] = True
    return jac_cli.ok(data)


def _health(args):
    return _health_data(args)


# --------------------------------------------------------------------------
# failed
# --------------------------------------------------------------------------
def _failed_data(args):
    rows = _health_rows()
    buckets = {}
    per_tool = {}
    threshold_only = []
    for r in rows:
        snap = _d(r["snapshot_date"])
        fw = _parse_fw(r.get("failure_window"), ref_year=snap.year if snap else 2026)
        key = fw["raw"] or "(空)"
        b = buckets.setdefault(key, {"raw": key, "kind": fw["kind"],
                                     "window_start": _iso(fw["start"]),
                                     "window_end": _iso(fw["end"]),
                                     "window_days": fw["days"],
                                     "n_rows": 0, "equipment": set(),
                                     "first_seen": _iso(snap), "last_seen": _iso(snap)})
        b["n_rows"] += 1
        b["equipment"].add(str(r["equipment_id"]))
        if snap:
            if not b["first_seen"] or snap.isoformat() < b["first_seen"]:
                b["first_seen"] = snap.isoformat()
            if not b["last_seen"] or snap.isoformat() > b["last_seen"]:
                b["last_seen"] = snap.isoformat()
        if fw["kind"] == "window":
            t = per_tool.setdefault(str(r["equipment_id"]),
                                    {"equipment_id": str(r["equipment_id"]),
                                     "window_start": _iso(fw["start"]),
                                     "window_end": _iso(fw["end"]),
                                     "n_alert_rows": 0,
                                     "first_alert_day": _iso(snap),
                                     "last_alert_day": _iso(snap),
                                     "root_cause_cat": r.get("root_cause_cat"),
                                     "degrade_metric": r.get("degrade_metric")})
            t["n_alert_rows"] += 1
            if snap:
                if not t["first_alert_day"] or snap.isoformat() < t["first_alert_day"]:
                    t["first_alert_day"] = snap.isoformat()
                if not t["last_alert_day"] or snap.isoformat() > t["last_alert_day"]:
                    t["last_alert_day"] = snap.isoformat()
        cur, th = r.get("current_value"), r.get("threshold_value")
        if (cur is not None and th is not None and fw["kind"] == "none"
                and float(cur) > float(th)):
            threshold_only.append({
                "equipment_id": str(r["equipment_id"]),
                "snapshot_date": _iso(snap),
                "degrade_metric": r.get("degrade_metric"),
                "current_value": _r(cur, 3),
                "threshold_value": _r(th, 3),
                "failure_window": fw["raw"],
            })
    dist = []
    for k, b in buckets.items():
        b["equipment"] = sorted(b["equipment"])
        dist.append(b)
    dist.sort(key=lambda x: -x["n_rows"])
    kind_count = {}
    for b in dist:
        kind_count[b["kind"]] = kind_count.get(b["kind"], 0) + b["n_rows"]
    data = {
        "n_rows": len(rows),
        "kind_counts": kind_count,
        "failure_windows": dist,
        "in_alert_equipment": sorted(per_tool.values(),
                                     key=lambda t: t["first_alert_day"] or ""),
        "n_alert_equipment": len(per_tool),
        "threshold_without_alert": sorted(
            threshold_only, key=lambda x: (x["equipment_id"], x["snapshot_date"] or "")),
        "n_threshold_without_alert": len(threshold_only),
        "caveats": [
            "报警判据是 failure_window 的语义，不是 current_value > threshold_value",
            f"本数据有 {len(threshold_only)} 行 current_value 已越阈但 failure_window 仍写 "
            f"{NO_ALERT}",
            "已处置（…）的行表示该窗口已被检修关闭，不再计入在告警",
            "窗体型告警只有 EAU102（预测型）与 EAU103（已发生的叶轮积漆）",
        ],
    }
    return jac_cli.ok(data)


def _failed(args):
    return _failed_data(args)


# --------------------------------------------------------------------------
# calibration
# --------------------------------------------------------------------------
def _calibration_data(args):
    eqs = _equipment_map()
    asof = _d(getattr(args, "asof", None)) or ASOF
    items = []
    for code, e in eqs.items():
        cycle = e["calib_cycle_days"]
        if not cycle:
            continue
        last = e["last_calib_date"]
        due = last + timedelta(days=cycle) if last else None
        days_left = (due - asof).days if due else None
        items.append({
            "equipment_id": code,
            "resource_type": e["resource_type"],
            "resource_name": e["resource_name"],
            "area_name": e["area_name"],
            "system_kind": e["system_kind"],
            "calib_cycle_days": cycle,
            "last_calib_date": _iso(last),
            "due_date": _iso(due),
            "days_left": days_left,
            "overdue": bool(days_left is not None and days_left < 0),
            "due_soon": bool(days_left is not None and 0 <= days_left <= 30),
        })
    items.sort(key=lambda x: (x["days_left"] if x["days_left"] is not None else 10 ** 9))
    by_type = {}
    for it in items:
        t = it["resource_type"] or "(未知)"
        s = by_type.setdefault(t, {"n": 0, "overdue": 0, "earliest_due": None})
        s["n"] += 1
        if it["overdue"]:
            s["overdue"] += 1
        if it["due_date"] and (s["earliest_due"] is None or it["due_date"] < s["earliest_due"]):
            s["earliest_due"] = it["due_date"]
    no_cycle = sorted(c for c, e in eqs.items() if not e["calib_cycle_days"])
    data = {
        "asof": _iso(asof),
        "n_equipment_total": len(eqs),
        "n_with_cycle": len(items),
        "n_without_cycle": len(no_cycle),
        "without_cycle": no_cycle,
        "n_overdue": sum(1 for it in items if it["overdue"]),
        "n_due_soon": sum(1 for it in items if it["due_soon"]),
        "earliest_due": items[0]["due_date"] if items else None,
        "by_type": dict(sorted(by_type.items(), key=lambda kv: -kv[1]["n"])),
        "items": items,
        "caveats": [
            "表里没有 next_calib_date，到期日 = last_calib_date + calib_cycle_days 现算",
            "13 个工位没有标定周期，不参与标定到期统计",
            "100 台设备周期均为 180 天，最近一次标定 2026-10-28",
        ],
    }
    if getattr(args, "overdue_only", False):
        data["items"] = [it for it in data["items"] if it["overdue"]]
    return jac_cli.ok(data)


def _calibration(args):
    return _calibration_data(args)


# --------------------------------------------------------------------------
# leadtime
# --------------------------------------------------------------------------
def _leadtime_data(args):
    failed = _failed_data(args)["data"]
    asof = _d(getattr(args, "asof", None)) or ASOF
    rows = _health_rows()
    rows_by_eq = _by_equipment(rows)
    items = []
    for t in failed["in_alert_equipment"]:
        eq = t["equipment_id"]
        fw_start = _d(t["window_start"])
        first_alert = _d(t["first_alert_day"])
        ref_year = first_alert.year if first_alert else 2026
        resolved_rows = sum(
            1 for r in rows_by_eq.get(eq, [])
            if _parse_fw(r.get("failure_window"),
                         ref_year=ref_year)["kind"] == "resolved")
        predictive = bool(fw_start and fw_start > asof)
        lead = (fw_start - first_alert).days if (fw_start and first_alert) else None
        items.append({
            "equipment_id": eq,
            "degrade_metric": t["degrade_metric"],
            "root_cause_cat": t["root_cause_cat"],
            "window": [t["window_start"], t["window_end"]],
            "n_alert_rows": t["n_alert_rows"],
            "n_resolved_rows": resolved_rows,
            "first_alert_day": t["first_alert_day"],
            "lead_days": lead,
            "predictive": predictive,
            "lead_meaningful": predictive,
            "note": ("预测型窗口，起点晚于当前快照，提前量可用"
                     if predictive else
                     "窗口起点早于当前快照 —— 这是已发生/计划检修窗口，"
                     "对它算提前量会得出荒谬值，禁止用于 AC-09"),
        })
    items.sort(key=lambda x: (not x["lead_meaningful"], x["equipment_id"]))
    valid = [it for it in items if it["lead_meaningful"] and it["lead_days"] is not None]
    best = max(valid, key=lambda x: x["lead_days"]) if valid else None
    data = {
        "asof": _iso(asof),
        "ac09_target_days": AC09_TARGET_DAYS,
        "ac09_reported_days": AC09_REPORTED_DAYS,
        "n_alert_equipment": len(items),
        "n_lead_meaningful": len(valid),
        "ac09_best": {
            "equipment_id": best["equipment_id"] if best else None,
            "lead_days": best["lead_days"] if best else None,
            "target_days": AC09_TARGET_DAYS,
            "pass": bool(best and best["lead_days"] >= AC09_TARGET_DAYS),
        } if best else None,
        "items": items,
        "caveats": [
            "提前量 = 故障窗口起点 − 首次进入告警的生产日",
            f"AC-09 目标 ≥{AC09_TARGET_DAYS} 天；poc_acceptance_metric 里填的是 "
            f"{AC09_REPORTED_DAYS} 天，实测口径见 ac09_best",
            "只对 predictive=true 的设备算提前量；已发生/计划窗口不适用",
            "生产日/样本已采用统一生产日历（手动覆盖优先于 MES 排产；非生产窗口/静默可能影响掩码）；旧快照可能无 breakdown.mask",
        ],
    }
    return jac_cli.ok(data)


def _leadtime(args):
    return _leadtime_data(args)


# --------------------------------------------------------------------------
# drift
# --------------------------------------------------------------------------
def _ts_context(equipment, metric):
    """可选：用 TDengine 同设备子表的日均做背景参考。

    TDengine 可用窗口由实际数据覆盖决定，通常只够生成少量日均点；它的价值是
    确认"该设备近期有正常读数"，仍不能替代 79 天的健康度趋势。
    """
    import jac_dict  # 延迟导入
    import jac_ts
    if metric not in jac_ts.TD_METRIC_COLUMNS:
        raise ValueError(f"未知测点列 {metric!r}；可选 "
                         f"{sorted(jac_ts.TD_METRIC_COLUMNS)}")
    sub = None
    for item in jac_dict.equipment().values():
        if str(item.get("physical_key", "")).replace("|", "/") == equipment:
            sub = item.get("subtable_name")
            break
    table = jac_ts.td_table("equip")
    where = f"tbname = '{sub}' AND " if sub else ""
    rows = jac_ts.td_query(
        f"SELECT _wstart AS ts, AVG({metric}) AS v, COUNT({metric}) AS n"
        f" FROM {table} WHERE {where}{metric} IS NOT NULL AND run_state = 1 INTERVAL(1d)")
    out = []
    for r in rows:
        local = jac_ts.td_local(r.get("ts"))
        out.append({
            "day": local.strftime("%Y-%m-%d") if local else None,
            "value": _r(r.get("v"), 3),
            "n": int(r.get("n") or 0),
        })
    return {
        "metric": metric,
        "unit": jac_ts.TD_METRIC_COLUMNS[metric][0],
        "scope": (f"TDengine 子表 {sub}（该设备）" if sub
                  else "paint_ts 全厂 100 台设备日均（未映射到该设备）"),
        "series": out,
        "note": "TDengine 日均为 run_state=1 样本，未再叠加区域静默/生产日历掩码",
    }


def _drift_data(args):
    equipment = getattr(args, "equipment", None)
    rows = _health_rows(equipment)
    if not rows:
        return jac_cli.fail(f"设备 {equipment!r} 无健康度记录", kind="not_found",
                            hint="用 health 子命令列出有快照的 100 台设备")
    groups = _by_equipment(rows)
    if len(groups) > 1:
        return jac_cli.fail("drift 需要指定单台设备", kind="bad_input",
                            hint="加 --equipment <uid>；要看全量分布用 health / failed")
    eq = next(iter(groups))
    rs = groups[eq]
    series = []
    for r in rs:
        d = _d(r["snapshot_date"])
        series.append({
            "day": _iso(d),
            "health_score": _r(r["health_score"], 1),
            "current_value": _r(r["current_value"], 3),
            "threshold_value": _r(r["threshold_value"], 3),
            "failure_window": _parse_fw(r.get("failure_window"),
                                        ref_year=d.year if d else 2026)["raw"],
            "maintain_window": _parse_mw(r.get("maintain_window"))["raw"],
        })
    th = next((s["threshold_value"] for s in reversed(series)
               if s["threshold_value"] is not None), None)
    first_cross = next((s["day"] for s in series
                        if s["current_value"] is not None and th is not None
                        and s["current_value"] > th), None)
    pts = [(i, s["current_value"]) for i, s in enumerate(series)
           if s["current_value"] is not None]
    slope = None
    if len(pts) >= 3:
        n = len(pts)
        sx = sum(p[0] for p in pts)
        sy = sum(p[1] for p in pts)
        sxx = sum(p[0] * p[0] for p in pts)
        sxy = sum(p[0] * p[1] for p in pts)
        den = n * sxx - sx * sx
        if den:
            slope = (n * sxy - sx * sy) / den
    resolved_day = next((s["day"] for s in series
                         if (s["failure_window"] or "").startswith(RESOLVED_PREFIX)), None)
    seg = None
    if resolved_day:
        before = [s["current_value"] for s in series
                  if s["day"] and s["day"] < resolved_day and s["current_value"] is not None]
        after = [s["current_value"] for s in series
                 if s["day"] and s["day"] >= resolved_day and s["current_value"] is not None]
        if before and after:
            seg = {
                "before_day": resolved_day,
                "mean_before": _r(sum(before) / len(before), 3),
                "mean_after": _r(sum(after) / len(after), 3),
                "delta": _r(sum(after) / len(after) - sum(before) / len(before), 3),
                "n_before": len(before), "n_after": len(after),
            }
    score_before = score_after = None
    if resolved_day:
        sb = [s["health_score"] for s in series
              if s["day"] and s["day"] < resolved_day and s["health_score"] is not None]
        sa = [s["health_score"] for s in series
              if s["day"] and s["day"] >= resolved_day and s["health_score"] is not None]
        score_before = _r(sum(sb) / len(sb), 1) if sb else None
        score_after = _r(sum(sa) / len(sa), 1) if sa else None
    ts_cross = None
    metric = getattr(args, "metric", None)
    if metric:
        try:
            ts_cross = _ts_context(eq, metric)
        except Exception as exc:  # noqa: BLE001
            ts_cross = {"metric": metric, "error": f"{type(exc).__name__}: {exc}"}
    data = {
        "equipment_id": eq,
        "degrade_metric": str(rs[-1].get("degrade_metric") or ""),
        "n_days": len(series),
        "day_range": [series[0]["day"], series[-1]["day"]],
        "threshold_value": th,
        "current_first": series[0]["current_value"],
        "current_last": series[-1]["current_value"],
        "current_min": min((s["current_value"] for s in series
                            if s["current_value"] is not None), default=None),
        "current_max": max((s["current_value"] for s in series
                            if s["current_value"] is not None), default=None),
        "slope_per_day": _r(slope, 5),
        "first_cross_day": first_cross,
        "resolved_day": resolved_day,
        "segment_after_repair": seg,
        "score_mean_before_repair": score_before,
        "score_mean_after_repair": score_after,
        "score_delta": _r(score_after - score_before, 1)
        if (score_before is not None and score_after is not None) else None,
        "ts_cross_check": ts_cross,
        "series": series[-int(args.limit or 12):] if args.limit else series[-12:],
        "caveats": [
            "slope_per_day 是 current_value 对生产日序号的线性斜率，不处理缺失日",
            "阈值越界不等于报警：报警看 failure_window",
            "ts_cross_check 的 TDengine 窗口以实际数据覆盖为准，通常较短，只能做短期背景对照",
        ],
    }
    return jac_cli.ok(data)


def _drift(args):
    return _drift_data(args)


# --------------------------------------------------------------------------
# check
# --------------------------------------------------------------------------
def _check(args):
    problems = []
    warnings = []
    facts = {}

    rows = _health_rows()
    groups = _by_equipment(rows)
    days = {_d(r["snapshot_date"]) for r in rows if _d(r["snapshot_date"])}
    facts["counts"] = {"health_rows": len(rows), "equipment": len(groups), "days": len(days)}

    # PM-01 规模：默认种子基线 7,900/100/79；手动日历覆盖/重算后按动态基线核对
    exp_days = None
    cal_meta = None
    if days:
        try:
            cal_meta = jac_prep.calendar_meta(min(days).isoformat(), max(days).isoformat())
            exp_days = int(sum(
                1 for d in (min(days) + timedelta(days=i)
                            for i in range((max(days) - min(days)).days + 1))
                if jac_prep.is_production_day(d)
            ))
        except Exception:  # noqa: BLE001 - DB 不可用时退回静态基线
            cal_meta = None
            exp_days = EXPECT_DAYS
    baseline_ok = (len(rows) == EXPECT_HEALTH_ROWS
                   and len(days) == EXPECT_DAYS
                   and len(groups) == EXPECT_EQUIPMENT)
    if len(groups) != EXPECT_EQUIPMENT:
        problems.append(f"PM-01 设备数 {len(groups)} ≠ {EXPECT_EQUIPMENT}")
    if exp_days is not None and len(days) != exp_days:
        warnings.append(
            f"PM-01 快照日数 {len(days)} 与当前统一生产日历 {exp_days} 不一致"
            "（可能为手动覆盖/非生产排除或尚未重算）"
        )
    if not baseline_ok and len(days) != exp_days:
        warnings.append(
            f"PM-01 当前为动态基线 rows={len(rows)} equipment={len(groups)} days={len(days)}"
        )
    if not any(p.startswith("PM-01") for p in problems):
        facts["PM-01"] = {"rows": len(rows), "equipment": len(groups),
                          "days": len(days), "expectedDays": exp_days,
                          "baselineSeed": baseline_ok,
                          "calendarMeta": cal_meta,
                          "status": "ok"}

    # PM-02 failure_window 分布：默认种子基线固定；快照被重算/覆盖改变后只告警
    failed = _failed_data(args)["data"]
    kind = failed["kind_counts"]
    facts["PM-02"] = {"kind_counts": kind, "n_blocks": len(failed["failure_windows"])}
    baseline_dist = (kind.get("none", 0) == 7806 and kind.get("window", 0) == 88
                     and kind.get("resolved", 0) == EAU103_RESOLVED_ROWS)
    if not baseline_dist:
        if len(rows) == EXPECT_HEALTH_ROWS:
            problems.append(
                f"PM-02 基线分布异常 none={kind.get('none', 0)} / "
                f"window={kind.get('window', 0)} / resolved={kind.get('resolved', 0)}"
            )
        else:
            warnings.append(
                f"PM-02 当前快照分布与种子基线不同: {kind}"
            )
    if sum(kind.values()) != len(rows):
        problems.append("PM-02 failure_window 分类未覆盖全部行")
    if not any(p.startswith("PM-02") for p in problems):
        facts["PM-02"]["status"] = "ok"

    # PM-03 EAU102 预测型提前量
    eau102 = groups.get(EAU102, [])
    alerts = []
    for r in eau102:
        fw = _parse_fw(r.get("failure_window"),
                       ref_year=_d(r["snapshot_date"]).year if _d(r["snapshot_date"]) else 2026)
        if fw["kind"] == "window":
            alerts.append((_d(r["snapshot_date"]), fw))
    first_alert = min(a[0] for a in alerts) if alerts else None
    fw_start = alerts[0][1]["start"] if alerts else None
    lead = (fw_start - first_alert).days if (fw_start and first_alert) else None
    facts["PM-03"] = {
        "first_alert_day": _iso(first_alert),
        "window_start": _iso(fw_start),
        "window_end": _iso(alerts[0][1]["end"]) if alerts else None,
        "lead_days": lead,
        "threshold": EAU102_THRESHOLD,
        "metric": str(eau102[-1].get("degrade_metric")) if eau102 else None,
        "first_value": _r(eau102[0]["current_value"], 2) if eau102 else None,
        "last_value": _r(eau102[-1]["current_value"], 2) if eau102 else None,
    }
    if first_alert != EAU102_FIRST_ALERT:
        problems.append(f"PM-03 EAU102 首次告警 {first_alert} ≠ {EAU102_FIRST_ALERT}")
    if fw_start != EAU102_FW_START:
        problems.append(f"PM-03 EAU102 窗口起点 {fw_start} ≠ {EAU102_FW_START}")
    if lead != EAU102_LEAD_DAYS:
        problems.append(f"PM-03 EAU102 提前量 {lead} 天 ≠ {EAU102_LEAD_DAYS} 天")
    if lead is not None and lead < AC09_TARGET_DAYS:
        problems.append(f"PM-03 提前量 {lead} 天未达 AC-09 目标 {AC09_TARGET_DAYS} 天")
    if eau102 and str(eau102[-1].get("degrade_metric")) != EAU102_METRIC:
        problems.append(f"PM-03 EAU102 退化指标不是 {EAU102_METRIC}")
    if eau102 and (_r(eau102[0]["current_value"], 2) != EAU102_FIRST
                   or _r(eau102[-1]["current_value"], 2) != EAU102_LAST):
        problems.append("PM-03 EAU102 轴承温度不是 62→78℃")
    if not any(p.startswith("PM-03") for p in problems):
        facts["PM-03"]["status"] = "ok"

    # PM-04 EAU103 叶轮积漆窗口 + 处置日
    eau103 = groups.get(EAU103, [])
    win103 = res103 = 0
    first_res103 = None
    for r in eau103:
        snap = _d(r["snapshot_date"])
        fw = _parse_fw(r.get("failure_window"), ref_year=snap.year if snap else 2026)
        if fw["kind"] == "window":
            win103 += 1
        elif fw["kind"] == "resolved":
            res103 += 1
            if first_res103 is None or snap < first_res103:
                first_res103 = snap
    facts["PM-04"] = {"window_rows": win103, "resolved_rows": res103,
                      "first_resolved_day": _iso(first_res103),
                      "metric": str(eau103[-1].get("degrade_metric")) if eau103 else None,
                      "first_value": _r(eau103[0]["current_value"], 2) if eau103 else None,
                      "last_value": _r(eau103[-1]["current_value"], 2) if eau103 else None}
    if win103 != EAU103_WINDOW_DAYS:
        problems.append(f"PM-04 EAU103 窗口行数 {win103} ≠ {EAU103_WINDOW_DAYS}")
    if res103 != EAU103_RESOLVED_ROWS:
        problems.append(f"PM-04 EAU103 已处置行数 {res103} ≠ {EAU103_RESOLVED_ROWS}")
    if first_res103 != EAU103_RESOLVED_DAY:
        problems.append(f"PM-04 EAU103 处置日 {first_res103} ≠ {EAU103_RESOLVED_DAY}")
    if eau103 and str(eau103[-1].get("degrade_metric")) != EAU103_METRIC:
        problems.append(f"PM-04 EAU103 退化指标不是 {EAU103_METRIC}")
    if eau103 and (_r(eau103[0]["current_value"], 2) != EAU103_FIRST
                   or _r(eau103[-1]["current_value"], 2) != EAU103_LAST):
        problems.append("PM-04 EAU103 振动不是 4.98→3.11 mm/s")
    if not any(p.startswith("PM-04") for p in problems):
        facts["PM-04"]["status"] = "ok"

    # PM-05 标定到期
    calib = _calibration_data(argparse.Namespace(asof=None))["data"]
    facts["PM-05"] = {"n_with_cycle": calib["n_with_cycle"],
                      "n_without_cycle": calib["n_without_cycle"],
                      "n_overdue": calib["n_overdue"],
                      "earliest_due": calib["earliest_due"],
                      "by_type": calib["by_type"]}
    if calib["n_with_cycle"] != EXPECT_CALIB_RESOURCES:
        problems.append(f"PM-05 有标定周期的资源 {calib['n_with_cycle']} ≠ {EXPECT_CALIB_RESOURCES}")
    if calib["n_overdue"] != 0:
        problems.append(f"PM-05 存在 {calib['n_overdue']} 台超期未标定")
    if calib["earliest_due"] != EARLIEST_DUE.isoformat():
        warnings.append(f"PM-05 最早到期 {calib['earliest_due']} ≠ 基线 {EARLIEST_DUE}")
    eau102_cal = next((it for it in calib["items"] if it["equipment_id"] == EAU102), None)
    facts["PM-05"]["eau102"] = {
        "last_calib_date": eau102_cal["last_calib_date"] if eau102_cal else None,
        "due_date": eau102_cal["due_date"] if eau102_cal else None,
    }
    if not eau102_cal or eau102_cal["due_date"] != EARLIEST_DUE.isoformat():
        problems.append(f"PM-05 EAU102 到期日 {eau102_cal and eau102_cal['due_date']} "
                        f"≠ {EARLIEST_DUE}")
    if not any(p.startswith("PM-05") for p in problems):
        facts["PM-05"]["status"] = "ok"

    # PM-06 越阈但未报警
    n_th = failed["n_threshold_without_alert"]
    metrics = sorted({t["degrade_metric"] for t in failed["threshold_without_alert"]})
    facts["PM-06"] = {"n_threshold_without_alert": n_th, "metrics": metrics}
    if n_th != 0:
        problems.append(f"PM-06 越阈未报警行数 {n_th} ≠ 0")
    if not any(p.startswith("PM-06") for p in problems):
        facts["PM-06"]["status"] = "ok"

    # PM-07 健康度覆盖 100 台设备（不含工位）
    non_device = sorted(e for e in groups
                        if "STATION" in e or e.startswith(("MQ-BOOTH", "ZT-BOOTH",
                                                           "QC-STATION", "SS-CONVEYOR")))
    facts["PM-07"] = {"non_device_ids": non_device, "n_equipment": len(groups)}
    if non_device:
        problems.append(f"PM-07 健康度出现了工位编码 {non_device}")
    if not any(p.startswith("PM-07") for p in problems):
        facts["PM-07"]["status"] = "ok"

    # PM-08 FMEA 关联
    fmea = jac_db.query(
        "SELECT fm_id, equipment_id, failure_mode, severity_s, occurrence_o,"
        " detection_d, rpn FROM " + T_FMEA, limit=None)
    top = max(fmea, key=lambda r: int(r["rpn"])) if fmea else None
    facts["PM-08"] = {"n_fmea": len(fmea),
                      "max_rpn": int(top["rpn"]) if top else None,
                      "max_rpn_fm": top["fm_id"] if top else None,
                      "max_rpn_equipment": top["equipment_id"] if top else None,
                      "fmea_equipment": sorted({str(r["equipment_id"]) for r in fmea})}
    if len(fmea) != EXPECT_FMEA_ROWS:
        problems.append(f"PM-08 FMEA 行数 {len(fmea)} ≠ {EXPECT_FMEA_ROWS}")
    if not top or int(top["rpn"]) != FMEA_MAX_RPN:
        problems.append(f"PM-08 最大 RPN {top and top['rpn']} ≠ {FMEA_MAX_RPN}")
    if not top or str(top["equipment_id"]) != FMEA_MAX_EQ:
        problems.append(f"PM-08 最大 RPN 不在 EAU103")
    for r in fmea:
        if int(r["severity_s"]) * int(r["occurrence_o"]) * int(r["detection_d"]) != int(r["rpn"]):
            problems.append(f"PM-08 {r['fm_id']} 的 RPN ≠ S×O×D")
    if not any(p.startswith("PM-08") for p in problems):
        facts["PM-08"]["status"] = "ok"

    return jac_cli.ok({
        "status": "ok" if not problems else "fail",
        "problems": problems,
        "warnings": warnings,
        "facts": facts,
        "n_problems": len(problems),
        "n_warnings": len(warnings),
    })


# --------------------------------------------------------------------------
# mask / calendar / nonprod
# --------------------------------------------------------------------------
def _mask_data(args):
    data = jac_ops.health_mask_summary(
        equipment=getattr(args, "equipment", None),
        start=getattr(args, "start", None),
        end=getattr(args, "end", None),
        limit=max(1, min(int(getattr(args, "limit", 0) or 200), 2000)),
    )
    data["caveats"] = [
        "掩码元数据来自归档 jac_health_score_snapshot.breakdown.mask；旧快照可能没有该字段",
        "productionStatus=non_production 表示该快照被非生产规则排除；manual_nonprod=手动非生产日",
        "只读查询，不修改日历覆盖或重算快照",
    ]
    return jac_cli.ok(data)


def _mask(args):
    return _mask_data(args)


def _calendar(args):
    rows = _health_rows()
    if rows:
        first = _d(rows[0].get("snapshot_date"))
        last = _d(rows[-1].get("snapshot_date"))
    else:
        first = _d(getattr(args, "start", None)) or date(2026, 8, 13)
        last = _d(getattr(args, "end", None)) or date(2026, 11, 12)
    start = _d(getattr(args, "start", None)) or first or date(2026, 8, 13)
    end = _d(getattr(args, "end", None)) or last or start
    meta = jac_prep.calendar_meta(start.isoformat(), end.isoformat())
    overrides = jac_ops.list_calendar_overrides(
        start=start, end=end, status=getattr(args, "status", None) or "active",
        limit=200,
    )
    return jac_cli.ok({
        "calendar": meta,
        "overrides": overrides,
        "nOverrides": len(overrides),
        "caveats": [
            "统一生产日历优先级：区域静默/设备窗口 > 手动覆盖(设备>区域>产线>全厂) > MES 排产 > 周日fallback",
            "手动覆盖只影响生产日历判定；写操作请走设备健康度页面/受权限 API",
        ],
    })


def _nonprod(args):
    windows = jac_ops.list_nonprod_windows(
        status=getattr(args, "status", None),
        scope=getattr(args, "scope", None),
        area=getattr(args, "area", None),
        equipment=getattr(args, "equipment", None),
        start=getattr(args, "start", None),
        end=getattr(args, "end", None),
        limit=max(1, min(int(getattr(args, "limit", 0) or 200), 500)),
    )
    by_status: dict[str, int] = {}
    for w in windows:
        by_status[w.get("status") or "unknown"] = by_status.get(w.get("status") or "unknown", 0) + 1
    return jac_cli.ok({
        "windows": windows, "n": len(windows), "byStatus": by_status,
        "caveats": [
            "仅 status=confirmed 的设备/区域窗口参与生产掩码；open 为影子候选",
            "只读查询；确认/驳回候选请走设备健康度页面/API",
        ],
    })


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def build_parser():
    parser = jac_cli.build_parser(__doc__.split("\n")[0], with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("health", parents=[jac_cli.common_parent()],
                       help="健康度总览：每台设备最新快照、分数区间、越阈情况")
    p.add_argument("--equipment", help="只看某台设备（uid，形如 区域/系统/设备）")
    p.add_argument("--alerting", action="store_true", help="只列出处于告警窗口的设备")
    p.set_defaults(func=_health, limit=0)

    p = sub.add_parser("failed", parents=[jac_cli.common_parent()],
                       help="故障窗口分布、在告警设备、越阈未报警的行")
    p.set_defaults(func=_failed)

    p = sub.add_parser("calibration", parents=[jac_cli.common_parent()],
                       help="标定到期复核（到期日由 last_calib_date + 周期现算）")
    p.add_argument("--asof", help="基准日 YYYY-MM-DD，默认 2026-11-12")
    p.add_argument("--overdue-only", dest="overdue_only", action="store_true",
                   help="只列出已超期的资源")
    p.set_defaults(func=_calibration)

    p = sub.add_parser("leadtime", parents=[jac_cli.common_parent()],
                       help="AC-09 预警提前量（只对预测型窗口生效）")
    p.add_argument("--asof", help="基准日 YYYY-MM-DD，默认 2026-11-12")
    p.set_defaults(func=_leadtime)

    p = sub.add_parser("drift", parents=[jac_cli.common_parent()],
                       help="单台设备的退化趋势（斜率 / 首次越阈 / 检修前后对比）")
    p.add_argument("--equipment", required=True, help="设备 uid，如 EAU102 的完整三元组")
    p.add_argument("--metric",
                   help="可选：用 TDengine 同设备子表做背景交叉验证，"
                        "如 temp_c / vib_mm_s / current_a")
    p.set_defaults(func=_drift)

    p = sub.add_parser("mask", parents=[jac_cli.common_parent()],
                       help="健康快照掩码元数据（生产状态/原因/样本/手动覆盖）")
    p.add_argument("--equipment", help="设备 uid")
    p.add_argument("--start", help="开始快照日 YYYY-MM-DD")
    p.add_argument("--end", help="结束快照日 YYYY-MM-DD")
    p.set_defaults(func=_mask)

    p = sub.add_parser("calendar", parents=[jac_cli.common_parent()],
                       help="统一生产日历与手动覆盖列表")
    p.add_argument("--start", help="开始日期 YYYY-MM-DD")
    p.add_argument("--end", help="结束日期 YYYY-MM-DD")
    p.add_argument("--status", default="active", choices=["active", "revoked", "all"])
    p.set_defaults(func=_calendar)

    p = sub.add_parser("nonprod", parents=[jac_cli.common_parent()],
                       help="设备/区域非生产窗口与候选")
    p.add_argument("--status", help="open/confirmed/rejected/expired/revoked")
    p.add_argument("--scope", help="device/area")
    p.add_argument("--area", help="区域名")
    p.add_argument("--equipment", help="设备 uid")
    p.add_argument("--start", help="开始时间 YYYY-MM-DD")
    p.add_argument("--end", help="结束时间 YYYY-MM-DD")
    p.set_defaults(func=_nonprod)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="8 条口径断言（PM-01 ~ PM-08）")
    p.set_defaults(func=_check)

    return parser


def run(args):
    handler = getattr(args, "func", None)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可用子命令：health / failed / calibration / leadtime / drift / mask / calendar / nonprod / check")
    return handler(args)


def main(argv=None):
    return jac_cli.main(run, description=__doc__, argv=argv, parser=build_parser())


if __name__ == "__main__":
    # 让 --help 按 argparse 惯例以 0 退出（jac_cli.main 会把 help 的 0 映射成 2）
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        build_parser().parse_args(sys.argv[1:])
    raise SystemExit(main())
