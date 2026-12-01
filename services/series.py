# -*- coding: utf-8 -*-
"""services.series —— 单点位拧紧曲线（InfluxDB ``tightening_result``）。

## 为什么不用 ``mes_tool_metric``

``mes_tool_metric`` 是**设备参数**表（扭矩/角度/温度/压力…），它的 tag 只有
``deviceId`` / ``paramCode`` / ``shift``，**没有 ``point_id``**；而工具与点位是
1:N 关系（``TQ-014`` 覆盖 ``LH-09…LH-14`` 六个点）。拿它当"点位曲线"画出来，
六个点的数据会混成一条 —— 视觉上看不出来，结论却全错。

真正带 ``point_id`` tag 的是 ``tightening_result``（与 MySQL 表同名同源）：
tag = ``line / point_id / shift / station / tool_id``，
field = ``final_angle / final_torque / ok / peak_torque / vin``。
一个点位一个 ``_time`` 对应 5 个 field。

## 时区

Influx 的 ``_time`` 永远是 UTC。数据集里的 ``08:49:40Z`` 对应 MySQL
``ts = 16:49:40``（+08:00）。因此这里一律用 ``envelope.fmt_time`` 输出
——它对 tz-aware 值会 ``astimezone(TZ)``，写进 MySQL 那一列的时间完全一致。

## 为什么两个 field 要查两次

``pivot()`` 会把 tag 差异（``shift`` A/B 是不同 series）折进同一行并报错，
所以 ``final_torque`` 与 ``ok`` 各查一次，按 ``_time`` 在 Python 里对齐。
两条 Flux 的 filter 只差 ``_field``，行集完全一致，对齐不会缺。
"""
from __future__ import annotations

import logging
from typing import Any, Iterable

from core.cache import ttl_cache
from routes.api_v1.envelope import fmt_time, nn, resolve_window

from services import points as points_service

log = logging.getLogger(__name__)

try:  # 包内相对导入（server 侧）
    from skills._shared import jac_env, jac_ts
except ImportError:  # pragma: no cover
    import jac_env  # type: ignore[no-redef]
    import jac_ts  # type: ignore[no-redef]

__all__ = [
    "BUCKET",
    "MEASUREMENT",
    "FIELD_VALUE",
    "FIELD_OK",
    "DEFAULT_LOOKBACK_DAYS",
    "PACKAGE_PER_POINT",
    "pair_value_status",
    "point_series",
    "package_series",
    "series_frame",
    "window_of",
]

#: 时序桶名（``jac_ts`` 里写死为 ``poc_ts``，这里允许用环境变量覆盖）
BUCKET = jac_env.get("JAC_INFLUXDB_BUCKET", "poc_ts")
MEASUREMENT = "tightening_result"
FIELD_VALUE = "final_torque"
FIELD_OK = "ok"

#: ``/spc/package`` 只带最近 N 个样本（前端画缩略曲线用）；
#: 完整曲线由 ``/spc/series`` 单独取，两个接口口径一致。
PACKAGE_PER_POINT = 300

#: 默认回溯天数。数据集是 92 个自然日（79 个生产日），45 天足够拿到
#: 每个点位 ~2,300 条记录，剪最近 300 条后覆盖约 6 个生产日。
DEFAULT_LOOKBACK_DAYS = 45

_STATUS_OK = "OK"
_STATUS_NOK = "NOK"


def _within_spec(point_id: str, value: float) -> bool:
    """仅用于"状态行缺失"时的兑底判定：值是否落在点位规格上下限内。

    正常情况下绝不走这里 —— 真正的合格判定以 Influx ``ok`` field 为准。
    点位不在主数据里、或规格上下限都缺失时返回 ``False``：
    这是**双重缺数**（既没状态又没规格），当成 NOK 报出来比脑默认合格安全。
    """
    meta = points_service.get_point(point_id) or {}
    lsl, usl = meta.get("lsl"), meta.get("usl")
    if lsl is None and usl is None:
        return False
    try:
        if lsl is not None and value < float(lsl):
            return False
        if usl is not None and value > float(usl):
            return False
    except (TypeError, ValueError):
        return False
    return True


def _range_clause(start: Any, end: Any, days: int) -> str:
    """把 ``start/end/days`` 翻译成 Flux ``range(...)`` 文本（UTC RFC3339）。"""
    window = resolve_window(start, end, days, default_days=DEFAULT_LOOKBACK_DAYS)
    return window.as_influx_range()


def window_of(start: Any = None, end: Any = None, days: int = 0) -> dict[str, Any]:
    """曲线实际生效的时间窗 ``{start, stop, days}``。

    ``/spc/package`` 里 **曲线（45 天）与 Cpk（14 天）默认窗口不同**，
    以前只把 Cpk 那个窗口下发给前端，于是页面上"这个点 300 条样本"
    和"近 14 天 Cpk"被当成了同一段时间。两个窗口都发，页面才能各标各的。
    """
    window = resolve_window(start, end, days, default_days=DEFAULT_LOOKBACK_DAYS)
    params = window.as_params()
    params["days"] = int(days or 0) or DEFAULT_LOOKBACK_DAYS
    return params


def _flux(field: str, range_clause: str, *, point: str | None, shift: str | None, per_point: int) -> str:
    """拼一条"按点位分组、取最近 N 条、再按时间升序"的 Flux 查询。

    ``limit()`` 在 Flux 里作用在**每张表**上，所以先按 ``point_id`` group
    再 desc 排序取 N，就等价于"每个点位最近 N 条"。末尾再升序一次，
    让调用方拿到的永远是时间递增的数组。
    """
    filters = [
        f'r._measurement == "{MEASUREMENT}"',
        f'r._field == "{field}"',
    ]
    pid = nn(point)
    if pid:
        filters.append(f'r.point_id == "{pid}"')
    sh = (nn(shift) or "").strip().upper()
    if sh in ("A", "B"):
        filters.append(f'r.shift == "{sh}"')

    cond = " and ".join(filters)
    lines = [
        f'from(bucket: "{BUCKET}")',
        f"  |> {range_clause}",
        f"  |> filter(fn: (r) => {cond})",
        '  |> group(columns: ["point_id"])',
        '  |> sort(columns: ["_time"], desc: true)',
        f"  |> limit(n: {int(per_point)})",
        '  |> sort(columns: ["_time"])',
    ]
    return "\n".join(lines)


def pair_value_status(
    value_rows: Iterable[dict], ok_rows: Iterable[dict]
) -> tuple[dict[str, list[list[Any]]], int]:
    """把两条 Flux 结果按 ``点号 → [[时间, 扭矩, 状态]]`` 对齐。

    **公开函数**：``services.ts`` 的 ``/ts/samples`` 也要用同一套对齐逻辑，
    两处各写一份必然漂移（尤其在「缺状态行怎么算」这种口径上）。

    Returns:
        ``(series, 无状态行条数)``。

    Note:
        对齐靠 ``(point_id, _time)``。两条 Flux 只是 ``_field`` 不同，正常情况下
        行集一致；但**一旦不一致**（例如 ``ok`` 侧采集断了、或某批次只写了扭矩），
        旧代码把缺行当成 ``OK``：

        ```python
        status = _STATUS_OK if ok_map.get((pid, ts), True) else _STATUS_NOK
        ```

        结果是"没采到判定结果"在曲线上显示为合格 —— 缺陷方向恰好错反了，
        而且因为是默认值，日志里连一个字都没有。现在改为：缺状态行时退回
        **规格判定**（值在 LSL/USL 内视为合格），并把这个次数报给调用方。
    """
    ok_map: dict[tuple[str, Any], bool] = {}
    for row in ok_rows:
        pid = nn(row.get("point_id")) or ""
        ok_map[(pid, row.get("_time"))] = bool(row.get("_value"))

    out: dict[str, list[list[Any]]] = {}
    fallback = 0
    for row in value_rows:
        pid = nn(row.get("point_id")) or ""
        if not pid:
            continue
        ts = row.get("_time")
        raw = row.get("_value")
        if raw is None or ts is None:
            continue
        try:
            value = round(float(raw), 3)
        except (TypeError, ValueError):
            continue
        flag = ok_map.get((pid, ts))
        if flag is None:
            fallback += 1
            status = _STATUS_OK if _within_spec(pid, value) else _STATUS_NOK
        else:
            status = _STATUS_OK if flag else _STATUS_NOK
        out.setdefault(pid, []).append([fmt_time(ts), value, status])
    return out, fallback


@ttl_cache(120, name="services.series.package_series")
def package_series(
    *,
    start: str | None = None,
    end: str | None = None,
    days: int = 0,
    per_point: int = PACKAGE_PER_POINT,
) -> dict[str, list[list[Any]]]:
    """全部 56 个点位的最近 ``per_point`` 条样本（``/spc/package`` 的 ``series``）。

    Returns:
        ``{point_id: [[YYYY-MM-DD HH:mm:ss, float, "OK"|"NOK"], ...]}``，时间升序。

    Note:
        ``/spc/package`` 的 ``series`` 必须与 ``limits`` **点位集合完全一致**
        （``tools/contract_check.py`` 断言 ``set(limits) == set(series)``），
        所以这里不管有没有数据都铺满 56 个键 —— 缺数据的点给空数组，
        契约检查会把它判成异常，正好暴露"数据接入断了"而不是静默跳过。
    """
    n = max(1, min(int(per_point or PACKAGE_PER_POINT), 5000))
    range_clause = _range_clause(start, end, days)

    values = jac_ts.query(_flux(FIELD_VALUE, range_clause, point=None, shift=None, per_point=n))
    oks = jac_ts.query(_flux(FIELD_OK, range_clause, point=None, shift=None, per_point=n))

    paired, fallback = pair_value_status(values, oks)
    if fallback:
        # 不是致命错误（曲线还能画），但必须闹一声：说明 ok 与 final_torque
        # 两条 series 行集已经不一致，数据链路出问题了。
        log.warning(
            "series.package_series: %d 条样本缺少 ok 状态行，已按规格上下限兑底",
            fallback,
        )
    out: dict[str, list[list[Any]]] = {}
    for pid in points_service.POINT_IDS:
        out[pid] = paired.get(pid) or []
    # 兜底：主数据缺失但时序里有的点也带上，避免"有数据却看不到"
    for pid, rows in paired.items():
        out.setdefault(pid, rows)
    return out


def point_series(
    point: str,
    *,
    start: str | None = None,
    end: str | None = None,
    days: int = 0,
    shift: str | None = None,
    status: str | None = None,
    limit: int = 5000,
) -> dict[str, Any]:
    """单点位完整曲线（``/spc/series``）。

    Args:
        point: 点位 ID；不存在抛 ``UNKNOWN_POINT``。
        shift: ``A``/``B``，其余值忽略。
        status: ``OK``/``NOK``，按拧紧结果过滤（大小写不敏感）。
        limit: 最多返回多少条，超出时保留**最近**的。

    Returns:
        ``{point, part, station, tool, target, lsl, usl, series, n, trend}``

    ``trend`` 是给"曲线页面板"直接用的极值信息，免得前端再扫一遍数组。
    """
    meta = points_service.require_point(point)
    pid = meta["point_id"]
    n = max(1, min(int(limit or 5000), 20000))
    range_clause = _range_clause(start, end, days)

    values = jac_ts.query(_flux(FIELD_VALUE, range_clause, point=pid, shift=shift, per_point=n))
    oks = jac_ts.query(_flux(FIELD_OK, range_clause, point=pid, shift=shift, per_point=n))
    paired, fallback = pair_value_status(values, oks)
    if fallback:
        log.warning(
            "series.point_series(%s): %d 条样本缺少 ok 状态行，已按规格上下限兑底",
            pid,
            fallback,
        )
    rows = paired.get(pid) or []

    wanted = (nn(status) or "").strip().upper()
    if wanted in (_STATUS_OK, _STATUS_NOK):
        rows = [r for r in rows if r[2] == wanted]

    numbers = [float(r[1]) for r in rows]
    trend: dict[str, Any] = {"n": len(numbers)}
    if numbers:
        trend.update(
            {
                "min": min(numbers),
                "max": max(numbers),
                "mean": round(sum(numbers) / len(numbers), 3),
                "first": numbers[0],
                "last": numbers[-1],
                "nok": sum(1 for r in rows if r[2] == _STATUS_NOK),
            }
        )

    window = resolve_window(start, end, days, default_days=DEFAULT_LOOKBACK_DAYS)
    return {
        "point": pid,
        "part": meta["part"],
        "station": meta["station"],
        "tool": meta["tool"],
        "crit": meta["crit"],
        "target": meta["target"],
        "lsl": meta["lsl"],
        "usl": meta["usl"],
        "unit": "N·m",
        "series": rows,
        "n": len(rows),
        "trend": trend,
        # 查询窗口 vs 实际数据覆盖范围：窗口可能比数据宽，页面图注要写后者
        "start": fmt_time(window.start),
        "stop": fmt_time(window.stop),
        "dataStart": rows[0][0] if rows else None,
        "dataStop": rows[-1][0] if rows else None,
    }


def series_frame(point: str, **kwargs: Any) -> list[list[Any]]:
    """只要 ``[[时间, 数值, 状态]]`` 数组本身（给需要内嵌曲线的接口复用）。"""
    return point_series(point, **kwargs)["series"]
