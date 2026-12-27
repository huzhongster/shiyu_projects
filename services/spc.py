# -*- coding: utf-8 -*-
"""services.spc —— SPC 数据包（``/spc/{package,series,cpk}`` 的 ``data``）。

## ``/spc/package`` 的四块内容

| 键 | 来源 | 说明 |
|---|---|---|
| ``limits`` | ``services.points.limits_payload()`` | 56 参数点 × ``{ucl,cl,lcl,part,station,equipment,crit,unit,process}`` |
| ``series`` | ``services.series.package_series()`` | 每点位最近 300 条 ``[时间, 数值, OK/NOK]`` |
| ``cpk``    | ``services.quality`` | 滚动窗口（默认 14 天）现算 |
| ``events`` | MySQL ``mes_spc_event`` | 30 条判异记录，浮点已 round(3) |

**``limits`` 与 ``series`` 的点位集合必须完全一致** —— 前端图表按
``limits`` 建下拉、按 ``series[选中点]`` 画图，少一个键就会画到空白。
``tools/contract_check.py`` 对此有硬断言（``set(limits) == set(series)``），
所以 ``include_series=0`` 是**唯一**会打破该等式的组合，接口文档里已注明。

## ``lcl/cl/ucl`` 是规格限不是控制限

本 POC 没有独立的统计控制限表（``jac_spc_limits`` 是空的，Phase C 才回填），
所以 ``limits`` 一律取 ``conf/jac_spec_limits.json`` 的规格限，
并在 ``limitsSource`` / ``source`` 里显式标注 ``spec``。调用方若要真正的
3σ 控制限，应走 ``/spc/limits``（Phase C，当前 501）。

## 事件表的两个坑

1. `mes_spc_event` 的 ``actual_value / lcl / cl / ucl`` 是 float 直落库，
   有 ``30.800000000000004``、``7.727851747174124`` 这类脏值 → 统一 round(3)。
2. ``vin`` 有 15 行是 ``\\N``（批量预警不对应具体车辆）→ 输出 **``null``**，
   由前端渲染成「—」。**不要**输出字面量 ``"\\N"``：那是 CSV 的空值标记，
   不是业务语义。
"""
from __future__ import annotations

from typing import Any

from routes.api_v1.envelope import (
    as_float,
    clamp_int,
    flag,
    fmt_time,
    nn,
    now,
    round_or_none,
)

from services import points as points_service
from services import quality, series as series_service

try:  # 包内相对导入（server 侧）
    from skills._shared import jac_db
except ImportError:  # pragma: no cover
    import jac_db  # type: ignore[no-redef]

__all__ = [
    "SPC_LEVELS",
    "events",
    "event_stats",
    "package",
    "series",
    "cpk",
]

#: 报警等级三档（与 ``overview.SPC_LEVELS`` 同源同序）
SPC_LEVELS = ("红灯", "判异", "预警")

_EVENT_SQL = (
    "SELECT spc_id, point_id, monitor_param, chart_type, rule_name, trigger_time, "
    "       actual_value, lcl, cl, ucl, alarm_level, vin, disposition "
    "FROM mes_spc_event"
)


def _round3(value: Any) -> float | None:
    return round_or_none(as_float(value), 3)


def _event_row(row: dict[str, Any]) -> dict[str, Any]:
    """``mes_spc_event`` 一行 → 前端事件对象。"""
    return {
        "id": nn(row.get("spc_id")) or "",
        "point": nn(row.get("point_id")) or "",
        "rule": nn(row.get("rule_name")) or "",
        "time": fmt_time(row.get("trigger_time")),
        "value": _round3(row.get("actual_value")),
        "level": nn(row.get("alarm_level")) or "",
        "vin": nn(row.get("vin")),
        "param": nn(row.get("monitor_param")) or "",
        "chart": nn(row.get("chart_type")) or "",
        "lcl": _round3(row.get("lcl")),
        "cl": _round3(row.get("cl")),
        "ucl": _round3(row.get("ucl")),
        "disposition": nn(row.get("disposition")),
    }


def events(point: str | None = None, *, limit: int = 500) -> list[dict[str, Any]]:
    """判异事件列表，**按触发时间倒序**（最新的红灯排最前）。

    Args:
        point: 只看某个点位；``None`` 表示全部（默认 30 条）。
        limit: 上限，默认 500 足够装下全量。
    """
    where, params = "", []
    pid = nn(point)
    if pid:
        where, params = " WHERE point_id = %s", [pid]

    rows = jac_db.query(
        f"{_EVENT_SQL}{where} ORDER BY trigger_time DESC, spc_id DESC",
        params,
        limit=clamp_int(limit, 500, lo=1, hi=5000),
    )
    return [_event_row(r) for r in rows]


def event_stats(items: list[dict[str, Any]] | None = None) -> dict[str, int]:
    """事件按等级计数，三档**恒在**（页面用固定中文键取值）。"""
    rows = items if items is not None else events()
    stats: dict[str, int] = {lv: 0 for lv in SPC_LEVELS}
    for item in rows:
        key = item.get("level") or ""
        if key:
            stats[key] = stats.get(key, 0) + 1
    return stats


def package(
    *,
    days: int = 0,
    start: str | None = None,
    end: str | None = None,
    point: str | None = None,
    include_series: int = 1,
    series_limit: int = series_service.PACKAGE_PER_POINT,
    shift: str | None = None,
) -> dict[str, Any]:
    """SPC 页首屏全量数据。

    Args:
        days: ``0`` = 各块用默认窗口（series 45 天、Cpk 14 天）；``>0`` 统一收窄。
        point: **只用于过滤 ``events``**。``limits`` / ``series`` / ``cpk``
            恒为 56 点位全集 —— 三者点位集合必须一致，不能被单点过滤破坏。
        include_series: ``0`` 时省略 ``series``（首屏省 400KB，改由
            ``/spc/series`` 按需拉单点）。**此时 ``series`` 与 ``limits``
            的点位集合不再相等**，契约检查只在默认值下成立。
        series_limit: 每点位返回的样本数上限（默认 300，上限 2000）。
        shift: ``A``/``B`` 班次过滤，只影响 ``cpk``。

    Returns:
        ``{limits, series, cpk, events, eventStats, cpkWindow, limitsSource, pointCount}``
    """
    d = clamp_int(days, 0, lo=0, hi=365)
    want_series = flag(include_series, True)

    limits = points_service.limits_payload()

    cap = quality.summary(start=start, end=end, days=d, shift=shift)
    cpk_map = quality.cpk_map(start=start, end=end, days=d, shift=shift)

    # 控制限（SCL）= 实测均值 ± 3σ_within，与**规格限**是两回事，不能共用。
    # 旧实现把 ``ucl/cl/lcl`` 直接填成 ``usl/target/lsl``：图上写着 UCL、画的却是
    # 规格线。后果是"1 点超出 3σ"这条最常见的判异规则在图上永远看不到 ——
    # 既然线就是规格线，点出不了规格就不可能出线。这不是美观问题，
    # 而是把控制图退化成了规格卡尺。
    # 现在两套线都给：``sclUcl/sclCl/sclLcl``（数据算的）与
    # ``ucl/cl/lcl``（保持旧契约，值仍是规格限，``source`` 写清楚）。
    stats = quality.point_stats(start=start, end=end, days=d, shift=shift)
    for pid, lim in limits.items():
        item = stats.get(pid) or {}
        mu = as_float(item.get("mean"))
        sw = as_float(item.get("sdWithin"))
        if mu is not None and sw and sw > 0:
            lim["sclUcl"] = round_or_none(mu + 3.0 * sw, 3)
            lim["sclCl"] = round_or_none(mu, 3)
            lim["sclLcl"] = round_or_none(mu - 3.0 * sw, 3)
            lim["sclN"] = int(item.get("n") or 0)
        else:
            lim["sclUcl"] = lim["sclCl"] = lim["sclLcl"] = None
            lim["sclN"] = int(item.get("n") or 0)

    payload: dict[str, Any] = {
        "limits": limits,
        "series": (
            series_service.package_series(
                start=start,
                end=end,
                days=d,
                per_point=clamp_int(series_limit, series_service.PACKAGE_PER_POINT, lo=1, hi=2000),
            )
            if want_series
            else {}
        ),
        "cpk": cpk_map,
        # 每个点位的决策指数取自哪个口径（``within``=Cpk / ``overall``=Ppk）。
        # 页面上写"Cpk = 0.905"其实是 Ppk，前端拿到 basis 才能写对标签；
        # 不写标签就会把一个叫 Cpk 的数当 Ppk 用 —— 这正是本次修正的原始缺陷。
        "cpkBasis": {pid: (stats.get(pid) or {}).get("basis") for pid in cpk_map},
        "events": events(point),
        "cpkWindow": cap["window"],
        # 曲线窗口与 Cpk 窗口**不是同一段**（默认 45 天 vs 14 天），
        # 两个都下发，页面才能各自标注；只发一个必然误导。
        "seriesWindow": series_service.window_of(start, end, d) if want_series else None,
        "cpkAvg": cap["cpkAvg"],
        "cpkLow": cap["cpkLow"],
        "cpkGrade": cap["cpkGrade"],
        "limitsSource": "spec+scl",
        "seriesLimit": clamp_int(series_limit, series_service.PACKAGE_PER_POINT, lo=1, hi=2000),
        "seriesOmitted": not want_series,
        "pointCount": len(limits),
        "generatedAt": fmt_time(now()),
    }
    payload["eventStats"] = event_stats(payload["events"])
    return payload


def series(
    point: str,
    *,
    start: str | None = None,
    end: str | None = None,
    days: int = 0,
    shift: str | None = None,
    status: str | None = None,
    limit: int = 5000,
) -> dict[str, Any]:
    """单点位完整曲线（``GET /api/v1/spc/series``）。"""
    return series_service.point_series(
        point,
        start=start,
        end=end,
        days=days,
        shift=shift,
        status=status,
        limit=limit,
    )


def cpk(
    point: str,
    *,
    start: str | None = None,
    end: str | None = None,
    days: int = 0,
    shift: str | None = None,
) -> dict[str, Any]:
    """单点位工序能力（``GET /api/v1/spc/cpk``）。

    ``days=0``（默认）→ :data:`services.quality.DEFAULT_CPK_DAYS`（14 天），
    与 ``/spc/package`` 页面上的 ``cpk`` **同一口径**。

    旧默认是 90 天：同一个点位，页面上（14 天）和本接口（90 天）会给出两个
    不同的 Cpk —— 90 天窗口把 11 月的漂移稀释掉了，实测全窗最低 1.647，
    看着全是优秀，而近 14 天有 7 个点位掉到 0.9×。调用方要长窗口请显式
    传 ``?days=90``。
    """
    report = quality.cpk_of(point, start=start, end=end, days=days, shift=shift)
    w_start, w_stop, w_days = quality.cpk_window(days, start, end)
    report["window"] = {"start": w_start, "stop": w_stop, "days": w_days}
    report["threshold"] = quality.CPK_ADEQUATE
    return report
