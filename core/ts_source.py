# -*- coding: utf-8 -*-
"""时序数据源 —— 把 MES 业务表当 InfluxDB 用。

## 为什么需要这一层

长城的前端（``views/realtimedata/**``）是按 InfluxDB 的数据模型写的：
``device → measurement``、``param → field``，每个点在 ``(t, v)`` 上连续。
华翔的库是 MES 关系库，没有这个模型。这一层的职责就是**用 SQL 把关系表伪装成
时序库**，让前端可以一字不改地拿到 ``{t, v}``。

## 三条硬约束

1. **只读**。所有 SQL 都过 ``dbkit.guard``，只允许 ``SELECT``。
2. **标识符白名单**。表名/列名只允许来自 ``conf/device_point_map.json``，且每一个
   都要再和字典里的 ``column_names`` 对一遍 —— 目录文件是生成物，生成器改坏了
   不能变成 SQL 注入。
3. **时间一律以库时钟为准**。容器是 UTC、宿主机是 CST+8，用 ``time.time()``
   算「现在」会整整偏 8 小时。这里的 ``now()`` 走 ``SELECT GETDATE()`` 并缓存 30 秒。

## 时间锚点

大多数 ``Pack_*`` 表**没有自己的时间列**（焊接、测试、称重、清洗都没有），只有
电池包号和工位号。这类点位的时刻由 ``Pack_RouteProcessLifeCycle`` 回填：按
``(BatteryPackCode, StationCode)`` 取 ``MAX(EndTime)``，即「这个包离开这个工位的
时刻」。

这里必须用**派生表先聚合再 JOIN**。直接 ``JOIN`` 会让行数乘以生命周期表里同包同
工位的行数（``P120`` 有三道涂胶子步，一乘就是 16 倍），曲线会在同一个时刻上
堆出十几个点。
"""

from __future__ import annotations

import datetime as dt
import math
import re
import threading
import time as _time
from typing import Any, Iterable

from core import device_map, paths
from core.api_errors import ApiError, ErrorCode
from services import data_service

__all__ = [
    "now",
    "resolve_window",
    "line_info",
    "list_devices",
    "device_detail",
    "list_points",
    "point_meta",
    "series",
    "values",
    "latest",
    "aggregate",
    "stats",
    "samples",
    "readiness",
    "data_range",
    "config_payload",
    "count_rows",
    "invalidate",
]

#: 单次查询最多返回的行数（SQL Server 侧 ``TOP``）。全库最大点位约 8 万行，
#: 20000 行足够画满 1920px 宽的折线图，再多只是浪费带宽。
MAX_ROWS = 20000

#: 前端不传 limit 时的默认行数。
DEFAULT_ROWS = 5000

#: ``now()`` 的缓存时长（秒）。看板刷新频率是分钟级，30 秒足够新。
NOW_TTL = 30.0

#: 表级统计信息（行数、时间范围）的缓存时长（秒）。
STATS_TTL = 300.0

_LOCK = threading.Lock()
_NOW_CACHE: dict[str, Any] = {"at": 0.0, "value": None}
_STATS_CACHE: dict[str, tuple[float, Any]] = {}

_WINDOW_RE = re.compile(r"^-?(\d+)(min|h|d|w)$", re.IGNORECASE)
_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?$")

#: 目录里的 ``filter`` 是不带表别名的（``StationCode = 'C0200A'``）。JOIN 之后
#: 派生表里也有同名列，不限定别名会直接报 ambiguous column。
_BARE_COLUMN_RE = re.compile(r"(?<![\w.\[])(StationCode|BatteryPackCode)(?![\w\]])")


def _qualify(text: str, alias: str = "t") -> str:
    prefix = f"{alias}." if alias else ""
    return _BARE_COLUMN_RE.sub(lambda match: f"{prefix}[{match.group(1)}]", str(text or ""))


_WINDOW_UNIT = {"min": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0}


# --------------------------------------------------------------------------- #
# 基础设施                                                                     #
# --------------------------------------------------------------------------- #


def invalidate() -> None:
    """清空全部缓存（测试、重新导入数据后调用）。"""
    with _LOCK:
        _NOW_CACHE["at"] = 0.0
        _NOW_CACHE["value"] = None
        _STATS_CACHE.clear()


def _kit() -> Any:
    return data_service.kernel()


def _require_db() -> Any:
    kit = _kit()
    if not data_service.available():
        raise ApiError(ErrorCode.STORE_UNAVAILABLE, "数据库不可用", hint="检查 config/db_config.json")
    return kit


def now() -> dt.datetime:
    """库时钟的「现在」。容器跑 UTC、业务按 CST 记，只能用库自己的时钟。"""
    with _LOCK:
        cached = _NOW_CACHE["value"]
        if cached is not None and (_time.time() - _NOW_CACHE["at"]) < NOW_TTL:
            return cached
    kit = _require_db()
    res = kit.query("SELECT GETDATE() AS now_at", max_rows=1)
    if not res.ok or not res.rows:
        raise ApiError(ErrorCode.STORE_UNAVAILABLE, "无法读取数据库时钟", detail=res.message)
    value = res.rows[0][0]
    if not isinstance(value, dt.datetime):
        value = dt.datetime.fromisoformat(str(value))
    with _LOCK:
        _NOW_CACHE["at"] = _time.time()
        _NOW_CACHE["value"] = value
    return value


def _fmt(value: Any) -> str:
    """DB 时间 → ``YYYY-MM-DD HH:MM:SS``（前端 ``new Date()`` 能直接解析）。"""
    if value is None:
        return ""
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%d 00:00:00")
    return str(value)


#: 库里的时间是**不带时区的北京时间**（容器跑 UTC，业务按 CST 记）。前端要用
#: ``new Date(ms)`` 还原墙上时钟，就必须显式按 +08:00 解释，否则会整整偏 8 小时。
_CST = dt.timezone(dt.timedelta(hours=8))


def _ms(value: Any) -> int | None:
    """DB 时间 → epoch 毫秒（按 +08:00 解释）。"""
    if isinstance(value, dt.datetime):
        return int(value.replace(tzinfo=_CST).timestamp() * 1000)
    if isinstance(value, dt.date):
        return int(dt.datetime(value.year, value.month, value.day, tzinfo=_CST).timestamp() * 1000)
    return None


def _parse_time(text: str) -> dt.datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    if not _TIME_RE.match(raw):
        raise ApiError(
            ErrorCode.BAD_TIME_RANGE,
            f"时间格式不合法：{raw}",
            hint="形如 2026-11-01 或 2026-11-01 08:00:00",
        )
    raw = raw.replace("T", " ")
    for pattern in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(raw, pattern)
        except ValueError:
            continue
    raise ApiError(ErrorCode.BAD_TIME_RANGE, f"时间无法解析：{raw}")


def resolve_window(
    *,
    window: str = "",
    start: str = "",
    stop: str = "",
    default: str = "-7d",
) -> tuple[dt.datetime, dt.datetime]:
    """把 ``window`` / ``start`` / ``stop`` 解析成 ``(start, stop)``。

    ``window`` 支持 ``-30min`` / ``-8h`` / ``-7d`` / ``-4w``；给了 ``start``/``stop``
    就优先用显式的。两者都没有就退回 ``default``。
    """
    end = _parse_time(stop) or _parse_time(start)  # start 只给一个值时当作单点查询
    begin = _parse_time(start)
    raw_window = str(window or "").strip()
    if raw_window:
        match = _WINDOW_RE.match(raw_window)
        if not match:
            raise ApiError(
                ErrorCode.BAD_PARAM,
                f"时间窗格式不合法：{raw_window}",
                hint="形如 -30min / -8h / -7d / -4w",
            )
        span = float(match.group(1)) * _WINDOW_UNIT[match.group(2).lower()]
        end = end or now()
        begin = end - dt.timedelta(seconds=span)
    if begin is None:
        span_match = _WINDOW_RE.match(default)
        span = float(span_match.group(1)) * _WINDOW_UNIT[span_match.group(2).lower()]
        end = end or now()
        begin = end - dt.timedelta(seconds=span)
    if end is None:
        end = now()
    if begin > end:
        raise ApiError(ErrorCode.BAD_TIME_RANGE, "开始时间晚于结束时间")
    return begin, end


def _sql_time(value: dt.datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _clamp_rows(limit: Any, default: int = DEFAULT_ROWS) -> int:
    try:
        parsed = int(limit)
    except (TypeError, ValueError):
        parsed = default
    if parsed <= 0:
        parsed = default
    return min(parsed, MAX_ROWS)


# --------------------------------------------------------------------------- #
# SQL 构造                                                                     #
# --------------------------------------------------------------------------- #


def _verify(point: dict[str, Any], kit: Any) -> dict[str, str]:
    """校验点位的表名/列名确实存在于数据字典，返回 ``{逻辑名: 真实列名}``。"""
    table = str(point.get("table") or "")
    known = kit.known_tables()
    if table not in known:
        raise ApiError(ErrorCode.UNKNOWN_TABLE, f"数据字典中没有表：{table}")
    columns = set(kit.column_names(table, with_audit=False))
    all_columns = set(kit.column_names(table, with_audit=True))
    column = str(point.get("column") or "")
    if column not in columns:
        raise ApiError(ErrorCode.UNKNOWN_COLUMN, f"{table} 没有列：{column}")
    time_column = str(point.get("timeColumn") or "")
    # CreateTime 属于审计列，但生成器在业务表没有时间列时会拿它兜底。
    if time_column and time_column not in all_columns:
        raise ApiError(ErrorCode.UNKNOWN_COLUMN, f"{table} 没有列：{time_column}")
    join = point.get("timeJoin") or None
    if join and not time_column:
        join_table = str(join.get("table") or "")
        if join_table not in known:
            raise ApiError(ErrorCode.UNKNOWN_TABLE, f"数据字典中没有表：{join_table}")
        join_columns = set(kit.column_names(join_table, with_audit=False))
        join_time = str(join.get("column") or "")
        if join_time not in join_columns:
            raise ApiError(ErrorCode.UNKNOWN_COLUMN, f"{join_table} 没有列：{join_time}")
        for key in join.get("on") or []:
            if key not in columns:
                raise ApiError(ErrorCode.UNKNOWN_COLUMN, f"{table} 没有列：{key}")
            if key not in join_columns:
                raise ApiError(ErrorCode.UNKNOWN_COLUMN, f"{join_table} 没有列：{key}")
    return {"table": table, "column": column, "time_column": time_column}


def _from_clause(point: dict[str, Any]) -> tuple[str, str]:
    """返回 ``(FROM 子句, 时间表达式)``。"""
    table = str(point["table"])
    time_column = str(point.get("timeColumn") or "")
    if time_column:
        return f"FROM [{table}] t", f"t.[{time_column}]"
    join = point.get("timeJoin") or {}
    join_table = str(join.get("table"))
    join_column = str(join.get("column"))
    agg = str(join.get("agg") or "MAX").upper()
    if agg not in ("MAX", "MIN"):
        agg = "MAX"
    keys: Iterable[str] = join.get("on") or ["BatteryPackCode", "StationCode"]
    key_list = ", ".join(f"[{key}]" for key in keys)
    join_filter = _qualify(str(join.get("filter") or "").strip(), "")
    inner_where = f"WHERE [{join_column}] IS NOT NULL"
    if join_filter:
        inner_where += f" AND {join_filter}"
    derived = (
        f"SELECT {key_list}, {agg}([{join_column}]) AS ts "
        f"FROM [{join_table}] {inner_where} GROUP BY {key_list}"
    )
    on_clause = " AND ".join(f"j.[{key}] = t.[{key}]" for key in keys)
    return f"FROM [{table}] t JOIN ({derived}) j ON {on_clause}", "j.ts"


def _where(
    point: dict[str, Any],
    *,
    ts_expr: str,
    start: dt.datetime | None = None,
    stop: dt.datetime | None = None,
    kit: Any = None,
) -> str:
    table = str(point["table"])
    column = str(point["column"])
    parts: list[str] = []
    station_filter = _qualify(str(point.get("filter") or "").strip(), "t")
    if station_filter:
        parts.append(station_filter)
    soft = kit.soft_delete_filter(table, "t") if kit is not None else ""
    if soft:
        parts.append(soft)
    parts.append(f"t.[{column}] IS NOT NULL")
    parts.append(f"{ts_expr} IS NOT NULL")
    if start is not None:
        parts.append(f"{ts_expr} >= '{_sql_time(start)}'")
    if stop is not None:
        parts.append(f"{ts_expr} <= '{_sql_time(stop)}'")
    return " AND ".join(f"({part})" if " OR " in part else part for part in parts)


def _run(sql: str, *, max_rows: int = MAX_ROWS, title: str = "ts") -> Any:
    kit = _require_db()
    res = kit.query(sql, max_rows=max_rows)
    if not res.ok:
        raise ApiError(
            ErrorCode.INTERNAL,
            f"时序查询失败：{title}",
            detail=str(res.message)[:500],
            hint="检查点位目录 conf/device_point_map.json 是否与库结构一致",
        )
    return res


def _point_rows(
    point: dict[str, Any],
    *,
    start: dt.datetime | None,
    stop: dt.datetime | None,
    limit: int,
    newest: bool = False,
) -> list[tuple[Any, Any]]:
    """取 ``[(ts, value), ...]``，默认按时间升序。"""
    kit = _require_db()
    _verify(point, kit)
    from_clause, ts_expr = _from_clause(point)
    column = str(point["column"])
    order = "DESC" if newest else "ASC"
    sql = (
        f"SELECT TOP {int(limit)} {ts_expr} AS ts, t.[{column}] AS value "
        f"{from_clause} WHERE {_where(point, ts_expr=ts_expr, start=start, stop=stop, kit=kit)} "
        f"ORDER BY {ts_expr} {order}"
    )
    res = _run(sql, max_rows=limit, title=f"{point['table']}.{column}")
    rows = [(row[0], row[1]) for row in res.rows]
    if newest:
        rows.reverse()
    return rows


# --------------------------------------------------------------------------- #
# 目录                                                                         #
# --------------------------------------------------------------------------- #


def line_info() -> dict[str, Any]:
    return device_map.line()


def list_devices(keyword: str = "", kind: str = "") -> dict[str, Any]:
    needle = str(keyword or "").strip().lower()
    kind_needle = str(kind or "").strip().lower()
    out: list[dict[str, Any]] = []
    for item in device_map.devices():
        if kind_needle and kind_needle not in (str(item.get("deviceKind") or "").lower(), str(item.get("deviceKindName") or "").lower()):
            continue
        haystack = " ".join(
            [
                str(item.get("deviceId") or ""),
                str(item.get("deviceName") or ""),
                str(item.get("deviceKindName") or ""),
                " ".join(str(eq.get("name") or "") for eq in item.get("equipment") or []),
            ]
        ).lower()
        if needle and needle not in haystack:
            continue
        out.append(_device_brief(item))
    return {
        "devices": out,
        "summary": {
            "device_count": len(out),
            "point_count": sum(int(item.get("pointCount") or 0) for item in out),
            "row_count": sum(int(item.get("rowCount") or 0) for item in out),
        },
        "line": line_info(),
    }


def _device_brief(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "deviceId": item.get("deviceId"),
        "deviceName": item.get("deviceName"),
        "deviceKind": item.get("deviceKind"),
        "deviceKindName": item.get("deviceKindName"),
        "vendor": item.get("vendor"),
        "workstationCode": item.get("workstationCode"),
        "lineCode": item.get("lineCode"),
        "workshop": item.get("workshop"),
        "pointCount": len(item.get("points") or []),
        "rowCount": int(item.get("rowCount") or 0),
        "tsdbSeries": int(item.get("rowCount") or 0),
        "note": "",
    }


def device_detail(device_id: str, live: bool = False) -> dict[str, Any]:
    item = device_map.require_device(device_id)
    payload = _device_brief(item)
    stats_map = point_stats(str(item.get("deviceId")))
    payload["equipment"] = list(item.get("equipment") or [])
    payload["processes"] = list(item.get("processes") or [])
    payload["line"] = line_info()
    payload["points"] = [
        _point_brief(item, entry, stats=stats_map.get(str(entry.get("param"))))
        for entry in item.get("points") or []
    ]
    if live:
        payload["latest"] = {
            entry["param"]: _point_latest(item, entry) for entry in item.get("points") or []
        }
    return payload


def list_points(
    device_id: str,
    *,
    keyword: str = "",
    usable_only: bool = False,
    live: bool = False,
) -> dict[str, Any]:
    item = device_map.require_device(device_id)
    needle = str(keyword or "").strip().lower()
    stats_map = point_stats(str(item.get("deviceId")))
    out: list[dict[str, Any]] = []
    for entry in item.get("points") or []:
        if usable_only and not entry.get("analyzable", True):
            continue
        if needle:
            haystack = " ".join(
                [
                    str(entry.get("param") or ""),
                    str(entry.get("propertyName") or ""),
                    str(entry.get("table") or ""),
                    str(entry.get("column") or ""),
                ]
            ).lower()
            if needle not in haystack:
                continue
        out.append(_point_brief(item, entry, live=live, stats=stats_map.get(str(entry.get("param")))))
    analyzable = sum(1 for entry in item.get("points") or [] if entry.get("analyzable", True))
    return {
        "deviceId": item.get("deviceId"),
        "deviceName": item.get("deviceName"),
        "points": out,
        "summary": {
            "point_count": len(item.get("points") or []),
            "analyzable_point_count": analyzable,
            "shown": len(out),
            "row_count": int(item.get("rowCount") or 0),
        },
    }


def point_meta(device_id: str, param: str) -> dict[str, Any]:
    entry = device_map.resolve(device_id, param)
    item = device_map.require_device(device_id)
    payload = _point_brief(item, entry, stats=point_stats(str(item.get("deviceId"))).get(str(param)))
    payload["samples"] = [
        {"t": _fmt(ts), "v": _num(value)}
        for ts, value in _point_rows(entry, start=None, stop=None, limit=20, newest=True)
    ]
    return payload


def _point_brief(
    device: dict[str, Any],
    entry: dict[str, Any],
    *,
    live: bool = False,
    stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from services import spec_store  # 延迟导入，避免循环依赖

    table = str(entry.get("table") or "")
    column = str(entry.get("column") or "")
    spec = spec_store.spec_for(table, column) or {}
    lsl = _num(spec.get("lsl"))
    usl = _num(spec.get("usl"))
    target = _num(spec.get("target"))
    has_spec = lsl is not None or usl is not None
    has_both = lsl is not None and usl is not None
    limit_class = "none"
    if has_both:
        limit_class = "engineering"
    elif has_spec:
        limit_class = "provisional"
    payload = {
        "deviceId": device.get("deviceId"),
        "deviceName": device.get("deviceName"),
        "param": entry.get("param"),
        "paramCode": entry.get("param"),
        "propertyName": entry.get("propertyName") or entry.get("param"),
        "category": device.get("deviceKindName") or "",
        "physicalQuantity": entry.get("propertyName") or "",
        "dataType": "decimal",
        "valueMode": "scalar",
        "semantics": "measurement",
        "aggregation": "avg",
        "decimals": 3,
        "unit": entry.get("unit") or "",
        "lsl": lsl,
        "usl": usl,
        "target": target,
        "limitSource": "ledger" if has_spec else "none",
        "meaning": f"{table}.{column}",
        "dataQuality": "ok" if entry.get("analyzable", True) else "unsupported",
        "usableForStatistics": bool(entry.get("analyzable", True)),
        "has_spec": has_spec,
        "has_both_limits": has_both,
        "has_target": target is not None,
        "limit_class": limit_class,
        "limit_class_label": {"engineering": "工程限", "provisional": "临时限", "none": "未设限"}[limit_class],
        "requires_review": limit_class != "engineering",
        "acceptance_allowed": limit_class == "engineering",
        "spec_source": "ledger" if has_spec else "",
        "spec_source_label": "规格限账本" if has_spec else "",
        "guard": _guard(entry),
        "limits": {"lsl": lsl, "usl": usl, "target": target, "unit": entry.get("unit") or ""},
        "spec": spec or None,
        "stats": stats or _empty_stats(),
        "source": {
            "table": table,
            "column": column,
            "timeColumn": entry.get("timeColumn") or "",
            "timeJoin": entry.get("timeJoin"),
        },
        "rowCount": int(entry.get("rowCount") or 0),
    }
    if live:
        payload["latest"] = _point_latest(device, entry)
    return payload


def _point_latest(device: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any] | None:
    try:
        rows = _point_rows(entry, start=None, stop=None, limit=1, newest=True)
    except ApiError:
        return None
    if not rows:
        return None
    ts, value = rows[-1]
    return {"t": _fmt(ts), "v": _num(value)}


def _guard(entry: dict[str, Any]) -> dict[str, Any]:
    if entry.get("analyzable", True):
        return {"skip": False, "code": "", "reason": "", "hint": ""}
    reason = entry.get("reason") or "该点位不可做统计分析"
    code = "constant_column" if "同值" in reason else "no_time_anchor"
    return {
        "skip": True,
        "code": code,
        "reason": reason,
        "hint": "整列同值的点位只能看趋势" if code == "constant_column" else "该列既没有自己的时间列，也没有电池包号可回填测量时刻",
    }


# --------------------------------------------------------------------------- #
# 点位统计                                                                     #
# --------------------------------------------------------------------------- #


def point_stats(device_id: str) -> dict[str, dict[str, Any]]:
    """一台设备所有点位的 ``count/min/max/mean/首末时刻``。

    **一次查询算完一张表的所有列**。逐点位发聚合的话，涂胶焊接工位 33 个点位
    就要 33 次全表扫描（实测 2.4 秒）；按表合并后只剩 5 次（0.3 秒）。
    ``MIN/MAX/AVG`` 天然忽略 ``NULL``，所以多列一起算不会串味。

    结果缓存 5 分钟 —— 看板不需要秒级的新鲜度，但页面拖动时不能每次都扫表。
    """
    return _stats_cached(f"pstats:{device_id}", lambda: _compute_point_stats(device_id))


def _compute_point_stats(device_id: str) -> dict[str, Any]:
    kit = _require_db()
    groups: dict[str, list[dict[str, Any]]] = {}
    for entry in device_map.points(device_id):
        key = "|".join(
            [
                str(entry.get("table")),
                str(entry.get("filter") or ""),
                str(entry.get("timeColumn") or ""),
                str((entry.get("timeJoin") or {}).get("column") or ""),
            ]
        )
        groups.setdefault(key, []).append(entry)

    out: dict[str, Any] = {}
    for entries in groups.values():
        first = entries[0]
        try:
            _verify(first, kit)
        except ApiError:
            for entry in entries:
                out[str(entry["param"])] = _empty_stats()
            continue
        from_clause, ts_expr = _from_clause(first)
        selects = [f"COUNT(*) AS ts_n", f"MIN({ts_expr}) AS first_ts", f"MAX({ts_expr}) AS last_ts"]
        for index, entry in enumerate(entries):
            column = f"t.[{entry['column']}]"
            selects.append(f"COUNT({column}) AS n{index}")
            selects.append(f"MIN({column}) AS mn{index}")
            selects.append(f"MAX({column}) AS mx{index}")
            selects.append(f"AVG(CAST({column} AS float)) AS av{index}")
        sql = (
            f"SELECT {', '.join(selects)} {from_clause} "
            f"WHERE {_where(first, ts_expr=ts_expr, kit=kit)}"
        )
        res = _run(sql, max_rows=1, title=f"stats:{first['table']}")
        row = list(res.rows[0]) if res.rows else []
        if len(row) < 3:
            for entry in entries:
                out[str(entry["param"])] = _empty_stats()
            continue
        first_ts, last_ts = row[1], row[2]
        span_ms = None
        if isinstance(first_ts, dt.datetime) and isinstance(last_ts, dt.datetime):
            span_ms = (_ms(last_ts) or 0) - (_ms(first_ts) or 0)
        for index, entry in enumerate(entries):
            base = 3 + index * 4
            count = int(row[base] or 0)
            out[str(entry["param"])] = {
                "count": count,
                "n": count,
                "min": _num(row[base + 1]),
                "max": _num(row[base + 2]),
                "mean": _num(row[base + 3]),
                "firstTs": _fmt(first_ts),
                "lastTs": _fmt(last_ts),
                "firstTsMs": _ms(first_ts),
                "lastTsMs": _ms(last_ts),
                # 采样间隔 P50 用「跨度 / 读数个数」近似：逐点位求真实分位数要
                # 再扫一遍全表，而这里只用来做展示提示。
                "intervalP50Ms": (round(span_ms / max(1, count - 1)) if span_ms else None),
                "unit": entry.get("unit") or "",
            }
    return out


def _empty_stats() -> dict[str, Any]:
    return {
        "count": 0,
        "n": 0,
        "min": None,
        "max": None,
        "mean": None,
        "firstTs": "",
        "lastTs": "",
        "firstTsMs": None,
        "lastTsMs": None,
        "intervalP50Ms": None,
        "unit": "",
    }


# --------------------------------------------------------------------------- #
# 数据                                                                         #
# --------------------------------------------------------------------------- #


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(out) or math.isinf(out):
        return None
    return out


def eval_params(device_id: str, params: str | Iterable[str] | None) -> list[dict[str, Any]]:
    """解析 ``params``（逗号分隔或列表）→ 点位定义列表。空则取该设备全部点位。"""
    item = device_map.require_device(device_id)
    if isinstance(params, str):
        requested = [chunk.strip() for chunk in params.replace(";", ",").split(",") if chunk.strip()]
    else:
        requested = [str(chunk).strip() for chunk in (params or []) if str(chunk).strip()]
    if not requested:
        return list(item.get("points") or [])
    out: list[dict[str, Any]] = []
    for name in requested:
        out.append(device_map.resolve(device_id, name))
    return out


def _collapse(rows: list[tuple[Any, Any]]) -> list[dict[str, Any]]:
    """同一时刻的多个值合并成均值。

    涂胶/焊接这类点位一个电池包对应**多行**（多道胶、多个焊点），生命周期表
    回填的是同一个「包离开工位」的时刻。不合并的话曲线上会出现一堆垂直堆叠的
    点，看起来像采样抖动，其实是同一时刻的不同焊点。
    """
    buckets: dict[str, list[float]] = {}
    order: list[str] = []
    for ts, value in rows:
        number = _num(value)
        if number is None:
            continue
        key = _fmt(ts)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(number)
    return [
        {"t": key, "v": round(sum(buckets[key]) / len(buckets[key]), 6), "n": len(buckets[key])}
        for key in order
    ]


def series(
    device_id: str,
    param: str,
    *,
    start: str = "",
    stop: str = "",
    limit: Any = None,
    collapse: bool = True,
) -> dict[str, Any]:
    entry = device_map.resolve(device_id, param)
    rows = _point_rows(
        entry,
        start=_parse_time(start),
        stop=_parse_time(stop),
        limit=_clamp_rows(limit),
    )
    points = _collapse(rows) if collapse else [
        {"t": _fmt(ts), "v": _num(value)} for ts, value in rows if _num(value) is not None
    ]
    return {
        "deviceId": device_id,
        "param": entry.get("param"),
        "unit": entry.get("unit") or "",
        "points": points,
        "n": len(points),
        "rawCount": len(rows),
        "collapsed": collapse,
    }


def values(
    device_id: str,
    param: str,
    *,
    start: str = "",
    stop: str = "",
    limit: Any = None,
) -> list[dict[str, Any]]:
    """质量层用的扁平 ``[{t, v}]``（已丢弃空值）。"""
    entry = device_map.resolve(device_id, param)
    rows = _point_rows(
        entry,
        start=_parse_time(start),
        stop=_parse_time(stop),
        limit=_clamp_rows(limit, default=MAX_ROWS),
    )
    return [{"t": _fmt(ts), "v": _num(value)} for ts, value in rows if _num(value) is not None]


def latest(
    device_id: str,
    *,
    params: Any = None,
    start: str = "",
    stop: str = "",
) -> dict[str, Any]:
    begin = _parse_time(start)
    end = _parse_time(stop)
    out: dict[str, Any] = {}
    for entry in eval_params(device_id, params):
        rows = _point_rows(entry, start=begin, stop=end, limit=1, newest=True)
        out[str(entry.get("param"))] = (
            {"t": _fmt(rows[-1][0]), "v": _num(rows[-1][1]), "unit": entry.get("unit") or ""}
            if rows
            else None
        )
    return {"deviceId": device_id, "latest": out, "at": _fmt(now())}


def aggregate(
    device_id: str,
    *,
    params: Any = None,
    start: str = "",
    stop: str = "",
    window: str = "-1h",
    fn: str = "avg",
) -> dict[str, Any]:
    """按窗口聚合。``window`` 是**桶宽**（如 ``-1h`` / ``-30min``），不是回溯范围。"""
    match = _WINDOW_RE.match(str(window or "").strip() or "-1h")
    if not match:
        raise ApiError(ErrorCode.BAD_PARAM, f"窗口宽度不合法：{window}", hint="形如 -1h / -30min / -1d")
    bucket = float(match.group(1)) * _WINDOW_UNIT[match.group(2).lower()]
    func = str(fn or "avg").lower()
    if func not in ("avg", "min", "max", "sum", "count", "last"):
        raise ApiError(ErrorCode.BAD_PARAM, f"聚合函数不合法：{fn}", hint="avg/min/max/sum/count/last")
    begin, end = resolve_window(start=start, stop=stop, default="-7d")
    out: dict[str, Any] = {}
    for entry in eval_params(device_id, params):
        rows = _point_rows(entry, start=begin, stop=end, limit=MAX_ROWS)
        buckets: dict[int, list[float]] = {}
        for ts, value in rows:
            number = _num(value)
            if number is None or ts is None:
                continue
            key = int(_time.mktime(ts.timetuple()) // bucket) if isinstance(ts, dt.datetime) else 0
            buckets.setdefault(key, []).append(number)
        points = []
        for key in sorted(buckets):
            chunk = buckets[key]
            if func == "avg":
                agg_value = sum(chunk) / len(chunk)
            elif func == "min":
                agg_value = min(chunk)
            elif func == "max":
                agg_value = max(chunk)
            elif func == "sum":
                agg_value = sum(chunk)
            elif func == "count":
                agg_value = float(len(chunk))
            else:
                agg_value = chunk[-1]
            points.append(
                {
                    "t": _fmt(dt.datetime.fromtimestamp(key * bucket)),
                    "v": round(agg_value, 6),
                    "n": len(chunk),
                }
            )
        out[str(entry.get("param"))] = {"unit": entry.get("unit") or "", "points": points}
    return {
        "deviceId": device_id,
        "window": window,
        "fn": func,
        "start": _fmt(begin),
        "stop": _fmt(end),
        "series": out,
    }


def stats(device_id: str, *, params: Any = None, start: str = "", stop: str = "") -> dict[str, Any]:
    begin, end = resolve_window(start=start, stop=stop, default="-7d")
    out: dict[str, Any] = {}
    for entry in eval_params(device_id, params):
        rows = _point_rows(entry, start=begin, stop=end, limit=MAX_ROWS)
        numbers = [n for n in (_num(value) for _, value in rows) if n is not None]
        out[str(entry.get("param"))] = _summary(numbers, entry.get("unit") or "")
    return {"deviceId": device_id, "start": _fmt(begin), "stop": _fmt(end), "stats": out}


def _summary(numbers: list[float], unit: str = "") -> dict[str, Any]:
    count = len(numbers)
    if count == 0:
        return {
            "n": 0,
            "count": 0,
            "mean": None,
            "min": None,
            "max": None,
            "stdev": None,
            "unit": unit,
            "first": "",
            "last": "",
        }
    mean = sum(numbers) / count
    variance = sum((value - mean) ** 2 for value in numbers) / (count - 1) if count > 1 else 0.0
    return {
        "n": count,
        "count": count,
        "mean": round(mean, 6),
        "min": min(numbers),
        "max": max(numbers),
        "stdev": round(math.sqrt(variance), 6),
        "unit": unit,
        "first": "",
        "last": "",
    }


def samples(
    device_id: str,
    param: str,
    *,
    start: str = "",
    stop: str = "",
    limit: Any = None,
    profile: str = "raw",
    with_values: bool = False,
) -> dict[str, Any]:
    """``profile=spc`` 时按 SPC 惯例做**相邻极差去重**（同一时刻重复值只留一个）。"""
    entry = device_map.resolve(device_id, param)
    begin = _parse_time(start)
    end = _parse_time(stop)
    rows = _point_rows(entry, start=begin, stop=end, limit=_clamp_rows(limit), newest=True)
    out: list[dict[str, Any]] = []
    previous: float | None = None
    for ts, value in rows:
        number = _num(value)
        if number is None:
            continue
        if profile == "spc" and previous is not None and abs(number - previous) < 1e-12:
            continue
        previous = number
        item = {
            # 长城前端的折线图直接读 `ts_ms` / `value`（不是 `t` / `v`），
            # 两个键都带上：图用前者，其它页面用后者。
            "ts": _fmt(ts),
            "ts_ms": _ms(ts),
            "value": number,
            "t": _fmt(ts),
            "v": number,
        }
        if with_values:
            item["raw"] = str(value)
        out.append(item)
    numbers = [item["v"] for item in out]
    analyzer = _analyze(numbers)
    return {
        "deviceId": device_id,
        "param": entry.get("param"),
        "unit": entry.get("unit") or "",
        "profile": profile,
        "samples": out,
        "n": len(out),
        "summary": _summary(numbers, entry.get("unit") or ""),
        "analysis": analyzer,
        "start": _fmt(begin) if begin else "",
        "stop": _fmt(end) if end else "",
    }


def _analyze(numbers: list[float]) -> dict[str, Any]:
    """给 ``profile=spc`` 用的轻量判读（不做能力指数，能力在 quality 层算）。"""
    if len(numbers) < 2:
        return {"status": "insufficient_history", "note": "样本不足，无法估计过程波动"}
    center = sum(numbers) / len(numbers)
    diffs = [abs(numbers[i] - numbers[i - 1]) for i in range(1, len(numbers))]
    mr_bar = sum(diffs) / len(diffs) if diffs else 0.0
    sigma = mr_bar / 1.128 if mr_bar > 0 else 0.0
    if sigma <= 0:
        return {"status": "constant_column", "note": "样本无波动，无法绘制控制图"}
    return {
        "status": "ok",
        "center": round(center, 6),
        "sigma": round(sigma, 6),
        "mr_bar": round(mr_bar, 6),
        "ucl": round(center + 3 * sigma, 6),
        "lcl": round(center - 3 * sigma, 6),
    }


def readiness(
    device_id: str,
    param: str,
    *,
    start: str = "",
    stop: str = "",
) -> dict[str, Any]:
    """点位「能不能做统计」的前置体检 —— 前端抽屉第一屏就展示它。"""
    entry = device_map.resolve(device_id, param)
    guard = _guard(entry)
    if guard["skip"]:
        return {
            "deviceId": device_id,
            "param": entry.get("param"),
            "status": "unsupported",
            "usable": False,
            "n": 0,
            "skip": True,
            "reason": guard["reason"],
            "hint": guard["hint"],
        }
    begin = _parse_time(start)
    end = _parse_time(stop)
    rows = _point_rows(entry, start=begin, stop=end, limit=MAX_ROWS)
    numbers = [n for n in (_num(value) for _, value in rows) if n is not None]
    status = "ok"
    reason = ""
    hint = ""
    if not numbers:
        status, reason, hint = "empty", "窗口内没有数据", "把时间窗放宽或换一个点位"
    elif len(numbers) < 30:
        status, reason, hint = "insufficient_samples", f"只有 {len(numbers)} 个样本", "至少需要 30 个才能算 Cpk"
    elif max(numbers) - min(numbers) <= 0:
        status, reason, hint = "constant_column", "样本无波动", "这类点位只能看趋势，不能看能力"
    return {
        "deviceId": device_id,
        "param": entry.get("param"),
        "status": status,
        "usable": status == "ok",
        "n": len(numbers),
        "skip": False,
        "reason": reason,
        "hint": hint,
        "summary": _summary(numbers, entry.get("unit") or ""),
    }


# --------------------------------------------------------------------------- #
# 全局                                                                         #
# --------------------------------------------------------------------------- #


def _stats_cached(key: str, loader: Any, ttl: float = STATS_TTL) -> Any:
    with _LOCK:
        hit = _STATS_CACHE.get(key)
    if hit and (_time.time() - hit[0]) < ttl:
        return hit[1]
    value = loader()
    with _LOCK:
        _STATS_CACHE[key] = (_time.time(), value)
    return value


def count_rows(table: str) -> int:
    kit = _require_db()
    if table not in kit.known_tables():
        return 0
    soft = kit.soft_delete_filter(table)
    sql = f"SELECT COUNT(*) FROM [{table}]" + (f" WHERE {soft}" if soft else "")

    def load() -> int:
        res = _run(sql, max_rows=1, title=f"count:{table}")
        return int(res.rows[0][0]) if res.rows else 0

    return int(_stats_cached(f"count:{table}", load))


def _range_of(device_id: str | None = None) -> dict[str, Any]:
    """所有（或某个）设备真实有数的时间范围。"""

    def load() -> dict[str, Any]:
        kit = _require_db()
        table = "Pack_RouteProcessLifeCycle"
        time_column = "EndTime"
        sql = (
            f"SELECT MIN([{time_column}]) AS first_at, MAX([{time_column}]) AS last_at, "
            f"COUNT(*) AS n FROM [{table}] WHERE [{time_column}] IS NOT NULL"
        )
        if device_id:
            known = device_map.require_device(device_id)
            sql += f" AND StationCode = '{str(known.get('deviceId'))}'"
        res = _run(sql, max_rows=1, title="range")
        row = res.rows[0] if res.rows else (None, None, 0)
        return {"first": _fmt(row[0]), "last": _fmt(row[1]), "rows": int(row[2] or 0)}

    return _stats_cached(f"range:{device_id or '*'}", load)


def data_range() -> dict[str, Any]:
    payload = _range_of()
    payload["devices"] = {item["deviceId"]: _range_of(str(item["deviceId"])) for item in device_map.devices()}
    payload["now"] = _fmt(now())
    payload["ttl_seconds"] = int(STATS_TTL)
    return payload


def config_payload() -> dict[str, Any]:
    line = line_info()
    return {
        "line": line,
        "deviceGranularity": device_map.payload().get("deviceGranularity", "station"),
        "generatedAt": device_map.generated_at(),
        "devices": [
            {
                "deviceId": item.get("deviceId"),
                "deviceName": item.get("deviceName"),
                "pointCount": len(item.get("points") or []),
            }
            for item in device_map.devices()
        ],
        "limits": {"maxRows": MAX_ROWS, "defaultRows": DEFAULT_ROWS},
        "windows": ["-30min", "-1h", "-8h", "-1d", "-7d", "-30d"],
        "configPath": str(paths.CONF_DIR / "device_point_map.json"),
    }
