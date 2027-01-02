# -*- coding: utf-8 -*-
"""services.equipment —— 设备健康度 / 预测性维护（``/equipment/health`` 的 ``data``）。

## 数据源

| 用途 | 来源 | 规模 |
|---|---|---|
| 最新健康度快照 | ``mes_equipment_health`` | 79 个 ``snapshot_date`` × 100 台 = 7,900 行 |
| 台账属性（区域/类型/名称） | ``mes_equipment`` | 113 行（100 台设备 + 13 个工艺工位） |
| 温度真实时序 | ``mes_equipment_health.current_value`` 逐日快照（重点设备） |

## 健康度评分 health-v1

``health_score`` 由 ``skills/_shared/jac_health_score.py`` 计算并回填：

``health = 0.60 × 阈值余量分 + 0.25 × 趋势分 + 0.15 × 故障窗口分``

分档统一为 ``>=85 正常 / 70–84.9 关注 / 55–69.9 预警 / <55 故障``。
``confidence`` 是判断置信度，不参与评分；故障窗口、维护窗口和根因是解释依据。
详情见 ``docs/健康度评分模型.md``。

## 三个前端硬约束（``tools/contract_check.py`` 断言）

* ``latest[]`` 非空，每项含 ``{equipment, score, metric, current, threshold, cause, confidence}``；
  ``score`` 是 0–100、``confidence`` 是 **0–1 小数**（直接当百分比显示）。
* ``healthTrend[]`` 每项 === ``{date, score, score14}``，日期升序、两列都在 0–100。
* ``tempTrend[]`` 每项 === ``{date, value}``（可选，但页面要用）。

## 口径偏离说明（与 ``routes/api_v1/equipment_routes.py`` 旧注释不同）

旧注释写「``score`` 固定取某台设备」——那是旧版 mock 时代
为了让一条折线看起来像两条而硬凑的，把两台不同设备的分数画在同一根轴上没有
可比性。本实现改为：

* ``score``   = **当日 100 台涂装设备的平均健康度**（全厂水位）
* ``score14`` = **同一序列的 14 日滚动均值**（基线，前 13 天用已有样本截止）

单台设备的曲线走 ``focus``（默认取健康度最低的那台；S5 故事里是 EAU102）。

## 阈值语义

``threshold_value`` 在这批数据里**统一是上限**（轴承温度 75℃ / 振动 4.5 mm/s），
所以 ``exceeded = current > threshold``，``ratio = current / threshold``。
S5 故事里 EAU102 的轴承温度由 62℃ 缓升至 78℃，末段越限。

## 温度口径

``tempTrend`` 直接投影重点设备的 ``current_value`` 逐日快照（EAU102 即轴承温度），
与同表的 ``threshold_value`` 同源同单位。采集原始温度在 TDengine
（``st_equip_metric.temp_c``），需要秒级曲线请走 ``/ts/samples``，
不要拿两种口径的日均值互相校验。
"""
from __future__ import annotations

import json
from datetime import date as date_cls, timedelta
from typing import Any

from core.api_errors import bad_param, not_found
from core.cache import ttl_cache
from routes.api_v1.envelope import (
    as_float,
    flag,
    fmt_time,
    nn,
    now,
    round_or_none,
)
from dao import base as dao_base
from skills._shared import jac_db, jac_health_score as health_model

__all__ = ["health", "snapshot_map", "ledger_stats", "TREND_DAYS", "FOCUS_EQUIPMENT"]

#: ``healthTrend`` 输出多少个交易日
TREND_DAYS = 30
#: ``focus`` 的默认设备（轴承温度缓升那台；数据里健康度最低）
FOCUS_EQUIPMENT = "SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1"
#: 14 日滚动均值的窗口
BASELINE_DAYS = 14


def _text(value: Any) -> str:
    return (nn(value) or "").strip()


def _unit_of(metric: str) -> str:
    """``"轴承温度 ℃"`` → ``"℃"``；用于前端坐标轴/数值后缀。"""
    parts = metric.split()
    return parts[-1] if len(parts) > 1 else ""


def _equipment_meta() -> dict[str, dict[str, Any]]:
    """``{equipment_id: {name, line, type, station, status}}``（去前导空格）。"""
    try:
        rows = jac_db.query(
            "SELECT equipment_id, device_name, resource_type, line_name, area_name, status "
            "FROM mes_equipment",
            limit=300,
        )
    except Exception:  # pragma: no cover
        return {}
    return {
        _text(r.get("equipment_id")): {
            "name": _text(r.get("device_name")),
            "type": _text(r.get("resource_type")),
            "line": _text(r.get("line_name")),
            "station": _text(r.get("area_name")),
            "status": _text(r.get("status")),
        }
        for r in rows
    }


def _health_rows(snapshot: str | None = None, *, table: str = "mes_equipment_health") -> list[dict[str, Any]]:
    """按 ``snapshot_date`` 升序读健康度快照；MES 与归档快照字段一致。"""
    if table not in ("mes_equipment_health", "jac_health_score_snapshot"):
        raise ValueError(f"非法健康快照表 {table!r}")
    cols = (
        "equipment_id, health_score, score_margin, score_trend, score_window, "
        "score_legacy, score_version, degrade_metric, current_value, threshold_value, "
        "failure_window, maintain_window, root_cause_cat, confidence, snapshot_date"
    )
    if table == "jac_health_score_snapshot":
        cols += ", breakdown"
    sql = f"SELECT {cols} FROM {table}"
    params: list[Any] = []
    if snapshot:
        sql += " WHERE snapshot_date = %s"
        params.append(snapshot)
    sql += " ORDER BY snapshot_date, equipment_id"
    if table == "jac_health_score_snapshot":
        return dao_base.query(sql, params, limit=10000)
    return jac_db.query(sql, params, limit=10000)


def _group_health_rows(table: str) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for raw in _health_rows(table=table):
        date = fmt_time(raw.get("snapshot_date"))
        if date:
            out.setdefault(date[:10], []).append(raw)
    return dict(sorted(out.items()))


@ttl_cache(300, name="services.equipment.rows.mes")
def _rows_by_date_mes() -> dict[str, list[dict[str, Any]]]:
    return _group_health_rows("mes_equipment_health")


@ttl_cache(300, name="services.equipment.rows.archive")
def _rows_by_date_archive() -> dict[str, list[dict[str, Any]]]:
    try:
        return _group_health_rows("jac_health_score_snapshot")
    except Exception:  # noqa: BLE001 - 未建归档表/空表时回退 MES
        return {}


def _rows_by_date() -> dict[str, list[dict[str, Any]]]:
    """归档表有数据时优先读归档，否则回退 MES 日快照。"""
    archive = _rows_by_date_archive()
    return archive or _rows_by_date_mes()


def _breakdown_of(raw: dict[str, Any], score: float | None) -> dict[str, Any] | None:
    """把回填的三项分恢复成前端可直接画图的结构；旧库缺列时返回 None。"""
    margin = as_float(raw.get("score_margin"))
    trend = as_float(raw.get("score_trend"))
    window = as_float(raw.get("score_window"))
    if margin is None and trend is None and window is None:
        return None
    weights = dict(health_model.WEIGHTS)
    margin = margin or 0.0
    trend = trend or 0.0
    window = window or 0.0
    ratio = health_model.threshold_ratio(raw.get("current_value"), raw.get("threshold_value"))
    margin_status = health_model.margin_score_from_ratio(ratio)[1]
    return {
        "version": _text(raw.get("score_version")) or health_model.MODEL_VERSION,
        "weights": weights,
        "margin": {
            "score": round(margin, 1), "ratio": round(ratio, 4) if ratio is not None else None,
            "weighted": round(margin * weights["margin"], 2), "status": margin_status,
        },
        "trend": {"score": round(trend, 1), "weighted": round(trend * weights["trend"], 2)},
        "window": {"score": round(window, 1), "weighted": round(window * weights["window"], 2)},
        "total": round_or_none(score, 1),
    }


def _ratio_history(code: str, rows_by_date: dict[str, list[dict[str, Any]]],
                   until: str) -> list[float]:
    out: list[float] = []
    for day, rows in sorted(rows_by_date.items()):
        if day > until:
            break
        row = next((r for r in rows if _text(r.get("equipment_id")) == code), None)
        if not row:
            continue
        ratio = health_model.threshold_ratio(row.get("current_value"), row.get("threshold_value"))
        if ratio is not None:
            out.append(ratio)
    return out


def _stored_breakdown(raw: dict[str, Any]) -> dict[str, Any] | None:
    """解析归档快照 breakdown JSON（旧数据/ MES 行返回 None）。"""
    value = raw.get("breakdown")
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _encode(raw: dict[str, Any], meta: dict[str, dict[str, Any]]) -> dict[str, Any]:
    code = _text(raw.get("equipment_id"))
    extra = meta.get(code) or {}
    metric = _text(raw.get("degrade_metric"))
    current = as_float(raw.get("current_value"))
    threshold = as_float(raw.get("threshold_value"))
    ratio = round(current / threshold, 3) if current is not None and threshold else None
    score = round_or_none(as_float(raw.get("health_score")), 1)
    asof = fmt_time(raw.get("snapshot_date"))[:10]
    window_state, window = health_model.window_state(raw.get("failure_window"), asof)
    breakdown = _breakdown_of(raw, score)
    stored_bd = _stored_breakdown(raw)
    if isinstance(stored_bd, dict):
        if breakdown is None and all(k in stored_bd for k in ("margin", "trend", "window")):
            breakdown = dict(stored_bd)
        elif breakdown is not None:
            for key, val in stored_bd.items():
                if key not in ("margin", "trend", "window", "total", "weights", "version"):
                    breakdown[key] = val
    if breakdown:
        breakdown["window"].update({
            "state": window_state,
            "start": window.get("start"),
            "end": window.get("end"),
            "predictive": bool(window.get("predictive")),
        })
    mask = {}
    if isinstance(breakdown, dict) and isinstance(breakdown.get("mask"), dict):
        mask = dict(breakdown["mask"])
    elif isinstance(stored_bd, dict) and isinstance(stored_bd.get("mask"), dict):
        mask = dict(stored_bd["mask"])
    return {
        "equipment": code,
        "name": extra.get("name") or code,
        "line": extra.get("line") or "",
        "type": extra.get("type") or "",
        "station": extra.get("station") or "",
        "status": extra.get("status") or "",
        "score": score,
        "scoreBand": health_model.band_of(score),
        "scoreVersion": _text(raw.get("score_version")) or None,
        "scoreLegacy": round_or_none(as_float(raw.get("score_legacy")), 1),
        "scoreBreakdown": breakdown,
        "metric": metric,
        "unit": _unit_of(metric),
        "current": round_or_none(current, 2),
        "threshold": round_or_none(threshold, 2),
        "ratio": ratio,
        "exceeded": bool(current is not None and threshold and current > threshold),
        "window": _text(raw.get("failure_window")),
        "windowState": window_state,
        "windowStart": window.get("start"),
        "windowEnd": window.get("end"),
        "windowDays": window.get("days"),
        "predictive": bool(window.get("predictive")),
        "maintain": _text(raw.get("maintain_window")),
        "cause": _text(raw.get("root_cause_cat")),
        "confidence": round_or_none(as_float(raw.get("confidence")), 2),
        "productionStatus": _text(mask.get("productionStatus")) or "production",
        "maskReason": _text(mask.get("maskReason")) or None,
        "maskSource": _text(mask.get("maskSource")) or None,
        "maskConfidence": round_or_none(as_float(mask.get("maskConfidence")), 2),
        "transitionBuffer": bool(mask.get("transitionBuffer")),
        "usedFallbackMetric": bool(mask.get("usedFallbackMetric")),
        "activeSamples": mask.get("activeSamples"),
        "excludedSamples": mask.get("excludedSamples"),
        "maskVersion": _text(mask.get("maskVersion")) or None,
        "evaluationVersion": _text(mask.get("evaluationVersion")) or None,
        "calendarSource": _text(mask.get("calendarSource")) or None,
        "manualOverride": (
            mask.get("manualOverride") if isinstance(mask.get("manualOverride"), dict) else None
        ),
        "sustainedExceeded": mask.get("sustainedExceeded"),
        "exceededDurationMinutes": mask.get("exceededDurationMinutes"),
        "date": asof,
    }


def _score_series(code: str, rows_by_date: dict[str, list[dict[str, Any]]],
                  until: str, limit: int = 7) -> list[dict[str, Any]]:
    """单设备截至某快照日的健康分序列（用于表格 sparkline / 抽屉）。"""
    out = []
    for day, rows in sorted(rows_by_date.items()):
        if day > until:
            break
        row = next((r for r in rows if _text(r.get("equipment_id")) == code), None)
        if not row:
            continue
        score = as_float(row.get("health_score"))
        if score is not None:
            out.append({"date": day, "score": round(score, 1)})
    return out[-limit:]


def snapshot_map() -> dict[str, list[dict[str, Any]]]:
    """只读快照映射 ``{YYYY-MM-DD: [raw health rows]}``（供 PdM 总览复用）。"""
    return _rows_by_date()


def ledger_stats() -> dict[str, Any]:
    """台账资源统计：100 台设备 + 13 个工位 + 在用数量。"""
    meta = _equipment_meta()
    active = [x for x in meta.values() if (x.get("status") or "") == "在用"]
    devices = [x for x in active if (x.get("type") or "") == "设备"]
    stations = [x for x in active if (x.get("type") or "") == "工位"]
    return {
        "ledgerActive": len(active),
        "monitoredDevices": len(devices),
        "stations": len(stations),
        "unmonitoredStations": len(stations),
    }


@ttl_cache(300, name="services.equipment.temp_trend")
def _temp_trend(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """重点设备的退化指标日值 ``[{date, value}]``（由健康度快照直接投影）。

    Note:
        温度原始读数在 TDengine（``st_equip_metric.temp_c``），但健康度页要看的是
        “观测值 vs 阈值”的相对位置，而阈值就在 ``mes_equipment_health`` 里。
        用同一行的 ``current_value`` 逐日投影，跟 ``threshold_value`` 同源同单位，
        画在同一根轴上才有可比性；跳库取温度会引入“日聚合口径 vs 快照口径”的
        第二次偏差，也会让本页多一个 503 风险点。
    """
    out: list[dict[str, Any]] = []
    for item in history:
        date = _text(item.get("date"))
        value = as_float(item.get("value"))
        if date and value is not None:
            out.append({"date": date[:10], "value": round(value, 2)})
    return out


def _health_trend(rows_by_date: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """``[{date, score, score14}]``：全厂日均 + 14 日滚动均值。"""
    series: list[dict[str, Any]] = []
    for date, rows in rows_by_date.items():
        scores = [as_float(r.get("health_score")) for r in rows]
        scores = [x for x in scores if x is not None]
        if scores:
            series.append({"date": date, "score": round(sum(scores) / len(scores), 1)})
    for i, item in enumerate(series):
        window = series[max(0, i - BASELINE_DAYS + 1) : i + 1]
        item["score14"] = round(sum(x["score"] for x in window) / len(window), 1)
    return series[-TREND_DAYS:]


def _production_calendar(
    selected: str,
    rows_by_date: dict[str, list[dict[str, Any]]],
    meta: dict[str, dict[str, Any]],
    *,
    days: int = 14,
    line_name: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """最近 N 个自然日的生产日/非生产日摘要（含手动覆盖标记，只用于展示）。"""
    try:
        day = date_cls.fromisoformat(str(selected)[:10])
    except ValueError:
        return [], None
    line = _text(line_name) or next(
        (item.get("line") for item in meta.values() if item.get("line")), ""
    )
    try:
        from services import production_calendar as pc  # noqa: PLC0415
        from services import production_mask as pm  # noqa: PLC0415

        rules = pm.load_rules()
        # 若所选日正是最后一个有快照的日期、且当天已因“全厂非生产”重算清空，
        # 日历仍向前对齐到今天，确保用户能看到刚设置的当天覆盖。
        end_day = day
        try:
            last_snapshot = max(rows_by_date) if rows_by_date else ""
            today_day = now().date()
            if (last_snapshot and day.isoformat() == str(last_snapshot)[:10]
                    and day < today_day
                    and (today_day - day).days < max(1, int(days))):
                end_day = today_day
        except Exception:  # noqa: BLE001
            end_day = day
        start_day = end_day - timedelta(days=max(1, int(days)) - 1)
        all_overrides = pc.load_active_overrides(start_day, end_day)
        by_day: dict[str, list[dict[str, Any]]] = {}
        for row in all_overrides:
            row_day = fmt_time(row.get("day"))[:10] if row.get("day") is not None else ""
            if row_day:
                by_day.setdefault(row_day, []).append(row)
        out: list[dict[str, Any]] = []
        for offset in range(max(1, int(days)) - 1, -1, -1):
            d = end_day - timedelta(days=offset)
            day_key = d.isoformat()
            day_overrides = by_day.get(day_key) or []
            view = pm.calendar_view(
                {"line_name": line}, d, rules=rules, overrides=day_overrides,
            )
            known = bool(view.get("known"))
            prod = bool(view.get("production_day")) if known else None
            source = _text(view.get("calendar_source")) or ("mes_calendar" if known else "fail_open")
            override = view.get("override") if isinstance(view.get("override"), dict) else None
            if prod is None:
                mask_reason = "calendar_unavailable"
            elif not prod:
                mask_reason = "manual_nonprod" if source == "manual_override" else "scheduled_nonprod"
            else:
                mask_reason = None
            scopes = sorted({
                _text(row.get("scope")) for row in day_overrides if _text(row.get("scope"))
            })
            out.append({
                "date": day_key,
                "productionDay": prod,
                "known": known,
                "calendarKnown": known,
                "shifts": list(view.get("shifts") or []),
                "hasSnapshot": day_key in rows_by_date,
                "maskReason": mask_reason,
                "calendarSource": source,
                "manualOverride": override,
                "overrideCount": len(day_overrides),
                "overrideScopes": scopes,
            })
        snapshot = next((x for x in out if x["date"] == day.isoformat()), None)
        return out, snapshot
    except Exception:  # noqa: BLE001 - 生产日历只读展示，失败 fail-open 不阻断健康页
        return [], None


def health(
    *,
    snapshot_date: str | None = None,
    line: str | None = None,
    equipment_type: str | None = None,
    min_score: float | None = None,
    prefer_archive: bool = True,
    include_calendar: bool = True,
) -> dict[str, Any]:
    """设备健康度首屏（``GET /api/v1/equipment/health``）。

    Args:
        snapshot_date: 取哪一天的快照（``YYYY-MM-DD``），缺省最新（2026-11-12）。
        line: 产线过滤（``涂装车间``）。
        equipment_type: 资源类型过滤（``设备 / 工位``）。
        min_score: 只保留健康度 **≤** 该值的设备（看坏设备用）。
    """
    archive_rows = _rows_by_date_archive() if prefer_archive else {}
    rows_by_date = archive_rows or _rows_by_date_mes()
    if not rows_by_date:
        raise not_found("设备健康度快照为空")
    want_date = _text(snapshot_date)[:10] or None
    if want_date and want_date not in rows_by_date:
        raise bad_param(
            f"快照日 {want_date} 不存在",
            detail={"known": list(rows_by_date)[-5:]},
        )
    date = want_date or list(rows_by_date)[-1]

    meta = _equipment_meta()
    latest = [_encode(r, meta) for r in rows_by_date[date]]
    for item in latest:
        item["date"] = date

    want_line = _text(line) or None
    want_type = _text(equipment_type) or None
    if want_line:
        lines = sorted({x["line"] for x in latest if x["line"]})
        if want_line not in lines:
            raise bad_param(f"未知产线 {want_line}", detail={"known": lines})
    latest = [
        x
        for x in latest
        if (want_line is None or x["line"] == want_line)
        and (want_type is None or x["type"] == want_type)
        and (min_score is None or (x["score"] is not None and x["score"] <= float(min_score)))
    ]
    if not latest:
        raise not_found("筛选条件下没有设备", hint="放宽 line / equipment_type / min_score")

    latest.sort(key=lambda x: (x["score"] if x["score"] is not None else 100, x["equipment"]))
    for item in latest:
        series = _score_series(item["equipment"], rows_by_date, date)
        item["scoreHistory"] = series
        item["scoreDelta1d"] = (
            round(series[-1]["score"] - series[-2]["score"], 1) if len(series) >= 2 else None
        )
        ratios = _ratio_history(item["equipment"], rows_by_date, date)
        trend_score, slope, points, trend_status = health_model.trend_score_from_series(ratios)
        if item.get("scoreBreakdown"):
            item["scoreBreakdown"]["trend"].update({
                "score": round(trend_score, 1),
                "slopePerDay": round(slope, 6),
                "points": points,
                "status": trend_status,
                "weighted": round(trend_score * health_model.WEIGHTS["trend"], 2),
            })
    focus = latest[0]
    focus_code = focus["equipment"] or FOCUS_EQUIPMENT
    focus_history = [
        {
            "date": d,
            "score": round_or_none(
                as_float(next((r.get("health_score") for r in rows if _text(r.get("equipment_id")) == focus_code), None)),
                1,
            ),
            "value": round_or_none(
                as_float(next((r.get("current_value") for r in rows if _text(r.get("equipment_id")) == focus_code), None)),
                2,
            ),
        }
        for d, rows in list(rows_by_date.items())[-TREND_DAYS:]
    ]
    focus_history = [x for x in focus_history if x["score"] is not None]

    trend = _health_trend(rows_by_date)
    temp = _temp_trend(focus_history)
    scores = [x["score"] for x in latest if x["score"] is not None]
    # 当日覆盖率：快照行数 / 台账设备数（不受 line / type 筛选影响，看“今天算了多少台”）
    scored = len(rows_by_date.get(date) or [])
    expected = sum(1 for meta_item in meta.values() if (meta_item.get("type") or "") == "设备")
    if expected <= 0:
        expected = scored
    coverage = {
        "scored": scored,
        "expected": expected,
        "ratio": round(scored / expected, 4) if expected else None,
    }
    try:
        age_days = (now().date() - date_cls.fromisoformat(date)).days
    except ValueError:
        age_days = None
    mask_timeline = []
    for day_key, raw_rows in rows_by_date.items():
        for raw_row in raw_rows:
            bd = _stored_breakdown(raw_row) or {}
            mask = bd.get("mask") if isinstance(bd.get("mask"), dict) else {}
            if mask:
                mask_timeline.append({
                    "date": day_key,
                    "maskVersion": mask.get("maskVersion"),
                    "evaluationVersion": bd.get("evaluationVersion") or mask.get("evaluationVersion"),
                })
                break
    production_calendar: list[dict[str, Any]] = []
    snapshot_production: dict[str, Any] | None = None
    if include_calendar:
        production_calendar, snapshot_production = _production_calendar(
            date, rows_by_date, meta, line_name=want_line,
        )
    return {
        "source": "health_snapshot" if archive_rows else "mes",
        "snapshotDate": date,
        "freshness": {"ageDays": age_days, "stale": bool(age_days is not None and age_days > 2)},
        "dates": list(rows_by_date),
        "maskTimeline": mask_timeline,
        "productionCalendar": production_calendar,
        "snapshotProduction": snapshot_production,
        "latest": latest,
        "healthTrend": trend,
        "tempTrend": temp,
        "focus": {**focus, "history": focus_history, "tempTrend": temp, "trend": trend},
        "thresholds": {
            "temp": focus["threshold"],
            "tempUnit": focus["unit"] or "℃",
            "unit": focus["unit"],
        },
        "stats": {
            "equipment": len(latest),
            "coverage": coverage,
            "snapshots": len(rows_by_date),
            "min": round(min(scores), 1) if scores else None,
            "max": round(max(scores), 1) if scores else None,
            "avg": round(sum(scores) / len(scores), 1) if scores else None,
            "exceeded": sum(1 for x in latest if x["exceeded"]),
            "windows": sum(1 for x in latest if x["windowState"] in ("active", "predictive")),
            "bands": {
                band: sum(1 for x in latest if x["scoreBand"] == band)
                for band in ("normal", "watch", "warning", "fault", "unknown")
            },
            "causes": sorted({x["cause"] for x in latest if x["cause"]}),
            "lines": sorted({x["line"] for x in latest if x["line"]}),
        },
        "generatedAt": fmt_time(now()),
    }
