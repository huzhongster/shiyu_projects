# -*- coding: utf-8 -*-
"""jac-predictive-maintenance :: scripts/main.py —— 设备/工具预测性维护与标定到期核验。

设计要点
--------
1. 健康度快照**只覆盖 16 台拧紧枪（TQ-*）**，没有 WD/PT/ENV/工位。别把
   "没有记录" 说成 "健康"。
2. `failure_window` / `maintain_window` 是**自由文本**，必须正则解析：
   `暂不预警` / `2026-11-13 ~ 11-19` / `已处置（11-05 换套筒）` / `计划保养` /
   `2026-11-05 已完成`。
3. **报警判据是 `failure_window` 的语义，不是 `current_value > threshold_value`。**
   本数据有 6 行越阈但 `failure_window` 仍写 `暂不预警`，越阈 ≠ 报警。
4. **提前量只对"预测型告警"有意义**：`failure_window` 起点必须晚于当前快照。
   `TQ-014` 的窗口从第一个生产日就存在，它描述的是**计划检修窗口**，不是预测点，
   对它算提前量会得出 85 天的荒谬值。
5. `next_calib_date` 不存在，到期日由 `last_calib_date + calib_cycle_days` 现算。

子命令
------
health      健康度总览（每台工具最新快照 + 分数区间 + 越阈情况）
failed      故障窗口分布、当前处于告警中的工具、越阈未报警的行
calibration 标定到期复核（26 个有周期的资源，含 TQ/WD/PT/ENV）
leadtime    AC-09 预警提前量（严格区分预测型与计划型窗口）
drift       单台工具的退化趋势（线性斜率 + 首次越阈 + 可选 Influx 交叉）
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
import os  # noqa: E402
import re  # noqa: E402
from datetime import date, datetime, time, timedelta, timezone  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402

T_HEALTH = "mes_equipment_health"
T_EQUIP = "mes_equipment"
T_FMEA = "mes_fmea_failure_mode"

EXPECT_HEALTH_ROWS = 1264
EXPECT_TOOLS = 16
EXPECT_DAYS = 79
EXPECT_CALIB_RESOURCES = 26
EXPECT_FMEA_ROWS = 12
EXPECT_CURRENT_API_ROWS = 6  # 越阈但 fw 仍为 暂不预警

ASOF = date(2026, 11, 12)

NO_ALERT = "暂不预警"
RESOLVED_PREFIX = "已处置"
PLAN_MAINT = "计划保养"

TQ026 = "TQ-026"
TQ026_METRIC = "轴端温度 ℃"
TQ026_THRESHOLD = 45.0
TQ026_FIRST_ALERT = date(2026, 10, 24)
TQ026_FW_START = date(2026, 11, 13)
TQ026_FW_END = date(2026, 11, 19)
TQ026_LEAD_DAYS = 20

TQ014 = "TQ-014"
TQ014_METRIC = "6σ扭矩散布 %"
TQ014_RESOLVED_DAY = date(2026, 11, 6)
TQ014_WINDOW_DAYS = 73
TQ014_RESOLVED_ROWS = 6

TQ011 = "TQ-011"
TQ011_CALIB_DATE = date(2026, 11, 8)
TQ011_DUE = date(2027, 5, 7)

EARLIEST_DUE = date(2027, 4, 23)
GENERIC_METRIC = "主轴电流 A"
FMEA_MAX_RPN = 280
FMEA_MAX_EQ = "TQ-014"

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
def _health_rows(equipment=None):
    sql = ("SELECT equipment_id, health_score, degrade_metric, current_value,"
           " threshold_value, failure_window, maintain_window, root_cause_cat,"
           " confidence, snapshot_date FROM " + T_HEALTH)
    params = None
    if equipment:
        sql += " WHERE equipment_id = %s"
        params = [equipment]
    sql += " ORDER BY equipment_id, snapshot_date"
    return jac_db.query(sql, params)


def _equipment_map():
    rows = jac_db.query(
        "SELECT resource_code, resource_type, resource_name, station_code,"
        " calib_cycle_days, last_calib_date FROM " + T_EQUIP)
    out = {}
    for r in rows:
        code = str(r["resource_code"])
        out[code] = {
            "equipment_id": code,
            "resource_type": str(r.get("resource_type") or "").strip(),
            "resource_name": r.get("resource_name"),
            "station_code": r.get("station_code"),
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
                            hint="健康度只覆盖 16 台 TQ 拧紧枪，WD/PT/ENV/ST 没有快照")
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
            "resource_name": eqs.get(eq, {}).get("resource_name"),
            "resource_type": eqs.get(eq, {}).get("resource_type"),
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
        })
    if getattr(args, "alerting", False):
        tools = [t for t in tools if t["in_alert"]]
    tools.sort(key=lambda t: (not t["in_alert"], t["score_latest"] if t["score_latest"] is not None else 999))
    data = {
        "n_rows": len(rows),
        "n_tools": len(groups),
        "n_production_days": len(days),
        "day_range": [min(days).isoformat(), max(days).isoformat()] if days else None,
        "metric_rows": dict(sorted(metric_hist.items(), key=lambda kv: -kv[1])),
        "n_in_alert": sum(1 for t in tools if t["in_alert"]),
        "tools": tools,
        "caveats": [
            "健康度快照只覆盖 16 台 TQ 拧紧枪；WD 焊枪 / PT 喷涂机器人 / ENV 传感器 / ST 工位没有快照",
            "只在生产日生成快照，2026-11-08 是周日所以没有记录（79 天而非 80 天）",
            "in_alert 取自 failure_window 语义，不是 current_value > threshold_value",
        ],
    }
    if getattr(args, "limit", None):
        data["tools"] = data["tools"][: int(args.limit)]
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
        "in_alert_tools": sorted(per_tool.values(),
                                 key=lambda t: t["first_alert_day"] or ""),
        "n_alert_tools": len(per_tool),
        "threshold_without_alert": sorted(
            threshold_only, key=lambda x: (x["equipment_id"], x["snapshot_date"] or "")),
        "n_threshold_without_alert": len(threshold_only),
        "caveats": [
            "报警判据是 failure_window 的语义，不是 current_value > threshold_value",
            f"本数据有 {len(threshold_only)} 行 current_value 已越阈，但 failure_window 仍写 "
            f"{NO_ALERT}，直接按数值判报警会误报",
            "已处置（…）的行表示该窗口已被检修关闭，不再计入在告警",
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
            "工位（ST-*）没有标定周期，不参与标定到期统计",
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
    rows_by_tool = _by_equipment(rows)
    items = []
    for t in failed["in_alert_tools"]:
        eq = t["equipment_id"]
        fw_start = _d(t["window_start"])
        first_alert = _d(t["first_alert_day"])
        ref_year = first_alert.year if first_alert else 2026
        resolved_rows = sum(
            1 for r in rows_by_tool.get(eq, [])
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
                     "窗口起点早于当前快照 —— 这是计划检修窗口而不是预测点，"
                     "对它算提前量会得出荒谬值，禁止用于 AC-09"),
        })
    items.sort(key=lambda x: (not x["lead_meaningful"], x["equipment_id"]))
    valid = [it for it in items if it["lead_meaningful"] and it["lead_days"] is not None]
    best = max(valid, key=lambda x: x["lead_days"]) if valid else None
    data = {
        "asof": _iso(asof),
        "ac09_target_days": AC09_TARGET_DAYS,
        "ac09_reported_days": AC09_REPORTED_DAYS,
        "n_alert_tools": len(items),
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
            "只对 predictive=true 的工具算提前量；计划检修窗口不适用",
        ],
    }
    return jac_cli.ok(data)


def _leadtime(args):
    return _leadtime_data(args)


# --------------------------------------------------------------------------
# drift
# --------------------------------------------------------------------------
def _influx_daily_mean(equipment, param, start, end):
    import jac_ts  # 延迟导入：纯 MySQL 子命令不该依赖 Influx 可用性
    bucket = os.environ.get("JAC_INFLUXDB_BUCKET", "poc_ts")
    t0 = datetime.combine(start, time.min, tzinfo=timezone.utc)
    t1 = datetime.combine(end, time.min, tzinfo=timezone.utc)
    flux = (
        f'from(bucket: "{bucket}")\n'
        f"  |> range(start: {jac_ts.to_rfc3339(t0)}, stop: {jac_ts.to_rfc3339(t1)})\n"
        '  |> filter(fn: (r) => r._measurement == "mes_tool_metric"'
        f' and r._field == "value" and r.param_code == "{param}"'
        f' and r.equipment == "{equipment}")\n'
        "  |> aggregateWindow(every: 1d, fn: mean, createEmpty: false)\n"
        '  |> keep(columns: ["_time", "_value"])')
    rows = jac_ts.query(flux)
    return [{"day": str(r.get("_time"))[:10], "value": _r(r.get("_value"), 3)}
            for r in rows]


def _drift_data(args):
    equipment = getattr(args, "equipment", None)
    rows = _health_rows(equipment)
    if not rows:
        return jac_cli.fail(f"设备 {equipment!r} 无健康度记录", kind="not_found",
                            hint="用 health 子命令列出有快照的 16 台 TQ 工具")
    groups = _by_equipment(rows)
    if len(groups) > 1:
        return jac_cli.fail("drift 需要指定单台设备", kind="bad_input",
                            hint="加 --equipment TQ-026；要看全量分布用 health / failed")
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
    # 一元线性拟合：x = 第几天（从 0 起），y = current_value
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
    influx = None
    param = getattr(args, "param", None)
    if param:
        start = _d(series[0]["day"])
        end = _d(series[-1]["day"]) + timedelta(days=1)
        try:
            influx = {"param": param, "series": _influx_daily_mean(eq, param, start, end)}
        except Exception as exc:  # noqa: BLE001
            influx = {"param": param, "error": f"{type(exc).__name__}: {exc}"}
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
        "influx_cross_check": influx,
        "series": series[-int(args.limit or 12):] if args.limit else series[-12:],
        "caveats": [
            "slope_per_day 是 current_value 对生产日序号的线性斜率，不处理缺失日",
            "阈值越界不等于报警：报警看 failure_window",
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
    facts["counts"] = {"health_rows": len(rows), "tools": len(groups), "days": len(days)}

    # PM-01 规模
    if len(rows) != EXPECT_HEALTH_ROWS:
        problems.append(f"PM-01 健康度行数 {len(rows)} ≠ {EXPECT_HEALTH_ROWS}")
    if len(groups) != EXPECT_TOOLS:
        problems.append(f"PM-01 工具数 {len(groups)} ≠ {EXPECT_TOOLS}")
    if len(days) != EXPECT_DAYS:
        problems.append(f"PM-01 生产日数 {len(days)} ≠ {EXPECT_DAYS}")
    if not problems:
        facts["PM-01"] = {"rows": len(rows), "tools": len(groups), "days": len(days),
                          "status": "ok"}

    # PM-02 failure_window 分布
    failed = _failed_data(args)["data"]
    kind = failed["kind_counts"]
    facts["PM-02"] = {"kind_counts": kind, "n_blocks": len(failed["failure_windows"])}
    if kind.get("none", 0) != 1168:
        problems.append(f"PM-02 无告警行数 {kind.get('none', 0)} ≠ 1168")
    if kind.get("window", 0) != 90:
        problems.append(f"PM-02 告警窗口行数 {kind.get('window', 0)} ≠ 90")
    if kind.get("resolved", 0) != TQ014_RESOLVED_ROWS:
        problems.append(f"PM-02 已处置行数 {kind.get('resolved', 0)} ≠ {TQ014_RESOLVED_ROWS}")
    if sum(kind.values()) != len(rows):
        problems.append("PM-02 failure_window 分类未覆盖全部行")
    if not any(p.startswith("PM-02") for p in problems):
        facts["PM-02"]["status"] = "ok"

    # PM-03 TQ-026 预测型提前量
    tq26 = groups.get(TQ026, [])
    alerts = []
    for r in tq26:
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
        "threshold": TQ026_THRESHOLD,
        "metric": str(tq26[-1].get("degrade_metric")) if tq26 else None,
    }
    if first_alert != TQ026_FIRST_ALERT:
        problems.append(f"PM-03 TQ-026 首次告警 {first_alert} ≠ {TQ026_FIRST_ALERT}")
    if fw_start != TQ026_FW_START:
        problems.append(f"PM-03 TQ-026 窗口起点 {fw_start} ≠ {TQ026_FW_START}")
    if lead != TQ026_LEAD_DAYS:
        problems.append(f"PM-03 TQ-026 提前量 {lead} 天 ≠ {TQ026_LEAD_DAYS} 天")
    if lead is not None and lead < AC09_TARGET_DAYS:
        problems.append(f"PM-03 提前量 {lead} 天未达 AC-09 目标 {AC09_TARGET_DAYS} 天")
    if tq26 and str(tq26[-1].get("degrade_metric")) != TQ026_METRIC:
        problems.append(f"PM-03 TQ-026 退化指标不是 {TQ026_METRIC}")
    if not any(p.startswith("PM-03") for p in problems):
        facts["PM-03"]["status"] = "ok"

    # PM-04 TQ-014 计划窗口 + 处置日
    tq14 = groups.get(TQ014, [])
    win14 = res14 = 0
    first_res14 = None
    for r in tq14:
        snap = _d(r["snapshot_date"])
        fw = _parse_fw(r.get("failure_window"), ref_year=snap.year if snap else 2026)
        if fw["kind"] == "window":
            win14 += 1
        elif fw["kind"] == "resolved":
            res14 += 1
            if first_res14 is None or snap < first_res14:
                first_res14 = snap
    facts["PM-04"] = {"window_rows": win14, "resolved_rows": res14,
                      "first_resolved_day": _iso(first_res14),
                      "metric": str(tq14[-1].get("degrade_metric")) if tq14 else None}
    if win14 != TQ014_WINDOW_DAYS:
        problems.append(f"PM-04 TQ-014 窗口行数 {win14} ≠ {TQ014_WINDOW_DAYS}")
    if res14 != TQ014_RESOLVED_ROWS:
        problems.append(f"PM-04 TQ-014 已处置行数 {res14} ≠ {TQ014_RESOLVED_ROWS}")
    if first_res14 != TQ014_RESOLVED_DAY:
        problems.append(f"PM-04 TQ-014 处置日 {first_res14} ≠ {TQ014_RESOLVED_DAY}")
    if tq14 and str(tq14[-1].get("degrade_metric")) != TQ014_METRIC:
        problems.append(f"PM-04 TQ-014 退化指标不是 {TQ014_METRIC}")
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
    tq11 = next((it for it in calib["items"] if it["equipment_id"] == TQ011), None)
    facts["PM-05"]["tq011"] = {
        "last_calib_date": tq11["last_calib_date"] if tq11 else None,
        "due_date": tq11["due_date"] if tq11 else None,
    }
    if not tq11 or tq11["due_date"] != TQ011_DUE.isoformat():
        problems.append(f"PM-05 TQ-011 到期日 {tq11 and tq11['due_date']} ≠ {TQ011_DUE}")
    if not any(p.startswith("PM-05") for p in problems):
        facts["PM-05"]["status"] = "ok"

    # PM-06 越阈但未报警
    n_th = failed["n_threshold_without_alert"]
    metrics = sorted({t["degrade_metric"] for t in failed["threshold_without_alert"]})
    facts["PM-06"] = {"n_threshold_without_alert": n_th, "metrics": metrics}
    if n_th != EXPECT_CURRENT_API_ROWS:
        warnings.append(f"PM-06 越阈未报警行数 {n_th} ≠ 基线 {EXPECT_CURRENT_API_ROWS}")
    if metrics != [GENERIC_METRIC]:
        problems.append(f"PM-06 越阈未报警的行出现在非预期指标 {metrics}")
    if not any(p.startswith("PM-06") for p in problems):
        facts["PM-06"]["status"] = "ok"

    # PM-07 健康度只覆盖 TQ
    non_tq = sorted(e for e in groups if not e.startswith("TQ-"))
    facts["PM-07"] = {"non_tq_tools": non_tq, "n_tools": len(groups)}
    if non_tq:
        problems.append(f"PM-07 健康度出现了非 TQ 设备 {non_tq}")
    if not any(p.startswith("PM-07") for p in problems):
        facts["PM-07"]["status"] = "ok"

    # PM-08 FMEA 关联
    fmea = jac_db.query(
        "SELECT fm_id, equipment_id, failure_mode, severity_s, occurrence_o,"
        " detection_d, rpn FROM " + T_FMEA)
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
        problems.append(f"PM-08 最大 RPN 不在 {FMEA_MAX_EQ}")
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
# CLI
# --------------------------------------------------------------------------
def build_parser():
    parser = jac_cli.build_parser(__doc__.split("\n")[0], with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("health", parents=[jac_cli.common_parent()],
                       help="健康度总览：每台工具最新快照、分数区间、越阈情况")
    p.add_argument("--equipment", help="只看某台设备，如 TQ-026")
    p.add_argument("--alerting", action="store_true", help="只列出处于告警窗口的工具")
    p.set_defaults(func=_health)

    p = sub.add_parser("failed", parents=[jac_cli.common_parent()],
                       help="故障窗口分布、在告警工具、越阈未报警的行")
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
                       help="单台工具的退化趋势（斜率 / 首次越阈 / 检修前后对比）")
    p.add_argument("--equipment", required=True, help="设备号，如 TQ-026")
    p.add_argument("--param", help="可选：用 InfluxDB 的 param_code 做交叉验证，如 P-TMP")
    p.set_defaults(func=_drift)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="8 条口径断言（PM-01 ~ PM-08）")
    p.set_defaults(func=_check)

    return parser


def run(args):
    handler = getattr(args, "func", None)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可用子命令：health / failed / calibration / leadtime / drift / check")
    return handler(args)


def main(argv=None):
    return jac_cli.main(run, description=__doc__, argv=argv, parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(main())
