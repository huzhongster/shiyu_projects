# -*- coding: utf-8 -*-
"""质量运营服务：EOL 终检、拧紧、焊接、涂胶。

与 ``quality_service``（按表/列算 Cpk）不同，这一层回答的是**业务问题**：

* EOL：首测通过率 / 最终良率 / 复测恢复 / NG 测试项 Pareto；
* 拧紧：按包 + 拧紧点区分首测与末次，定位高返工位置；
* 焊接：把 ``Pack_Welding`` 参数与 ``Pack_WeldingTest`` 结果关联到包；
* 涂胶：参数分布与规格限错配提示（旧规格限与真实量纲不一致，不直接判 NG）。

所有查询只读、带时间窗；返回结构给前端直接渲染，不返回 SQL 文本。
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from collections import defaultdict
from typing import Any

from core import ts_source
from core.api_errors import ApiError, ErrorCode
from services import data_service, spec_store

MAX_ROWS = 20000
DEFAULT_WINDOW = "-30d"
_FILTER_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,60}$")


# --------------------------------------------------------------------------- #
# 基础设施
# --------------------------------------------------------------------------- #
def _query(sql: str, limit: int = MAX_ROWS) -> list[dict[str, Any]]:
    if not data_service.available():
        raise ApiError(ErrorCode.STORE_UNAVAILABLE, "数据库不可用", hint="检查 config/db_config.json")
    result = data_service.kernel().query(sql, max_rows=limit)
    if not result.ok:
        raise ApiError(
            ErrorCode.INTERNAL,
            "质量运营取数失败",
            detail=str(result.message)[:500],
            hint="检查表名/时间窗/只读权限",
        )
    return result.as_dicts()


def _window(window: str = "", start: str = "", stop: str = "") -> dict[str, Any]:
    if str(start or "").strip() or str(stop or "").strip():
        begin, end = ts_source.resolve_window(start=start, stop=stop, default=DEFAULT_WINDOW)
    else:
        begin, end = ts_source.resolve_window(
            window=str(window or DEFAULT_WINDOW), default=DEFAULT_WINDOW
        )
    seconds = max(0.0, (end - begin).total_seconds())
    return {
        "start": ts_source._sql_time(begin),
        "stop": ts_source._sql_time(end),
        "seconds": round(seconds, 1),
        "hours": round(seconds / 3600.0, 2),
        "days": round(seconds / 86400.0, 2),
    }


def _q(value: Any) -> str:
    return str(value or "").replace("'", "''")


def _filter(value: Any, name: str) -> str:
    text = str(value or "").strip()
    if text and not _FILTER_RE.match(text):
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"{name} 参数不合法：{text}",
            hint="只允许字母、数字、下划线、点和短横线",
        )
    return text


def _rate(part: int | float, total: int | float) -> float | None:
    if not total:
        return None
    return round(float(part) / float(total), 6)


def _num(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = max(0.0, min(1.0, q)) * (len(ordered) - 1)
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    fraction = pos - low
    return ordered[low] * (1.0 - fraction) + ordered[high] * fraction


def _stats(values: list[float]) -> dict[str, Any]:
    numbers = [value for value in values if value is not None]
    if not numbers:
        return {"n": 0, "mean": None, "min": None, "max": None, "p5": None, "p50": None, "p95": None}
    return {
        "n": len(numbers),
        "mean": round(sum(numbers) / len(numbers), 4),
        "min": round(min(numbers), 4),
        "max": round(max(numbers), 4),
        "p5": round(_quantile(numbers, 0.05) or 0.0, 4),
        "p50": round(_quantile(numbers, 0.50) or 0.0, 4),
        "p95": round(_quantile(numbers, 0.95) or 0.0, 4),
    }


def _result_ok(value: Any) -> bool:
    return str(value or "").strip().upper() in ("OK", "PASS", "合格", "TRUE", "1")


def _result_ng(value: Any) -> bool:
    return str(value or "").strip().upper() in ("NG", "FAIL", "不合格", "FALSE", "2")


def _date_of(value: Any) -> str:
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if value:
        return str(value)[:10]
    return ""


def _time_of(value: Any) -> dt.datetime:
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, dt.date):
        return dt.datetime.combine(value, dt.time())
    try:
        return dt.datetime.fromisoformat(str(value).replace("T", " ")[:19])
    except (TypeError, ValueError):
        return dt.datetime.min


def _detail_items(raw: Any) -> list[dict[str, Any]]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []


def _window_filter(column: str, window: dict[str, Any]) -> str:
    return f"{column} >= '{window['start']}' AND {column} <= '{window['stop']}'"


# --------------------------------------------------------------------------- #
# EOL 终检
# --------------------------------------------------------------------------- #
def eol_quality(
    *,
    window: str = "",
    start: str = "",
    stop: str = "",
    station: str = "",
    product: str = "",
    work_order: str = "",
) -> dict[str, Any]:
    """EOL 首测/最终/复测与 NG 测试项。

    首测 = 同一 ``BatteryPackCode`` 在本窗口内按 ``StartTime, Id`` 的第一条；
    最终 = 同包最后一条。窗口边界会把同一包拆到两个窗口的情况视为两个包，
    页面会显示窗口，避免把跨窗包误读。
    """
    win = _window(window, start, stop)
    station = _filter(station, "station")
    product = _filter(product, "product")
    work_order = _filter(work_order, "work_order")
    conditions = ["e.IsDeleted = 0", _window_filter("e.EndTime", win)]
    if station:
        conditions.append(f"e.StationCode = '{_q(station)}'")
    if product:
        conditions.append(
            "COALESCE(NULLIF(e.BatteryPackType, ''), p.BatteryPackType) = "
            f"'{_q(product)}'"
        )
    if work_order:
        conditions.append(
            "COALESCE(NULLIF(e.WorkOrder, ''), p.WorkOrderCode) = "
            f"'{_q(work_order)}'"
        )
    where = " AND ".join(conditions)
    rows = _query(
        "SELECT e.Id, e.BatteryPackCode, e.TestResult, e.StartTime, e.EndTime, "
        "COALESCE(NULLIF(e.WorkOrder, ''), p.WorkOrderCode, '') AS WorkOrder, "
        "COALESCE(NULLIF(e.BatteryPackType, ''), p.BatteryPackType, '') AS BatteryPackType, "
        "e.StationCode, e.ProgramNo, e.Channel, e.TestDetail "
        "FROM Pack_TestEOL e "
        "LEFT JOIN Pack_BatteryPackInfo p "
        "ON p.BatteryPackCode = e.BatteryPackCode AND p.IsDeleted = 0 "
        f"WHERE {where}"
    )

    by_pack: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        code = str(row.get("BatteryPackCode") or "").strip()
        if code:
            by_pack[code].append(row)

    first_ok = first_ng = final_ok = final_ng = 0
    retest_packs = 0
    recovery_ok = recovery_ng = 0
    pack_first: dict[str, dict[str, Any]] = {}
    pack_last: dict[str, dict[str, Any]] = {}
    for code, items in by_pack.items():
        # 「最终一条」必须按完成时间排序：窗口过滤和日趋势都用 EndTime，
        # 用 StartTime 会让重叠测试的末条判反（实测 2/4005 包）。
        items.sort(
            key=lambda row: (
                _time_of(row.get("EndTime") or row.get("StartTime")),
                int(row.get("Id") or 0),
            )
        )
        first = items[0]
        last = items[-1]
        pack_first[code] = first
        pack_last[code] = last
        if len(items) > 1:
            retest_packs += 1
        if _result_ok(first.get("TestResult")):
            first_ok += 1
        else:
            first_ng += 1
        if _result_ok(last.get("TestResult")):
            final_ok += 1
        else:
            final_ng += 1
        if not _result_ok(first.get("TestResult")) and _result_ok(last.get("TestResult")):
            recovery_ok += 1
        elif not _result_ok(first.get("TestResult")) and not _result_ok(last.get("TestResult")):
            recovery_ng += 1

    ng_rows = [row for row in rows if _result_ng(row.get("TestResult"))]
    ng_tests = len(ng_rows)

    # 日趋势：测试量、NG 量、首测/最终按各自发生日归集。
    daily: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"tests": 0, "ngTests": 0, "packs": set(), "firstOk": 0, "firstNg": 0, "finalOk": 0, "finalNg": 0}
    )
    for row in rows:
        day = _date_of(row.get("EndTime") or row.get("StartTime"))
        if not day:
            continue
        bucket = daily[day]
        bucket["tests"] += 1
        if _result_ng(row.get("TestResult")):
            bucket["ngTests"] += 1
        if row.get("BatteryPackCode"):
            bucket["packs"].add(str(row["BatteryPackCode"]))
    for code, first in pack_first.items():
        day = _date_of(first.get("EndTime") or first.get("StartTime"))
        if day in daily:
            if _result_ok(first.get("TestResult")):
                daily[day]["firstOk"] += 1
            else:
                daily[day]["firstNg"] += 1
    for code, last in pack_last.items():
        day = _date_of(last.get("EndTime") or last.get("StartTime"))
        if day in daily:
            if _result_ok(last.get("TestResult")):
                daily[day]["finalOk"] += 1
            else:
                daily[day]["finalNg"] += 1
    trend = []
    for day in sorted(daily):
        bucket = daily[day]
        first_total = bucket["firstOk"] + bucket["firstNg"]
        final_total = bucket["finalOk"] + bucket["finalNg"]
        trend.append(
            {
                "date": day,
                "tests": bucket["tests"],
                "ngTests": bucket["ngTests"],
                "packs": len(bucket["packs"]),
                "firstOk": bucket["firstOk"],
                "firstNg": bucket["firstNg"],
                "finalOk": bucket["finalOk"],
                "finalNg": bucket["finalNg"],
                "fpy": _rate(bucket["firstOk"], first_total),
                "finalYield": _rate(bucket["finalOk"], final_total),
            }
        )

    # NG 测试项 Pareto：TestDetail 是 JSON 数组，逐项统计失败 program。
    program_counts: dict[str, dict[str, Any]] = {}
    for row in ng_rows:
        items = [item for item in _detail_items(row.get("TestDetail")) if not _result_ok(item.get("result"))]
        if not items:
            key = "未解析的测试项"
            entry = program_counts.setdefault(key, {"program": key, "description": key, "count": 0, "packs": set()})
            entry["count"] += 1
            if row.get("BatteryPackCode"):
                entry["packs"].add(str(row["BatteryPackCode"]))
            continue
        for item in items:
            program = str(item.get("program") or item.get("description") or "未命名测试项").strip()
            description = str(item.get("description") or program).strip()
            entry = program_counts.setdefault(
                program, {"program": program, "description": description, "count": 0, "packs": set()}
            )
            entry["count"] += 1
            if row.get("BatteryPackCode"):
                entry["packs"].add(str(row["BatteryPackCode"]))
    ng_by_program = sorted(
        (
            {**entry, "packs": len(entry["packs"])}
            for entry in program_counts.values()
        ),
        key=lambda item: (-item["count"], -item["packs"], item["program"]),
    )[:20]

    def _pareto(field: str, limit: int = 20) -> list[dict[str, Any]]:
        grouped: dict[str, dict[str, Any]] = {}
        for row in ng_rows:
            key = str(row.get(field) or "未填写").strip() or "未填写"
            entry = grouped.setdefault(key, {"key": key, "tests": 0, "packs": set()})
            entry["tests"] += 1
            if row.get("BatteryPackCode"):
                entry["packs"].add(str(row["BatteryPackCode"]))
        return sorted(
            ({"key": entry["key"], "tests": entry["tests"], "packs": len(entry["packs"])} for entry in grouped.values()),
            key=lambda item: (-item["tests"], item["key"]),
        )[:limit]

    recent_ng = []
    for row in sorted(ng_rows, key=lambda item: _time_of(item.get("EndTime") or item.get("StartTime")), reverse=True)[:15]:
        failed = [
            str(item.get("program") or item.get("description") or "未命名")
            for item in _detail_items(row.get("TestDetail"))
            if not _result_ok(item.get("result"))
        ]
        recent_ng.append(
            {
                "packCode": row.get("BatteryPackCode"),
                "testResult": row.get("TestResult"),
                "startTime": ts_source._fmt(row.get("StartTime")),
                "endTime": ts_source._fmt(row.get("EndTime")),
                "workOrder": row.get("WorkOrder") or "",
                "product": row.get("BatteryPackType") or "",
                "station": row.get("StationCode") or "",
                "programNo": row.get("ProgramNo") or "",
                "failedPrograms": failed[:8],
            }
        )

    packs = len(by_pack)
    return {
        "window": win,
        "filters": {"station": station, "product": product, "workOrder": work_order},
        "kpis": {
            "tests": len(rows),
            "packs": packs,
            "firstOk": first_ok,
            "firstNg": first_ng,
            "finalOk": final_ok,
            "finalNg": final_ng,
            "retestPacks": retest_packs,
            "ngTests": ng_tests,
            "fpy": _rate(first_ok, packs),
            "finalYield": _rate(final_ok, packs),
            "retestRate": _rate(retest_packs, packs),
            "firstNgRate": _rate(first_ng, packs),
        },
        "trend": trend,
        "ngByProgram": ng_by_program,
        "ngByProduct": _pareto("BatteryPackType"),
        "ngByWorkOrder": _pareto("WorkOrder", limit=15),
        "recentNg": recent_ng,
        "recovery": {"firstNgToOk": recovery_ok, "firstNgToNg": recovery_ng},
        "quality": {
            "empty": not rows,
            "rows": len(rows),
            "packs": packs,
            "truncated": False,
            "note": "首测=同包窗口内第一条；最终=最后一条。TestDetail 解析失败时归入「未解析的测试项」。",
        },
    }


# --------------------------------------------------------------------------- #
# 拧紧
# --------------------------------------------------------------------------- #
def screw_quality(
    *,
    window: str = "",
    start: str = "",
    stop: str = "",
    station: str = "",
    product: str = "",
) -> dict[str, Any]:
    """拧紧首测/末次与重试分布，按包 + 拧紧点去重。

    不能直接按行算合格率：同一颗螺丝可能重试多次，首测失败但末次合格。
    这里用 ``ROW_NUMBER`` 取 first/last，再按包 + ``TightenPositionId`` 聚合。
    """
    win = _window(window, start, stop)
    station = _filter(station, "station")
    product = _filter(product, "product")
    where_parts = ["s.IsDeleted = 0", _window_filter("s.FinishTime", win)]
    if station:
        where_parts.append(f"s.StationCode = '{_q(station)}'")
    if product:
        where_parts.append(f"s.BatteryPackType = '{_q(product)}'")
    where = " AND ".join(where_parts)

    raw = _query(
        "SELECT COUNT(*) AS rows, COUNT(DISTINCT s.BatteryPackCode) AS packs, "
        "COUNT(DISTINCT s.TightenPositionId) AS positions, "
        "SUM(CASE WHEN s.Result = 0 THEN 1 ELSE 0 END) AS ng_rows "
        f"FROM Pack_BatteryScrew s WHERE {where}",
        limit=1,
    )[0]
    summary = _query(
        "WITH ranked AS ("
        " SELECT s.BatteryPackCode, s.TightenPositionId, s.Result, "
        " ROW_NUMBER() OVER (PARTITION BY s.BatteryPackCode, s.TightenPositionId ORDER BY s.FinishTime, s.Id) AS rn_first, "
        " ROW_NUMBER() OVER (PARTITION BY s.BatteryPackCode, s.TightenPositionId ORDER BY s.FinishTime DESC, s.Id DESC) AS rn_last "
        f" FROM Pack_BatteryScrew s WHERE {where}"
        "), points AS ("
        " SELECT BatteryPackCode, TightenPositionId, "
        " MAX(CASE WHEN rn_first = 1 AND Result = 0 THEN 1 ELSE 0 END) AS first_ng, "
        " MAX(CASE WHEN rn_last = 1 AND Result = 0 THEN 1 ELSE 0 END) AS final_ng "
        " FROM ranked GROUP BY BatteryPackCode, TightenPositionId"
        ") SELECT COUNT(*) AS points, SUM(first_ng) AS first_ng_points, SUM(final_ng) AS final_ng_points, "
        " COUNT(DISTINCT BatteryPackCode) AS packs, "
        " COUNT(DISTINCT CASE WHEN first_ng = 1 THEN BatteryPackCode END) AS first_ng_packs, "
        " COUNT(DISTINCT CASE WHEN final_ng = 1 THEN BatteryPackCode END) AS final_ng_packs "
        "FROM points",
        limit=1,
    )[0]

    by_station = _query(
        "WITH ranked AS ("
        " SELECT s.BatteryPackCode, s.StationCode, s.Result, "
        " ROW_NUMBER() OVER (PARTITION BY s.BatteryPackCode, s.TightenPositionId ORDER BY s.FinishTime, s.Id) AS rn "
        f" FROM Pack_BatteryScrew s WHERE {where}"
        ") SELECT StationCode AS station, COUNT(*) AS points, "
        " SUM(CASE WHEN Result = 0 THEN 1 ELSE 0 END) AS ngPoints, "
        " COUNT(DISTINCT CASE WHEN Result = 0 THEN BatteryPackCode END) AS ngPacks "
        "FROM ranked WHERE rn = 1 GROUP BY StationCode ORDER BY ngPoints DESC",
        limit=50,
    )
    by_position = _query(
        "WITH ranked AS ("
        " SELECT s.BatteryPackCode, s.StationCode, s.ProcessName, s.TightenPositionId, s.Result, "
        " ROW_NUMBER() OVER (PARTITION BY s.BatteryPackCode, s.TightenPositionId ORDER BY s.FinishTime, s.Id) AS rn "
        f" FROM Pack_BatteryScrew s WHERE {where}"
        ") SELECT StationCode AS station, TightenPositionId AS position, ProcessName AS processName, "
        " COUNT(*) AS points, SUM(CASE WHEN Result = 0 THEN 1 ELSE 0 END) AS ngPoints, "
        " COUNT(DISTINCT CASE WHEN Result = 0 THEN BatteryPackCode END) AS ngPacks "
        "FROM ranked WHERE rn = 1 GROUP BY StationCode, TightenPositionId, ProcessName "
        "ORDER BY ngPoints DESC, points DESC",
        limit=20,
    )
    retry_rows = _query(
        "WITH attempts AS ("
        " SELECT s.BatteryPackCode, s.TightenPositionId, COUNT(*) AS attempts "
        f" FROM Pack_BatteryScrew s WHERE {where} GROUP BY s.BatteryPackCode, s.TightenPositionId"
        ") SELECT attempts, COUNT(*) AS points FROM attempts GROUP BY attempts ORDER BY attempts",
        limit=100,
    )
    torque_rows = _query(
        "WITH ranked AS ("
        " SELECT s.Torque, s.Angle, s.Result, "
        " ROW_NUMBER() OVER (PARTITION BY s.BatteryPackCode, s.TightenPositionId ORDER BY s.FinishTime, s.Id) AS rn "
        f" FROM Pack_BatteryScrew s WHERE {where}"
        ") SELECT Result AS result, COUNT(*) AS n, AVG(CAST(Torque AS float)) AS torqueAvg, "
        " MIN(CAST(Torque AS float)) AS torqueMin, MAX(CAST(Torque AS float)) AS torqueMax, "
        " AVG(CAST(Angle AS float)) AS angleAvg, MIN(CAST(Angle AS float)) AS angleMin, "
        " MAX(CAST(Angle AS float)) AS angleMax FROM ranked WHERE rn = 1 GROUP BY Result",
        limit=10,
    )

    points = int(summary.get("points") or 0)
    first_ng_points = int(summary.get("first_ng_points") or 0)
    final_ng_points = int(summary.get("final_ng_points") or 0)
    packs = int(summary.get("packs") or 0)
    first_ng_packs = int(summary.get("first_ng_packs") or 0)
    final_ng_packs = int(summary.get("final_ng_packs") or 0)
    retry_distribution = [
        {"attempts": int(row.get("attempts") or 0), "points": int(row.get("points") or 0)}
        for row in retry_rows
    ]
    parameter_stats: dict[str, Any] = {}
    for row in torque_rows:
        key = "ok" if int(row.get("result") or 0) == 1 else "ng"
        parameter_stats[key] = {
            "n": int(row.get("n") or 0),
            "torque": {
                "avg": round(_num(row.get("torqueAvg")) or 0.0, 4),
                "min": round(_num(row.get("torqueMin")) or 0.0, 4),
                "max": round(_num(row.get("torqueMax")) or 0.0, 4),
            },
            "angle": {
                "avg": round(_num(row.get("angleAvg")) or 0.0, 4),
                "min": round(_num(row.get("angleMin")) or 0.0, 4),
                "max": round(_num(row.get("angleMax")) or 0.0, 4),
            },
        }

    return {
        "window": win,
        "filters": {"station": station, "product": product},
        "kpis": {
            "rows": int(raw.get("rows") or 0),
            "packs": packs,
            "positions": int(raw.get("positions") or 0),
            "ngRows": int(raw.get("ng_rows") or 0),
            "points": points,
            "firstNgPoints": first_ng_points,
            "finalNgPoints": final_ng_points,
            "firstNgPacks": first_ng_packs,
            "finalNgPacks": final_ng_packs,
            "pointFirstPass": _rate(points - first_ng_points, points),
            "pointFinalPass": _rate(points - final_ng_points, points),
            "packFirstPass": _rate(packs - first_ng_packs, packs),
            "pointFirstNgRate": _rate(first_ng_points, points),
        },
        "byStation": by_station,
        "byPosition": by_position,
        "retryDistribution": retry_distribution,
        "parameterStats": parameter_stats,
        "quality": {
            "empty": points == 0,
            "truncated": False,
            "note": "首测/末次按 BatteryPackCode + TightenPositionId 取；点级与包级合格率口径不同，页面需同时展示。",
        },
    }


# --------------------------------------------------------------------------- #
# 焊接
# --------------------------------------------------------------------------- #
def _bin_rows(rows: list[dict[str, Any]], key: str, label: str) -> list[dict[str, Any]]:
    values = [row[key] for row in rows if row.get(key) is not None]
    if not values:
        return []
    edges = [_quantile(values, q) for q in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)]
    edges = [edge for edge in edges if edge is not None]
    if len(edges) < 2 or edges[0] == edges[-1]:
        return []
    bins: list[dict[str, Any]] = []
    for index in range(len(edges) - 1):
        low, high = edges[index], edges[index + 1]
        members = [
            row for row in rows
            if row.get(key) is not None and low <= row[key] <= high
        ]
        if not members:
            continue
        ng = sum(1 for row in members if row.get("finalNg"))
        bins.append(
            {
                "label": f"{label} {low:.3g} ~ {high:.3g}",
                "low": round(low, 4),
                "high": round(high, 4),
                "packs": len(members),
                "ngPacks": ng,
                "ngRate": _rate(ng, len(members)),
            }
        )
    return bins


def welding_quality(
    *,
    window: str = "",
    start: str = "",
    stop: str = "",
    station: str = "",
    product: str = "",
) -> dict[str, Any]:
    """焊接检测结果 + 焊接参数（按包聚合）的关联。

    ``Pack_Welding`` 与 ``Pack_WeldingTest`` 的 ``Position`` 编号来自不同工位，
    不能按 Position 硬连；这里按 ``BatteryPackCode`` 把参数聚合到包，再与包级
    检测结果关联，避免制造“位置错配”的假关联。
    """
    win = _window(window, start, stop)
    station = _filter(station, "station")
    product = _filter(product, "product")
    test_parts = ["t.IsDeleted = 0", _window_filter("t.CreateTime", win)]
    param_parts = ["w.IsDeleted = 0", _window_filter("w.CreateTime", win)]
    if station:
        test_parts.append(f"t.StationCode = '{_q(station)}'")
        param_parts.append(f"w.StationCode = '{_q(station)}'")
    if product:
        test_parts.append(f"t.BatteryPackType = '{_q(product)}'")
        param_parts.append(f"w.BatteryPackType = '{_q(product)}'")
    test_where = " AND ".join(test_parts)
    param_where = " AND ".join(param_parts)

    test_summary = _query(
        "SELECT COUNT(*) AS tests, COUNT(DISTINCT t.BatteryPackCode) AS packs, "
        "SUM(CASE WHEN t.Result = 1 THEN 1 ELSE 0 END) AS ok, "
        "SUM(CASE WHEN t.Result = 2 THEN 1 ELSE 0 END) AS ng, "
        "SUM(CASE WHEN t.Result = 0 OR t.Result IS NULL THEN 1 ELSE 0 END) AS unknown "
        f"FROM Pack_WeldingTest t WHERE {test_where}",
        limit=1,
    )[0]
    flags = _query(
        "WITH ranked AS ("
        " SELECT t.BatteryPackCode, t.Position, t.Result, "
        " ROW_NUMBER() OVER (PARTITION BY t.BatteryPackCode, t.Position ORDER BY t.CreateTime, t.Id) AS rn_first, "
        " ROW_NUMBER() OVER (PARTITION BY t.BatteryPackCode, t.Position ORDER BY t.CreateTime DESC, t.Id DESC) AS rn_last "
        f" FROM Pack_WeldingTest t WHERE {test_where}"
        "), packs AS ("
        " SELECT BatteryPackCode, "
        " MAX(CASE WHEN rn_first = 1 AND Result = 2 THEN 1 ELSE 0 END) AS first_ng, "
        " MAX(CASE WHEN rn_last = 1 AND Result = 2 THEN 1 ELSE 0 END) AS final_ng, "
        " SUM(CASE WHEN rn_first = 1 AND Result = 2 THEN 1 ELSE 0 END) AS first_ng_points, "
        " SUM(CASE WHEN rn_last = 1 AND Result = 2 THEN 1 ELSE 0 END) AS final_ng_points, "
        " COUNT(DISTINCT Position) AS points "
        " FROM ranked GROUP BY BatteryPackCode"
        ") SELECT COUNT(*) AS packs, SUM(first_ng) AS first_ng_packs, SUM(final_ng) AS final_ng_packs, "
        " SUM(first_ng_points) AS first_ng_points, SUM(final_ng_points) AS final_ng_points, "
        " SUM(points) AS points FROM packs",
        limit=1,
    )[0]
    param_rows = _query(
        "SELECT w.BatteryPackCode, COUNT(*) AS rows, "
        "AVG(CAST(w.WeldOuterPower AS float)) AS outerPower, "
        "AVG(CAST(w.WeldDefocus AS float)) AS defocus, "
        "AVG(CAST(w.WeldSpeed AS float)) AS speed, "
        "AVG(CAST(w.WeldShieldGasFlow AS float)) AS gasFlow "
        f"FROM Pack_Welding w WHERE {param_where} GROUP BY w.BatteryPackCode",
        limit=8000,
    )
    test_pack_rows = _query(
        "WITH ranked AS ("
        " SELECT t.BatteryPackCode, t.Position, t.Result, "
        " ROW_NUMBER() OVER (PARTITION BY t.BatteryPackCode, t.Position ORDER BY t.CreateTime, t.Id) AS rn_first, "
        " ROW_NUMBER() OVER (PARTITION BY t.BatteryPackCode, t.Position ORDER BY t.CreateTime DESC, t.Id DESC) AS rn_last "
        f" FROM Pack_WeldingTest t WHERE {test_where}"
        "), packs AS ("
        " SELECT BatteryPackCode, "
        " MAX(CASE WHEN rn_first = 1 AND Result = 2 THEN 1 ELSE 0 END) AS first_ng, "
        " MAX(CASE WHEN rn_last = 1 AND Result = 2 THEN 1 ELSE 0 END) AS final_ng, "
        " SUM(CASE WHEN rn_first = 1 AND Result = 2 THEN 1 ELSE 0 END) AS first_ng_points, "
        " SUM(CASE WHEN rn_last = 1 AND Result = 2 THEN 1 ELSE 0 END) AS final_ng_points, "
        " COUNT(*) AS points "
        " FROM ranked GROUP BY BatteryPackCode"
        ") SELECT BatteryPackCode, first_ng AS firstNg, final_ng AS finalNg, "
        " first_ng_points AS firstNgPoints, final_ng_points AS finalNgPoints, points "
        "FROM packs",
        limit=8000,
    )
    params = {str(row["BatteryPackCode"]): row for row in param_rows if row.get("BatteryPackCode")}
    joined: list[dict[str, Any]] = []
    for test_row in test_pack_rows:
        code = str(test_row.get("BatteryPackCode") or "")
        param = params.get(code)
        if not param:
            continue
        joined.append(
            {
                "packCode": code,
                "finalNg": int(test_row.get("finalNg") or 0),
                "firstNg": int(test_row.get("firstNg") or 0),
                "firstNgPoints": int(test_row.get("firstNgPoints") or 0),
                "finalNgPoints": int(test_row.get("finalNgPoints") or 0),
                "points": int(test_row.get("points") or 0),
                "outerPower": _num(param.get("outerPower")),
                "defocus": _num(param.get("defocus")),
                "speed": _num(param.get("speed")),
                "gasFlow": _num(param.get("gasFlow")),
            }
        )

    parameter_stats = {}
    for key, label in (
        ("outerPower", "激光功率"),
        ("defocus", "离焦量"),
        ("speed", "焊接速度"),
        ("gasFlow", "保护气流量"),
    ):
        ok_values = [row[key] for row in joined if row.get("finalNg") == 0 and row.get(key) is not None]
        ng_values = [row[key] for row in joined if row.get("finalNg") == 1 and row.get(key) is not None]
        parameter_stats[key] = {
            "label": label,
            "ok": _stats(ok_values),
            "ng": _stats(ng_values),
            "bins": _bin_rows(joined, key, label),
        }

    tests = int(test_summary.get("tests") or 0)
    packs = int(test_summary.get("packs") or 0)
    final_ng_packs = int(flags.get("final_ng_packs") or 0)
    first_ng_packs = int(flags.get("first_ng_packs") or 0)
    risk = sorted(
        (row for row in joined if row.get("finalNg")),
        key=lambda row: (-row["finalNgPoints"], -row["points"], row["packCode"]),
    )[:20]
    return {
        "window": win,
        "filters": {"station": station, "product": product},
        "kpis": {
            "tests": tests,
            "packs": packs,
            "ok": int(test_summary.get("ok") or 0),
            "ng": int(test_summary.get("ng") or 0),
            "unknown": int(test_summary.get("unknown") or 0),
            "points": int(flags.get("points") or 0),
            "firstNgPoints": int(flags.get("first_ng_points") or 0),
            "finalNgPoints": int(flags.get("final_ng_points") or 0),
            "firstNgPacks": first_ng_packs,
            "finalNgPacks": final_ng_packs,
            "pointNgRate": _rate(int(test_summary.get("ng") or 0), tests),
            "finalNgPackRate": _rate(final_ng_packs, packs),
        },
        "parameterStats": parameter_stats,
        "riskPacks": risk,
        "coverage": {
            "testPacks": packs,
            "parameterPacks": len(params),
            "joinedPacks": len(joined),
            "note": "Pack_Welding 与 Pack_WeldingTest 按包关联，不按 Position 硬连；参数覆盖仅统计两表交集。",
        },
        "quality": {
            "empty": tests == 0,
            "truncated": False,
            "note": "Result=0 为未判定，单独展示，不并入 OK。",
        },
    }


# --------------------------------------------------------------------------- #
# 涂胶
# --------------------------------------------------------------------------- #
def _glue_specs() -> list[dict[str, Any]]:
    out = []
    for column in ("GlueVolume", "GlueWidth", "GlueRatio", "GlueSpeed"):
        item = spec_store.get("Pack_GlueData", column)
        # 停用的旧限值只保留在账本里供追溯，不参与涂胶窗口判定。
        if not item or not item.get("enabled", True):
            continue
        out.append(
            {
                "column": column,
                "lsl": item.get("lsl"),
                "usl": item.get("usl"),
                "target": item.get("target"),
                "unit": item.get("unit") or "",
                "note": item.get("note") or "",
                "source": item.get("source") or "",
                "enabled": bool(item.get("enabled", True)),
            }
        )
    return out


def glue_window(
    *,
    window: str = "",
    start: str = "",
    stop: str = "",
    station: str = "",
    product: str = "",
) -> dict[str, Any]:
    """涂胶参数分布与规格限保护。

    ``GlueRatio`` 已按 ``Pack_StationParamInfo`` 的 A/B 胶比例校准为 0.85~1.17；
    ``GlueWidth`` / ``GlueVolume`` 的旧 mock 限值已停用（字段语义/量纲未对齐）。
    本函数只统计启用中的规格限，越界占比 >50% 时返回 ``specMismatch``，不直接判 NG。
    """
    win = _window(window, start, stop)
    station = _filter(station, "station")
    product = _filter(product, "product")
    parts = ["IsDeleted = 0", _window_filter("GlueEndTime", win)]
    if station:
        parts.append(f"StationCode = '{_q(station)}'")
    if product:
        parts.append(f"BatteryPackType = '{_q(product)}'")
    where = " AND ".join(parts)
    summary = _query(
        "SELECT COUNT(*) AS rows, COUNT(DISTINCT BatteryPackCode) AS packs, "
        "SUM(CASE WHEN Result = 1 THEN 1 ELSE 0 END) AS ok, "
        "SUM(CASE WHEN Result = 2 THEN 1 ELSE 0 END) AS ng, "
        "SUM(CASE WHEN Result = 0 OR Result IS NULL THEN 1 ELSE 0 END) AS unknown, "
        "AVG(CAST(GlueVolume AS float)) AS volumeAvg, MIN(CAST(GlueVolume AS float)) AS volumeMin, MAX(CAST(GlueVolume AS float)) AS volumeMax, "
        "AVG(CAST(GlueWidth AS float)) AS widthAvg, MIN(CAST(GlueWidth AS float)) AS widthMin, MAX(CAST(GlueWidth AS float)) AS widthMax, "
        "AVG(CAST(GlueRatio AS float)) AS ratioAvg, MIN(CAST(GlueRatio AS float)) AS ratioMin, MAX(CAST(GlueRatio AS float)) AS ratioMax, "
        "AVG(CAST(GlueSpeed AS float)) AS speedAvg, MIN(CAST(GlueSpeed AS float)) AS speedMin, MAX(CAST(GlueSpeed AS float)) AS speedMax "
        f"FROM Pack_GlueData WHERE {where}",
        limit=1,
    )[0]
    by_station = _query(
        "SELECT StationCode AS station, COUNT(*) AS rows, COUNT(DISTINCT BatteryPackCode) AS packs, "
        "SUM(CASE WHEN Result = 2 THEN 1 ELSE 0 END) AS ng, "
        "AVG(CAST(GlueVolume AS float)) AS volumeAvg, AVG(CAST(GlueWidth AS float)) AS widthAvg, "
        "AVG(CAST(GlueRatio AS float)) AS ratioAvg, AVG(CAST(GlueSpeed AS float)) AS speedAvg "
        f"FROM Pack_GlueData WHERE {where} GROUP BY StationCode ORDER BY rows DESC",
        limit=20,
    )
    specs = _glue_specs()
    spec_checks = []
    for spec in specs:
        column = spec["column"]
        lsl = _num(spec.get("lsl"))
        usl = _num(spec.get("usl"))
        if lsl is None and usl is None:
            continue
        clauses = [f"[{column}] IS NOT NULL", "Result = 1"]
        checks = []
        if lsl is not None:
            checks.append(f"[{column}] < {lsl}")
        if usl is not None:
            checks.append(f"[{column}] > {usl}")
        if not checks:
            continue
        out_sql = " OR ".join(checks)
        row = _query(
            f"SELECT COUNT(*) AS total, SUM(CASE WHEN ({out_sql}) THEN 1 ELSE 0 END) AS outside "
            f"FROM Pack_GlueData WHERE {where} AND {clauses[0]} AND {clauses[1]}",
            limit=1,
        )[0]
        total = int(row.get("total") or 0)
        outside = int(row.get("outside") or 0)
        spec_checks.append(
            {
                **spec,
                "total": total,
                "outside": outside,
                "outsideRate": _rate(outside, total),
                "mismatch": bool(total and outside / total > 0.5),
            }
        )
    return {
        "window": win,
        "filters": {"station": station, "product": product},
        "kpis": {
            "rows": int(summary.get("rows") or 0),
            "packs": int(summary.get("packs") or 0),
            "ok": int(summary.get("ok") or 0),
            "ng": int(summary.get("ng") or 0),
            "unknown": int(summary.get("unknown") or 0),
            "ngRate": _rate(
                int(summary.get("ng") or 0),
                int(summary.get("ok") or 0) + int(summary.get("ng") or 0),
            ),
        },
        "parameters": {
            "GlueVolume": {
                "label": "出胶量",
                "unit": "mm³",
                "avg": round(_num(summary.get("volumeAvg")) or 0.0, 3),
                "min": round(_num(summary.get("volumeMin")) or 0.0, 3),
                "max": round(_num(summary.get("volumeMax")) or 0.0, 3),
            },
            "GlueWidth": {
                "label": "涂胶宽度",
                "unit": "mm",
                "avg": round(_num(summary.get("widthAvg")) or 0.0, 3),
                "min": round(_num(summary.get("widthMin")) or 0.0, 3),
                "max": round(_num(summary.get("widthMax")) or 0.0, 3),
            },
            "GlueRatio": {
                "label": "胶型比",
                "unit": "体积比",
                "avg": round(_num(summary.get("ratioAvg")) or 0.0, 4),
                "min": round(_num(summary.get("ratioMin")) or 0.0, 4),
                "max": round(_num(summary.get("ratioMax")) or 0.0, 4),
            },
            "GlueSpeed": {
                "label": "涂胶线速",
                "unit": "mm/s",
                "avg": round(_num(summary.get("speedAvg")) or 0.0, 3),
                "min": round(_num(summary.get("speedMin")) or 0.0, 3),
                "max": round(_num(summary.get("speedMax")) or 0.0, 3),
            },
        },
        "byStation": by_station,
        "specChecks": spec_checks,
        "specMismatch": any(item["mismatch"] for item in spec_checks),
        "quality": {
            "empty": int(summary.get("rows") or 0) == 0,
            "truncated": False,
            "note": (
                "GlueRatio 已按 Pack_StationParamInfo 的 A/B 胶比例校准为 0.85~1.17；"
                "GlueWidth / GlueVolume 的旧 mock 限值已停用，待字段映射确认后再配置。"
            ),
        },
    }


# --------------------------------------------------------------------------- #
# 总览
# --------------------------------------------------------------------------- #
def overview(
    *,
    window: str = "",
    start: str = "",
    stop: str = "",
    station: str = "",
    product: str = "",
) -> dict[str, Any]:
    """生产运营卡片用的瘦总览：只取四个质量域的头部 KPI。"""
    win = _window(window, start, stop)
    eol = eol_quality(window=window, start=start, stop=stop, station=station, product=product)
    screw = screw_quality(window=window, start=start, stop=stop, station=station, product=product)
    welding = welding_quality(window=window, start=start, stop=stop, station=station, product=product)
    glue = glue_window(window=window, start=start, stop=stop, station=station, product=product)
    return {
        "window": win,
        "eol": {
            key: eol["kpis"].get(key)
            for key in ("packs", "fpy", "finalYield", "retestRate", "firstNg")
        },
        "screw": {
            key: screw["kpis"].get(key)
            for key in ("points", "pointFirstPass", "pointFinalPass", "packFirstPass", "firstNgPacks")
        },
        "welding": {
            key: welding["kpis"].get(key)
            for key in ("packs", "pointNgRate", "finalNgPackRate", "finalNgPacks")
        },
        "glue": {
            "packs": glue["kpis"].get("packs"),
            "ngRate": glue["kpis"].get("ngRate"),
            "specMismatch": glue.get("specMismatch"),
        },
        "quality": {"empty": eol["quality"]["empty"] and screw["quality"]["empty"]},
    }
