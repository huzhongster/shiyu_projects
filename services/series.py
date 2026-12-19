# -*- coding: utf-8 -*-
"""services.series —— 单参数点涂装曲线（MySQL ``mes_paint_param_result``）。

## 数据源

涂装参数曲线读的是 **MySQL 事实表** ``mes_paint_param_result`` ——
``measure_value``（数值）与 ``status_code``（OK/NOK）在同一行，
所以不再需要"两条时序按时间戳对齐"那套逻辑，一次 SQL 就够。

## 为什么不用设备时序表

TDengine ``st_equip_metric`` 是**设备六测点**（振动/温度/电流/转速…），维度是
``设备 × 时刻``，**没有 ``point_id``**；而设备与工艺参数点是 1:N 关系。
拿它当"参数点曲线"画出来，多个参数会混成一条 —— 视觉上看不出来，结论却全错。

## 性能

``idx_point_ts(point_id, ts)`` 覆盖 ``PARTITION BY point_id ORDER BY ts DESC``
的取数；56 个点位的首屏（每点最近 300 条）实测约 0.2 s，缓存 120 s。
"""
from __future__ import annotations

import logging
from typing import Any

from core.cache import ttl_cache
from routes.api_v1.envelope import fmt_time, nn, resolve_window

from services import points as points_service

try:  # 包内相对导入（server 侧）
    from skills._shared import jac_db
except ImportError:  # pragma: no cover
    import jac_db  # type: ignore[no-redef]

log = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_LOOKBACK_DAYS",
    "PACKAGE_PER_POINT",
    "TABLE",
    "package_series",
    "point_series",
    "series_frame",
    "status_of",
    "window_of",
]

#: 涂装工艺参数结果事实表（与涂装 MES 在线检测写入的同一张表）
TABLE = "mes_paint_param_result"

#: ``/spc/package`` 只带最近 N 个样本（前端画缩略曲线用）；
#: 完整曲线由 ``/spc/series`` 单独取，两个接口口径一致。
PACKAGE_PER_POINT = 300

#: 默认回溯天数。数据集是 92 个自然日（79 个生产日），45 天足够拿到
#: 每个点位 ~2,300 条记录，剪最近 300 条后覆盖约 6 个生产日。
DEFAULT_LOOKBACK_DAYS = 45

_STATUS_OK = "OK"
_STATUS_NOK = "NOK"


#: 取数 SQL 模板：按点位分区、按时间倒序编号，再保留每点前 N 条。
#: 不用 ``GROUP BY`` —— 窗口函数能同时拿到“每点最近 N 条”与原始时间序，
#: 而 ``GROUP BY point_id`` 会丢掉行级信息（正是画点图需要的东西）。
_SQL_POINTS = (
    "SELECT point_id, ts, measure_value, status_code FROM ("
    "  SELECT point_id, ts, measure_value, status_code, "
    "         ROW_NUMBER() OVER (PARTITION BY point_id ORDER BY ts DESC) AS rn "
    f"  FROM {TABLE}{{where}}"
    ") t WHERE rn <= %s ORDER BY point_id, ts"
)

_SQL_POINT = (
    "SELECT point_id, ts, measure_value, status_code FROM ("
    "  SELECT point_id, ts, measure_value, status_code, "
    "         ROW_NUMBER() OVER (PARTITION BY point_id ORDER BY ts DESC) AS rn "
    f"  FROM {TABLE}{{where}}"
    ") t WHERE rn <= %s ORDER BY ts"
)


def _within_spec(point_id: str, value: float) -> bool:
    """仅用于"状态行缺失"时的兑底判定：值是否落在点位规格上下限内。

    正常情况不走这里 —— 真正的合格判定以 ``status_code`` 为准。
    点位不在主数据里、或规格上下限都缺失时返回 ``False``：
    这是**双重缺数**（既没状态又没规格），当成 NOK 报出来比默认合格安全。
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


def _where(window: Any, point: str | None, shift: str | None) -> tuple[str, list[Any]]:
    """拼 ``WHERE`` 片段与参数（参数化，永不拼字符串）。"""
    clause, params = window.as_sql("ts")
    parts = [f"{clause}"] if clause else []
    if point:
        parts.append("point_id = %s")
        params.append(point)
    sh = (nn(shift) or "").strip().upper()
    if sh in ("A", "B"):
        parts.append("shift = %s")
        params.append(sh)
    return (" WHERE " + " AND ".join(parts)) if parts else "", params


def _fetch(
    window: Any, *, point: str | None = None, shift: str | None = None, per_point: int = PACKAGE_PER_POINT
) -> list[dict[str, Any]]:
    """取「每个点位最近 ``per_point`` 条」原始行（时间升序）。

    Note:
        ``LIMIT`` 没法表达"每个点位各取 N 条"，所以用窗口函数
        ``ROW_NUMBER() OVER (PARTITION BY point_id ORDER BY ts DESC)`` 先编号
        再过滤 —— 与 ``services.quality`` 里算 Cpk 的取数方式一致。
    """
    where, params = _where(window, point, shift)
    sql = (_SQL_POINT if point else _SQL_POINTS).format(where=where)
    return jac_db.query(sql, [*params, max(1, int(per_point))])


def status_of(point_id: str, value: float, status_code: Any = None) -> str:
    """行级合格判定：优先用 ``status_code``，缺失时退回规格上下限。

    **公开函数**：``services.ts`` 的 ``/ts/samples`` 也用同一套判定，
    两处各写一份必然漂移。

    Args:
        point_id: 参数点 ID（查规格用）。
        value: 涂装参数实测值（膜厚/色差/炉温等）。
        status_code: 库里那行的 ``status_code``（``OK`` / ``NOK``）。

    Note:
        旧实现在 `ok` 侧缺行时默认按合格处理 —— “没采到判定结果”在曲线上
        显示为合格，缺陷方向恰好错反。现在缺状态时退回**规格判定**，
        无效值（空/异常码）也不会被当成合格。
    """
    flag = (nn(status_code) or "").strip().upper()
    if flag in (_STATUS_OK, _STATUS_NOK):
        return flag
    return _STATUS_OK if _within_spec(point_id, value) else _STATUS_NOK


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
    window = resolve_window(start, end, days, default_days=DEFAULT_LOOKBACK_DAYS)

    out: dict[str, list[list[Any]]] = {pid: [] for pid in points_service.POINT_IDS}
    for row in _fetch(window, per_point=n):
        pid = nn(row.get("point_id")) or ""
        ts, raw = row.get("ts"), row.get("measure_value")
        if not pid or ts is None or raw is None:
            continue
        try:
            value = round(float(raw), 3)
        except (TypeError, ValueError):
            continue
        out.setdefault(pid, []).append([fmt_time(ts), value, status_of(pid, value, row.get("status_code"))])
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
        status: ``OK``/``NOK``，按涂装参数结果过滤（大小写不敏感）。
        limit: 最多返回多少条，超出时保留**最近**的。

    Returns:
        ``{point, part, station, equipment, target, lsl, usl, unit, series, n, trend}``

    ``trend`` 是给"曲线页面板"直接用的极值信息，免得前端再扫一遍数组。
    """
    meta = points_service.require_point(point)
    pid = meta["point_id"]
    n = max(1, min(int(limit or 5000), 20000))
    window = resolve_window(start, end, days, default_days=DEFAULT_LOOKBACK_DAYS)

    rows: list[list[Any]] = []
    for row in _fetch(window, point=pid, shift=shift, per_point=n):
        ts, raw = row.get("ts"), row.get("measure_value")
        if ts is None or raw is None:
            continue
        try:
            value = round(float(raw), 3)
        except (TypeError, ValueError):
            continue
        rows.append([fmt_time(ts), value, status_of(pid, value, row.get("status_code"))])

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

    return {
        "point": pid,
        "part": meta["part"],
        "station": meta["station"],
        "equipment": meta["equipment"],
        "crit": meta["crit"],
        "target": meta["target"],
        "lsl": meta["lsl"],
        "usl": meta["usl"],
        "unit": meta["unit"],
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
