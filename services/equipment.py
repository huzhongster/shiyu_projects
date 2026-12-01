# -*- coding: utf-8 -*-
"""services.equipment —— 设备健康度 / 预测性维护（``/equipment/health`` 的 ``data``）。

## 数据源

| 用途 | 来源 | 规模 |
|---|---|---|
| 最新健康度快照 | ``mes_equipment_health`` | 79 个 ``snapshot_date`` × 16 台 = 1,264 行 |
| 台账属性（产线/类型/名称） | ``mes_equipment`` | 37 行（含 16 台在健康表里没有的工位） |
| 温度真实时序 | InfluxDB ``mes_tool_metric`` | tag ``equipment/param_code``，field ``value`` |

## 三个前端硬约束（``tools/contract_check.py`` 断言）

* ``latest[]`` 非空，每项含 ``{equipment, score, metric, current, threshold, cause, confidence}``；
  ``score`` 是 0–100、``confidence`` 是 **0–1 小数**（直接当百分比显示）。
* ``healthTrend[]`` 每项 === ``{date, score, score14}``，日期升序、两列都在 0–100。
* ``tempTrend[]`` 每项 === ``{date, value}``（可选，但页面要用）。

## 口径偏离说明（与 ``routes/api_v1/equipment_routes.py`` 旧注释不同）

旧注释写「``score`` 固定取 TQ-026、``score14`` 固定取 TQ-014」——那是 mock 时代
为了让一条折线看起来像两条而硬凑的，把两台不同设备的分数画在同一根轴上没有
可比性。本实现改为：

* ``score``   = **当日 16 台设备的平均健康度**（全厂水位）
* ``score14`` = **同一序列的 14 日滚动均值**（基线，前 13 天用已有样本截止）

单台设备的曲线走 ``focus``（默认取健康度最低的那台，即 TQ-026）。

## 阈值语义

``threshold_value`` 在这批数据里**统一是上限**（温度 45℃ / 电流 3.6A / 6σ 散布
1.2%），所以 ``exceeded = current > threshold``，``ratio = current / threshold``。
已用全部 16 台最新快照核对：只有 TQ-026（47.0 > 45.0）越限。

## 温度口径陷阱

``P-TMP`` 有双语义（TQ 轴端 ≈42℃ / PT 烘箱 ≈141℃），**禁止全库 mean**；
本模块只按 ``equipment == "TQ-026"`` 取，并对日窗口加 ``offset: -8h`` 让窗口
边界落在本地零点，``fmt_time`` 出来的日期才是本地日期。
"""
from __future__ import annotations

from typing import Any

from core.api_errors import bad_param, not_found
from core.cache import ttl_cache
from routes.api_v1.envelope import (
    as_float,
    clamp_int,
    flag,
    fmt_time,
    nn,
    now,
    round_or_none,
)
from services.series import BUCKET
from skills._shared import jac_db, jac_ts

__all__ = ["health", "TREND_DAYS", "FOCUS_EQUIPMENT"]

#: ``healthTrend`` 输出多少个交易日
TREND_DAYS = 30
#: ``focus`` 的默认设备（轴端温度缓升那台；数据里健康度最低）
FOCUS_EQUIPMENT = "TQ-026"
#: 14 日滚动均值的窗口
BASELINE_DAYS = 14


def _text(value: Any) -> str:
    return (nn(value) or "").strip()


def _unit_of(metric: str) -> str:
    """``"轴端温度 ℃"`` → ``"℃"``；用于前端坐标轴/数值后缀。"""
    parts = metric.split()
    return parts[-1] if len(parts) > 1 else ""


def _equipment_meta() -> dict[str, dict[str, Any]]:
    """``{resource_code: {name, line, type, station, status}}``（去前导空格）。"""
    try:
        rows = jac_db.query(
            "SELECT resource_code, resource_name, resource_type, line_name, station_code, status "
            "FROM mes_equipment",
            limit=100,
        )
    except Exception:  # pragma: no cover
        return {}
    return {
        _text(r.get("resource_code")): {
            "name": _text(r.get("resource_name")),
            "type": _text(r.get("resource_type")),
            "line": _text(r.get("line_name")),
            "station": _text(r.get("station_code")),
            "status": _text(r.get("status")),
        }
        for r in rows
    }


def _health_rows(snapshot: str | None = None) -> list[dict[str, Any]]:
    """按 ``snapshot_date`` 升序读全部健康度快照（1,264 行，一次读完复用）。"""
    sql = (
        "SELECT equipment_id, health_score, degrade_metric, current_value, threshold_value, "
        "       failure_window, maintain_window, root_cause_cat, confidence, snapshot_date "
        "FROM mes_equipment_health"
    )
    params: list[Any] = []
    if snapshot:
        sql += " WHERE snapshot_date = %s"
        params.append(snapshot)
    sql += " ORDER BY snapshot_date, equipment_id"
    return jac_db.query(sql, params, limit=2000)


@ttl_cache(300, name="services.equipment.rows")
def _rows_by_date() -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for raw in _health_rows():
        date = fmt_time(raw.get("snapshot_date"))
        if date:
            out.setdefault(date[:10], []).append(raw)
    return dict(sorted(out.items()))


def _encode(raw: dict[str, Any], meta: dict[str, dict[str, Any]]) -> dict[str, Any]:
    code = _text(raw.get("equipment_id"))
    extra = meta.get(code) or {}
    metric = _text(raw.get("degrade_metric"))
    current = as_float(raw.get("current_value"))
    threshold = as_float(raw.get("threshold_value"))
    ratio = round(current / threshold, 3) if current is not None and threshold else None
    return {
        "equipment": code,
        "name": extra.get("name") or code,
        "line": extra.get("line") or "",
        "type": extra.get("type") or "",
        "station": extra.get("station") or "",
        "status": extra.get("status") or "",
        "score": round_or_none(as_float(raw.get("health_score")), 1),
        "metric": metric,
        "unit": _unit_of(metric),
        "current": round_or_none(current, 2),
        "threshold": round_or_none(threshold, 2),
        "ratio": ratio,
        "exceeded": bool(current is not None and threshold and current > threshold),
        "window": _text(raw.get("failure_window")),
        "maintain": _text(raw.get("maintain_window")),
        "cause": _text(raw.get("root_cause_cat")),
        "confidence": round_or_none(as_float(raw.get("confidence")), 2),
        "date": fmt_time(raw.get("snapshot_date")),
    }


@ttl_cache(300, name="services.equipment.temp_trend")
def _temp_trend(equipment: str = FOCUS_EQUIPMENT, days: int = 90) -> list[dict[str, Any]]:
    """Influx ``mes_tool_metric`` 单设备温度日聚合（``P-TMP`` / field ``value``）。"""
    flux = f'''from(bucket: "{BUCKET}")
  |> range(start: -{clamp_int(days, 90, lo=1, hi=400)}d)
  |> filter(fn: (r) => r._measurement == "mes_tool_metric")
  |> filter(fn: (r) => r.equipment == "{equipment}" and r.param_code == "P-TMP")
  |> filter(fn: (r) => r._field == "value")
  |> aggregateWindow(every: 1d, offset: -8h, fn: mean, createEmpty: false)
  |> sort(columns: ["_time"])'''
    out: list[dict[str, Any]] = []
    try:
        for row in jac_ts.query(flux):
            date = fmt_time(row.get("_time"))
            value = as_float(row.get("_value"))
            if date and value is not None:
                out.append({"date": date[:10], "value": round(value, 2)})
    except Exception:  # pragma: no cover - 时序库不可用不该让健康度页 500
        return []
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


def health(
    *,
    snapshot_date: str | None = None,
    line: str | None = None,
    equipment_type: str | None = None,
    min_score: float | None = None,
) -> dict[str, Any]:
    """设备健康度首屏（``GET /api/v1/equipment/health``）。

    Args:
        snapshot_date: 取哪一天的快照（``YYYY-MM-DD``），缺省最新（2026-11-12）。
        line: 产线过滤（``总装-车门线`` 等）。
        equipment_type: 资源类型过滤（``工具 / 工位 / 设备``）。
        min_score: 只保留健康度 **≤** 该值的设备（看坏设备用）。
    """
    rows_by_date = _rows_by_date()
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
    temp = _temp_trend(focus_code)
    scores = [x["score"] for x in latest if x["score"] is not None]
    return {
        "snapshotDate": date,
        "dates": list(rows_by_date)[-TREND_DAYS:],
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
            "snapshots": len(rows_by_date),
            "min": round(min(scores), 1) if scores else None,
            "max": round(max(scores), 1) if scores else None,
            "avg": round(sum(scores) / len(scores), 1) if scores else None,
            "exceeded": sum(1 for x in latest if x["exceeded"]),
            "causes": sorted({x["cause"] for x in latest if x["cause"]}),
            "lines": sorted({x["line"] for x in latest if x["line"]}),
        },
        "generatedAt": fmt_time(now()),
    }
