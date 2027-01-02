# -*- coding: utf-8 -*-
"""services.pdm —— 涂装工艺设备预测性维护（PdM）车间健康总览。

一个聚合服务回答“今天车间设备该看什么”：

* 健康快照 KPI：在线设备 / 平均健康度 / 需处置 / 故障窗口 / 未闭环告警 / 提前量
* 区域健康矩阵（当前数据只有 area_name，没有真实工位映射，UI 不冒充工位）
* 风险设备 Top N（活跃故障窗口优先，健康分升序，附趋势与风险等级）
* 24h 测点超限汇总（单独由 :func:`ts_summary` 提供，可独立加载/缓存）

数据口径
========
* 健康快照来自 ``mes_equipment_health``，截止 2026-11-12；TDengine 数据末端
  以实时查询为准。两个时钟在页面 Header 分开标注，**不把快照当实时在线**。
* 故障窗口是自由文本，必须解析；``已处置`` 不算活跃窗口。
* 提前量只对预测型窗口计算：``window_start - first_alert_snapshot``。
* 在线单机 = 有最新健康快照的 100 台设备；台账 113 个资源中有 13 个工位
  没有健康快照，不能算在线。
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from core.cache import ttl_cache
from routes.api_v1.envelope import as_float, fmt_time, nn, now
from services import equipment as equipment_service

__all__ = ["overview", "ts_summary"]

NO_ALERT = "暂不预警"
RESOLVED_PREFIX = "已处置"
PLAN_MAINT = "计划保养"

RE_FW = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})\s*[~～\-—至]\s*(?:(\d{4})-)?(\d{2})-(\d{2})"
)
RE_RESOLVED = re.compile(r"已处置[^0-9]*(\d{2})-(\d{2})")
RE_MW = re.compile(r"(\d{4})-(\d{2})-(\d{2})\s*(\S+)")


def _text(value: Any) -> str:
    return (nn(value) or "").strip()


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _parse_failure_window(raw: Any, asof: date) -> dict[str, Any]:
    """解析 failure_window 文本；``asof`` 用于补全年份和判断预测型。"""
    text = _text(raw)
    out = {
        "raw": text, "state": "unknown", "start": None, "end": None,
        "days": None, "predictive": False,
    }
    if not text:
        return out
    if text == NO_ALERT or NO_ALERT in text:
        out["state"] = "none"
        return out
    if text.startswith(RESOLVED_PREFIX):
        out["state"] = "resolved"
        m = RE_RESOLVED.search(text)
        if m:
            try:
                out["start"] = date(asof.year, int(m.group(1)), int(m.group(2))).isoformat()
            except ValueError:
                pass
        return out
    m = RE_FW.search(text)
    if not m:
        return out
    try:
        start = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        end = date(int(m.group(4) or start.year), int(m.group(5)), int(m.group(6)))
        if end < start:
            end = date(end.year + 1, end.month, end.day)
    except ValueError:
        return out
    out.update({
        "state": "window",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "days": (end - start).days + 1,
        "predictive": start > asof,
    })
    return out


def _parse_maintain(raw: Any) -> dict[str, Any]:
    text = _text(raw)
    out = {"raw": text, "state": "unknown", "date": None, "shift": None, "done": False}
    if not text:
        return out
    if text == PLAN_MAINT:
        out["state"] = "none"
        return out
    m = RE_MW.search(text)
    if m:
        try:
            out["date"] = date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return out
        tail = _text(m.group(4))
        out["shift"] = tail
        out["state"] = "done" if "已完成" in text else "planned"
        out["done"] = out["state"] == "done"
        return out
    if "已完成" in text:
        out.update({"state": "done", "done": True})
    return out


def _band(score: float | None) -> str:
    if score is None:
        return "unknown"
    if score >= 85:
        return "normal"
    if score >= 70:
        return "watch"
    if score >= 55:
        return "warning"
    return "fault"


def _score_delta(history: dict[str, dict[str, float]], eq: str, dates: list[str],
                 asof: str) -> float | None:
    """当前快照与上一快照的健康分差（没有上一期返回 None）。"""
    prev = [d for d in dates if d < asof]
    if not prev:
        return None
    current = history.get(asof, {}).get(eq)
    previous = history.get(prev[-1], {}).get(eq)
    if current is None or previous is None:
        return None
    return round(current - previous, 1)


def _first_alert(rows_by_date: dict[str, list[dict[str, Any]]], eq: str,
                 asof: str) -> str | None:
    """设备第一次进入故障窗口的快照日（用于提前量）。"""
    for day in sorted(rows_by_date):
        if day > asof:
            break
        row = next((r for r in rows_by_date[day] if _text(r.get("equipment_id")) == eq), None)
        if not row:
            continue
        parsed = _parse_failure_window(row.get("failure_window"), _date(day) or date.today())
        if parsed["state"] == "window":
            return day
    return None


def _score_history(rows_by_date: dict[str, list[dict[str, Any]]], eq: str,
                   asof: str, n: int = 7) -> list[dict[str, Any]]:
    out = []
    for day in sorted(rows_by_date):
        if day > asof:
            break
        row = next((r for r in rows_by_date[day] if _text(r.get("equipment_id")) == eq), None)
        if not row:
            continue
        score = as_float(row.get("health_score"))
        if score is not None:
            out.append({"date": day, "score": round(score, 1)})
    return out[-n:]


def _alarms() -> dict[str, Any]:
    from services import alarm as alarm_service
    from services import inspect as inspect_service

    insp = inspect_service.alarm_stats()
    all_stats = alarm_service.stats(pool="all", days=0)
    statuses = all_stats.get("statuses") or {}
    by_status = insp.get("byStatus") or {}
    total_open = int(all_stats.get("total") or 0) - int(statuses.get("已闭环") or 0)
    inspect_open = int(insp.get("total") or 0) - int(by_status.get("已闭环") or 0)
    return {
        "totalOpen": max(0, total_open),
        "inspectOpen": max(0, inspect_open),
        "inspectPending": int(insp.get("pending") or 0),
        "byLevel": all_stats.get("levels") or {},
    }


def _work_orders() -> dict[str, int]:
    from services import rectify as rectify_service

    try:
        stats = rectify_service.stats(source="预测维护", days=0)
        return {"openPdM": int(stats.get("open") or 0),
                "overduePdM": int(stats.get("overdue") or 0)}
    except Exception:  # noqa: BLE001 - 工单统计不可用时不让总览 500
        return {"openPdM": 0, "overduePdM": 0}


@ttl_cache(60, name="services.pdm.overview")
def overview(
    *,
    asof: str | None = None,
    area: str | None = None,
    line: str | None = None,
    top: int = 8,
) -> dict[str, Any]:
    """PdM 车间健康总览（健康 KPI + 区域矩阵 + TopN + 告警/工单/提前量）。"""
    health = equipment_service.health(snapshot_date=asof, line=line)
    snapshot = _text(health.get("snapshotDate"))
    asof_date = _date(snapshot) or date.today()
    latest_all = list(health.get("latest") or [])
    latest = [x for x in latest_all if (not area or x.get("station") == area)]
    history_raw = equipment_service.snapshot_map()
    history = {
        d: {_text(r.get("equipment_id")): as_float(r.get("health_score"))
            for r in rows if as_float(r.get("health_score")) is not None}
        for d, rows in history_raw.items()
    }
    dates = sorted(history)
    ledger = equipment_service.ledger_stats()

    # 解析全量快照：区域矩阵始终展示全车间，区域筛选只收窄 KPI/TopN
    parsed_all = []
    for item in latest_all:
        fw = _parse_failure_window(item.get("window"), asof_date)
        mw = _parse_maintain(item.get("maintain"))
        delta = _score_delta(history, item.get("equipment"), dates, snapshot)
        first = _first_alert(history_raw, item.get("equipment"), snapshot)
        lead = None
        if fw["state"] == "window" and fw.get("predictive") and first:
            start = _date(fw.get("start"))
            first_d = _date(first)
            if start and first_d:
                lead = (start - first_d).days
        parsed_all.append({
            **item,
            "scoreDelta1d": delta,
            "scoreHistory": _score_history(history_raw, item.get("equipment"), snapshot),
            "failureWindow": fw,
            "maintainWindow": mw,
            "leadDays": lead,
            "firstAlert": first,
        })
    parsed_rows = [
        x for x in parsed_all if not area or x.get("station") == area
    ]

    scores = [x["score"] for x in parsed_rows if x.get("score") is not None]
    active_windows = [x for x in parsed_rows if (x.get("failureWindow") or {}).get("state") == "window"]
    need_disposal = [x for x in parsed_rows if (x.get("score") or 100) < 70
                     or (x.get("failureWindow") or {}).get("state") == "window"]
    leads = [x["leadDays"] for x in parsed_rows
             if x.get("leadDays") is not None and (x.get("failureWindow") or {}).get("predictive")]

    groups: dict[str, list[dict[str, Any]]] = {}
    for item in parsed_all:
        groups.setdefault(item.get("station") or "未分区", []).append(item)
    matrix = []
    for name, rows in groups.items():
        vals = [x["score"] for x in rows if x.get("score") is not None]
        min_score = round(min(vals), 1) if vals else None
        matrix.append({
            "area": name,
            "equipmentCount": len(rows),
            "minHealth": min_score,
            "avgHealth": round(sum(vals) / len(vals), 1) if vals else None,
            "failureWindows": sum(1 for x in rows if (x.get("failureWindow") or {}).get("state") == "window"),
            "exceeded": sum(1 for x in rows if x.get("exceeded")),
            "band": _band(min_score),
        })
    matrix.sort(key=lambda x: (x["minHealth"] if x["minHealth"] is not None else 100, x["area"]))

    def risk(item: dict[str, Any]) -> tuple:
        fw = item.get("failureWindow") or {}
        active = fw.get("state") == "window"
        return (
            0 if active else 1,
            (fw.get("start") or "9999-12-31") if active else "9999-12-31",
            0 if item.get("exceeded") else 1,
            item.get("score") if item.get("score") is not None else 100,
            -(item.get("confidence") or 0),
            -(item.get("ratio") or 0),
            item.get("equipment") or "",
        )

    ranked = sorted(parsed_rows, key=risk)[:max(1, min(int(top or 8), 20))]
    top_risks = []
    for i, item in enumerate(ranked, start=1):
        fw = item.get("failureWindow") or {}
        if fw.get("state") == "window" or (item.get("score") or 100) < 70:
            level = "high"
        elif item.get("exceeded") or (item.get("score") or 100) < 80:
            level = "medium"
        else:
            level = "low"
        top_risks.append({**item, "rank": i, "riskLevel": level})

    alarm_stats = _alarms()
    age_days = (now().date() - asof_date).days
    notes = [
        "健康分与故障窗口来自 mes_equipment_health 快照；在线单机 = 有最新健康快照的设备，不含 13 个工位。",
        "区域矩阵按 area_name 聚合，取区域内最低健康分；当前台账没有真实工位映射，不把区域冒充工位。",
        f"快照日 {snapshot}，距业务当前时间 {age_days} 天；TDengine 时序口径在异常面板单独标注。",
    ]
    if not latest:
        notes.append(f"区域 {area} 没有匹配设备。")
    if not active_windows:
        notes.append("当前没有设备存在未处置的故障窗口。")
    return {
        "asOf": snapshot,
        "snapshotDate": snapshot,
        "freshness": {"ageDays": age_days, "stale": age_days > 2},
        "scope": {"area": area or "", "line": line or "", "equipmentCount": len(latest)},
        "kpis": {
            "online": {
                "value": len(latest),
                "totalDevices": int(ledger.get("monitoredDevices") or 0),
                "ledgerActive": int(ledger.get("ledgerActive") or 0),
                "unmonitoredStations": int(ledger.get("unmonitoredStations") or 0),
                "basis": "有最新健康快照的设备",
            },
            "avgHealth": round(sum(scores) / len(scores), 1) if scores else None,
            "needDisposal": len(need_disposal),
            "failureWindows": len(active_windows),
            "openAlarms": alarm_stats["totalOpen"],
            "avgLeadDays": round(sum(leads) / len(leads), 1) if leads else None,
            "leadSampleN": len(leads),
        },
        "dates": dates,
        "options": {
            "areas": sorted(groups),
            "lines": health.get("stats", {}).get("lines") or [],
        },
        "matrix": matrix,
        "topRisks": top_risks,
        "alarms": alarm_stats,
        "workOrders": _work_orders(),
        "notes": notes,
        "generatedAt": fmt_time(now()),
    }


@ttl_cache(60, name="services.pdm.ts_summary")
def ts_summary(
    *,
    hours: int = 24,
    anchor: str = "data_end",
    methods: str = "limit",
    metrics: str = "",
    run_state: int = 1,
    top: int = 10,
) -> dict[str, Any]:
    """24h 测点超限/异常频次汇总；默认只跑 limit，控制冷启动成本。"""
    from services import ts_anomaly as ts_anomaly_service

    meth = [m.strip() for m in (methods or "limit").split(",") if m.strip()] or ["limit"]
    met = [m.strip() for m in (metrics or "").split(",") if m.strip()] or None
    return ts_anomaly_service.summary_window(
        {
            "hours": hours, "anchor": anchor, "methods": meth,
            "metrics": met, "run_state": run_state, "top": top,
        },
        anchor=anchor,
    )
