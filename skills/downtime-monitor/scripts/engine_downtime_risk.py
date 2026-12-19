#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
停线风险评估引擎 (L2 引擎层 — 客户无关纯函数)
================================================
基于「停线时长 ÷ 生产节拍」的制造业通用分档标准，评估单次停机
与班次累计停机的风险等级。不连数据库、不读写文件。

单次停机分档 (占比 = 停机时长 / 节拍 × 100%)：
  - normal  : ＜ 30%          短停/瞬时故障，缓冲可消化
  - warning : 30% ~ ＜100%    预警区间，须记录根因、统计频次
  - major   : 100% ~ ＜200%   重大停机，直接损失 ≥1 件产能，须触发 8D/快速改善
  - severe  : ≥ 200%          严重失控，长停机，产出断层

班次累计分档 (累计停机 / 理论生产时间)：
  - normal   : ＜ 5%
  - warning  : 5% ~ ＜10%
  - critical : ≥ 10%           OEE 大幅下滑，效率不达标

附加规则：
  - 进行中停机 (end_time 为空) 按 now - start_time 实时折算；
  - 同一工位 warning 级停机在观察窗口内出现 ≥2 次 → 升级提示 (连锁停线前兆)。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

# 单次停机阈值 (占节拍百分比)
SINGLE_WARNING_PCT = 30.0
SINGLE_MAJOR_PCT = 100.0
SINGLE_SEVERE_PCT = 200.0

# 班次累计阈值 (占理论生产时间百分比)
CUM_WARNING_PCT = 5.0
CUM_CRITICAL_PCT = 10.0

# 单次风险等级 → 数值 (用于比较升级)
LEVEL_ORDER = {"normal": 0, "warning": 1, "major": 2, "severe": 3, "critical": 3}


def classify_single_event(duration_sec: float, takt_sec: float) -> dict[str, Any]:
    """单次停机风险分档。

    Args:
        duration_sec: 停机时长 (秒)。
        takt_sec: 产线节拍 (秒/件)。

    Returns:
        {"level": normal|warning|major|severe, "ratio_pct": 占节拍百分比,
         "lost_units": 估算损失件数}
    """
    if takt_sec <= 0:
        return {"level": "normal", "ratio_pct": 0.0, "lost_units": 0.0,
                "note": "节拍无效(<=0)，无法评估"}
    ratio = duration_sec / takt_sec * 100.0
    if ratio >= SINGLE_SEVERE_PCT:
        level = "severe"
    elif ratio >= SINGLE_MAJOR_PCT:
        level = "major"
    elif ratio >= SINGLE_WARNING_PCT:
        level = "warning"
    else:
        level = "normal"
    return {
        "level": level,
        "ratio_pct": round(ratio, 1),
        "lost_units": round(duration_sec / takt_sec, 2),
    }


def classify_shift_cumulative(
    total_downtime_min: float, planned_runtime_min: float
) -> dict[str, Any]:
    """班次累计停机风险分档。

    Args:
        total_downtime_min: 班次累计停机时长 (分钟)。
        planned_runtime_min: 班次理论生产时间 (分钟)。

    Returns:
        {"level": normal|warning|critical, "cum_pct": 累计占比}
    """
    if planned_runtime_min <= 0:
        return {"level": "normal", "cum_pct": 0.0, "note": "理论生产时间无效(<=0)"}
    pct = total_downtime_min / planned_runtime_min * 100.0
    if pct >= CUM_CRITICAL_PCT:
        level = "critical"
    elif pct >= CUM_WARNING_PCT:
        level = "warning"
    else:
        level = "normal"
    return {"level": level, "cum_pct": round(pct, 2)}


def _event_duration_sec(event: dict[str, Any], now: datetime) -> float:
    """事件停机时长 (秒)。进行中停机 (end_time 空) 按 now - start_time 折算。"""
    end = event.get("end_time")
    start = event.get("start_time")
    if end is None and isinstance(start, datetime):
        return max(0.0, (now - start).total_seconds())
    dur_min = event.get("duration_min")
    if dur_min is not None:
        return float(dur_min) * 60.0
    if isinstance(start, datetime) and isinstance(end, datetime):
        return max(0.0, (end - start).total_seconds())
    return 0.0


_ACTION_HINTS = {
    "warning": "启动预警点检：记录停机根因，统计本班频次，防止恶化。",
    "major": "重大停机：已直接损失 ≥1 件产能，必须触发异常改善流程 (8D/快速改善)，"
             "并评估是否需要人工触发动态重排 (dynamic-reschedule)。",
    "severe": "严重失控：产出断层、批量产能缺口，立即升级处理；确认恢复时间后"
              "人工触发动态重排更新日/周计划，评估交付延期风险。",
}


def assess(
    events: list[dict[str, Any]],
    takt_map: dict[str, float],
    shift_stats: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """综合评估：单次停机分档 + 同工位重复预警升级 + 班次累计分档。

    Args:
        events: 停机事件列表，每项含 machine_id / line_id / start_time /
                end_time (None=进行中) / duration_min / reason_detail 等。
        takt_map: {machine_id 或 line_id: 节拍秒}。查不到节拍的事件跳过并记录。
        shift_stats: 班次累计统计，每项含 machine_id / total_downtime_min /
                     planned_runtime_min。
        now: 当前时间 (进行中停机折算基准)，默认 datetime.now()。

    Returns:
        {"alerts": [...], "shift_alerts": [...], "skipped": [...],
         "summary": {...}}
    """
    now = now or datetime.now()
    alerts: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    # 同工位 warning+ 次数统计 (连续预警升级规则)
    station_warn_count: dict[str, int] = {}

    for ev in events:
        key = ev.get("machine_id") or ev.get("line_id") or ""
        takt = takt_map.get(key) or takt_map.get(ev.get("line_id") or "") or 0.0
        if takt <= 0:
            skipped.append({"machine_id": key, "reason": "无节拍数据"})
            continue
        duration_sec = _event_duration_sec(ev, now)
        cls = classify_single_event(duration_sec, takt)
        if cls["level"] == "normal":
            continue
        station_warn_count[key] = station_warn_count.get(key, 0) + 1
        alert = {
            "machine_id": key,
            "line_id": ev.get("line_id") or key,
            "level": cls["level"],
            "ratio_pct": cls["ratio_pct"],
            "lost_units": cls["lost_units"],
            "duration_sec": round(duration_sec, 1),
            "takt_sec": takt,
            "ongoing": ev.get("end_time") is None,
            "start_time": str(ev.get("start_time") or ""),
            "reason": ev.get("reason_detail") or ev.get("reason_code") or "",
            "category": ev.get("downtime_category") or "",
            "action": _ACTION_HINTS.get(cls["level"], ""),
        }
        alerts.append(alert)

    # 同工位窗口内 ≥2 次 warning+ → 升级提示
    for alert in alerts:
        if station_warn_count.get(alert["machine_id"], 0) >= 2 and alert["level"] == "warning":
            alert["escalated"] = True
            alert["action"] = (
                "同工位窗口内已出现 ≥2 次预警级停机，存在连锁停线风险，"
                "按重大停机对待：" + _ACTION_HINTS["major"]
            )

    shift_alerts: list[dict[str, Any]] = []
    for st in shift_stats or []:
        cls = classify_shift_cumulative(
            float(st.get("total_downtime_min") or 0),
            float(st.get("planned_runtime_min") or 0),
        )
        if cls["level"] == "normal":
            continue
        shift_alerts.append({
            "machine_id": st.get("machine_id", ""),
            "shift_date": str(st.get("shift_date") or ""),
            "shift_name": st.get("shift_name") or "",
            "level": cls["level"],
            "cum_pct": cls["cum_pct"],
            "total_downtime_min": float(st.get("total_downtime_min") or 0),
            "action": "班次累计停机超标，OEE 下滑风险，须复盘停机 Pareto 并制定改善项。"
                      if cls["level"] == "critical"
                      else "班次累计停机进入预警区间，关注高频短停根因。",
        })

    worst_name = "normal"
    worst_rank = 0
    for a in list(alerts) + list(shift_alerts):
        rank = LEVEL_ORDER.get(a["level"], 0)
        if rank > worst_rank:
            worst_rank = rank
            worst_name = a["level"]
    return {
        "alerts": alerts,
        "shift_alerts": shift_alerts,
        "skipped": skipped,
        "summary": {
            "n_events_evaluated": len(events),
            "n_alerts": len(alerts),
            "n_shift_alerts": len(shift_alerts),
            "worst_level": worst_name,
        },
    }
