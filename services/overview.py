# -*- coding: utf-8 -*-
"""services.overview —— 首页 KPI 包（``GET /api/v1/overview/kpi`` 的 ``data``）。

一次请求要凑齐 12 个指标，来源横跨三个存储：

| 指标 | 来源 |
|---|---|
| ``vehicles`` / ``paintRecords`` / ``okRate`` / ``nokCount`` | MySQL ``mes_vehicle`` / ``mes_paint_param_result`` |
| ``defectCount`` / ``defectTop`` | MySQL ``mes_defect_event`` |
| ``spc.total`` / ``spc.levels`` | MySQL ``mes_spc_event`` 按 ``alarm_level`` |
| ``rwClosed`` / ``rwOpen`` | ``services.rectify``（MySQL ``mes_rectify_order`` ∪ 归档 ``jac_rectify_ticket``）按 ``status`` |
| ``minHealth`` / ``worstEquipment`` | MySQL ``mes_equipment_health`` 最新快照 |
| ``cpkAvg`` / ``cpkLow`` | ``services.quality``（现算，不落库） |
| ``dailyTrend`` | MySQL ``mes_paint_param_result`` 按日聚合 |
| ``lines`` | TDengine ``st_equip_metric`` 按 ``area_name`` 计数 |

## 两个窗口，别混

* **累计口径**（``vehicles`` / ``paintRecords`` / ``okRate`` / ``nokCount`` /
  ``defectCount`` / ``spc`` / ``rwClosed`` / ``rwOpen`` / ``minHealth``）
  —— 默认**全量 92 天**。这是"这个月干了多少活"的答案，
  给个 7 天窗口会得到看不出规模的数字。
* **趋势 / 能力口径**（``dailyTrend`` / ``cpkAvg`` / ``cpkLow``）
  —— 默认近 21 天 / 近 14 天。这是"现在好不好"的答案。

两者都受 ``?days=`` 影响：``days>0`` 时统一按该窗口取数。
每个块的窗口都回了落在 payload 的 ``*Window`` 字段里，页面标题可以直接引用，
读者不会把"近 14 天 Cpk"误当成"终身 Cpk"。

## 红线

* ``okRate`` 是 **0–100 百分数**，不是 0–1 小数。
* ``cpkLow`` 永远是 ``dict``（没有低能力点位时是 ``{}``），**不能是 ``null``**
  —— 前端直接 ``Object.entries(cpkLow)``，null 会白屏。
* ``dailyTrend`` 必须按日期**升序**且非空（前端按数组顺序直接画柱）。
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from core.cache import ttl_cache
from routes.api_v1.envelope import (
    as_float,
    clamp_int,
    fmt_time,
    nn,
    now,
    round_or_none,
)

from services import quality

try:  # 包内相对导入（server 侧）
    from skills._shared import jac_db, jac_ts
except ImportError:  # pragma: no cover
    import jac_db  # type: ignore[no-redef]
    import jac_ts  # type: ignore[no-redef]

log = logging.getLogger(__name__)

__all__ = [
    "DAYS_TREND",
    "SPC_LEVELS",
    "kpi",
]

#: 趋势图默认天数（84 天全量画成柱状图标签会糊成一片）
DAYS_TREND = 21

#: SPC 报警等级的固定三档（顺序即页面展示顺序）
SPC_LEVELS = ("红灯", "判异", "预警")


def _recent_bounds(n_days: int) -> tuple[str, str]:
    """最近 ``n_days`` 个自然日的 ``(start, end)``（整天边界）。"""
    stop = now().date()
    begin = stop - timedelta(days=max(1, int(n_days)) - 1)
    return f"{begin}", f"{stop} 23:59:59"


def _dataset_bounds(days: int, start: str | None, end: str | None) -> tuple[str | None, str | None]:
    """累计口径的时间窗：``days>0`` 或显式给了 start/end 才收窄，否则全量。"""
    s = nn(start)
    e = nn(end)
    if s or e:
        return s, e
    if int(days or 0) > 0:
        return _recent_bounds(clamp_int(days, 0, lo=1, hi=365))
    return None, None


def _where(ts_col: str, start: str | None, end: str | None, extra: list[str] | None = None) -> tuple[str, list[Any]]:
    """拼 ``WHERE`` 片段（无窗口时省略），``extra`` 是额外条件（已含占位符）。"""
    clauses: list[str] = list(extra or [])
    params: list[Any] = []
    if start:
        clauses.append(f"{ts_col} >= %s")
        params.append(start)
    if end:
        clauses.append(f"{ts_col} <= %s")
        params.append(end)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _counts(start: str | None, end: str | None) -> dict[str, Any]:
    """车身数 / 涂装参数记录 / OK / NOK —— 一条聚合搞定后两个。"""
    # 车辆表的时间列叫 ``produce_date``（DATE），不是 ``create_time``；
    # 写错列名时只要没带时间窗就不会报错（WHERE 为空），一带 ``days`` 就 500。
    vehicles_where, vehicles_params = _where("produce_date", start, end)
    vehicles = jac_db.scalar(f"SELECT COUNT(*) FROM mes_vehicle{vehicles_where}", vehicles_params, default=0)

    where, params = _where("ts", start, end)
    row = jac_db.query_one(
        "SELECT COUNT(*) AS n, "
        "       SUM(status_code = 'OK') AS n_ok, "
        "       SUM(status_code = 'NOK') AS n_nok "
        f"FROM mes_paint_param_result{where}",
        params,
    ) or {}
    n = int(row.get("n") or 0)
    n_ok = int(row.get("n_ok") or 0)
    n_nok = int(row.get("n_nok") or 0)
    return {
        "vehicles": int(vehicles or 0),
        "paintRecords": n,
        "okCount": n_ok,
        "nokCount": n_nok,
        "okRate": round(100.0 * n_ok / n, 2) if n else None,
    }


def _defects(start: str | None, end: str | None) -> dict[str, Any]:
    """缺陷总数 + Top5 缺陷代码（首页"主要缺陷"小表）。"""
    where, params = _where("detect_time", start, end)
    total = jac_db.scalar(f"SELECT COUNT(*) FROM mes_defect_event{where}", params, default=0)
    top_rows = jac_db.query(
        "SELECT defect_code, COUNT(*) AS n FROM mes_defect_event"
        f"{where} GROUP BY defect_code ORDER BY n DESC, defect_code",
        params,
        limit=5,
    )
    return {
        "defectCount": int(total or 0),
        "defectTop": [
            {"code": nn(r.get("defect_code")) or "", "count": int(r.get("n") or 0)}
            for r in top_rows
        ],
    }


def _spc_levels(start: str | None, end: str | None) -> dict[str, Any]:
    """SPC 报警按等级分档；三档**必须全在**（页面用固定中文键取值）。"""
    where, params = _where("trigger_time", start, end)
    rows = jac_db.query(
        "SELECT alarm_level, COUNT(*) AS n FROM mes_spc_event"
        f"{where} GROUP BY alarm_level",
        params,
        limit=50,
    )
    levels: dict[str, int] = {lv: 0 for lv in SPC_LEVELS}
    for row in rows:
        key = nn(row.get("alarm_level")) or ""
        if key:
            levels[key] = int(row.get("n") or 0)
    return {"total": sum(levels.values()), "levels": levels}


def _rectify() -> dict[str, Any]:
    """整改单闭环情况（全量，不受时间窗影响 —— 未闭环的单子不分月份）。

    口径**复用 ``services.rectify``**：``mes_rectify_order`` ∪ 归档库
    ``jac_rectify_ticket``。只读 MES 表是不够的 —— 巡检中心和对话派出的
    工单落在归档库，首页若只数 MES，``overview.rwOpen`` 就会比整改中心
    少几条，AC-11「列表口径 == overview 计数」会直接挂。

    归档库不可达时退回只读 MES 口径，不让首页 500。
    """
    try:
        from services import rectify as rectify_service  # 延迟导入，避免循环依赖

        stat = rectify_service.stats()
        return {"rwClosed": int(stat["closed"]), "rwOpen": int(stat["open"])}
    except Exception:  # pragma: no cover - 归档库未建/无权限
        pass

    rows = jac_db.query(
        "SELECT status, COUNT(*) AS n FROM mes_rectify_order GROUP BY status",
        limit=50,
    )
    closed = open_ = 0
    for row in rows:
        status = nn(row.get("status")) or ""
        n = int(row.get("n") or 0)
        if status == "已闭环":
            closed += n
        else:
            open_ += n
    return {"rwClosed": closed, "rwOpen": open_}


def _health() -> dict[str, Any]:
    """最新快照的设备健康度：最低分 + 该设备。"""
    row = jac_db.query_one(
        "SELECT equipment_id, health_score, degrade_metric, current_value, threshold_value, "
        "       root_cause_cat, confidence, snapshot_date "
        "FROM mes_equipment_health "
        "WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM mes_equipment_health) "
        "ORDER BY health_score, equipment_id LIMIT 1"
    ) or {}
    score = as_float(row.get("health_score"))
    return {
        "minHealth": round_or_none(score, 1),
        "healthDate": fmt_time(row.get("snapshot_date")),
        "worstEquipment": {
            "code": nn(row.get("equipment_id")) or "",
            "score": round_or_none(score, 1),
            "metric": nn(row.get("degrade_metric")) or "",
            "current": as_float(row.get("current_value")),
            "threshold": as_float(row.get("threshold_value")),
            "cause": nn(row.get("root_cause_cat")) or "",
            "confidence": as_float(row.get("confidence")),
            "date": fmt_time(row.get("snapshot_date")),
        },
    }


def _daily_trend(start: str | None, end: str | None) -> list[dict[str, Any]]:
    """按自然日的涂装参数记录量与不合格数，**升序**返回，只保留有数据的日子。"""
    where, params = _where("ts", start, end)
    rows = jac_db.query(
        "SELECT DATE(ts) AS d, COUNT(*) AS total, SUM(status_code = 'NOK') AS nok "
        f"FROM mes_paint_param_result{where} GROUP BY d ORDER BY d",
        params,
        limit=400,
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        day = fmt_time(row.get("d")) or ""
        if not day:
            continue
        out.append(
            {
                "date": day[:10],
                "total": int(row.get("total") or 0),
                "nok": int(row.get("nok") or 0),
            }
        )
    out.sort(key=lambda x: x["date"])
    return out


@ttl_cache(300, name="services.overview.lines")
def lines() -> list[dict[str, Any]]:
    """各工段的时序数据接入量 ``[{name, value}]``（TDengine ``GROUP BY area_name``）。

    ``mes_paint_param_result`` 表**没有工段列**（230,048 条覆盖 9 大工序），
    所以"区域维度"从时序库取 —— TDengine ``paint_ts.st_equip_metric``
    的 ``area_name`` 标签覆盖 17 个涂装区域，正好是首页那张卡片要的东西。

    这也解释了为什么首页这张图和上面几个 KPI 的量级差一个数量级：
    一个是涂装参数条数（23 万），一个是采集行数（14.4 万行 / 53.7 万测点读数），
    不是同一把尺子。

    Note:
        TDengine 不可达时返回 ``[]``（首页允许这张卡片空着），不抛 500 ——
        其它 11 个 KPI 全在 MySQL，不能因为时序库挂了就整页白屏。
    """
    try:
        rows = jac_ts.td_query(
            f"SELECT area_name, COUNT(*) AS n FROM {jac_ts.td_table('equip')} "
            f"GROUP BY area_name ORDER BY n DESC"
        )
    except Exception as exc:  # noqa: BLE001 —— 时序库挂了不影响其它 KPI
        log.warning("services.overview.lines: TDengine 聚合失败 —— %s", exc)
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        name = nn(row.get("area_name")) or ""
        if not name:
            continue
        out.append({"name": name.strip(), "value": int(row.get("n") or 0)})
    out.sort(key=lambda x: -x["value"])
    return out


def kpi(
    *,
    days: int = 0,
    start: str | None = None,
    end: str | None = None,
    line: str | None = None,
    process: str | None = None,
) -> dict[str, Any]:
    """首页 KPI 全量数据。

    Args:
        days: ``0`` = 用各块的默认窗口（累计全量 / 趋势 21 天 / Cpk 14 天）；
            ``>0`` = 所有块统一用最近 N 个自然日。
        start / end: 显式时间窗，优先级高于 ``days``。
        line / process: 产线 / 工序过滤。**只影响提示信息**：MES 的
            ``mes_paint_param_result`` 没有 line 列，工序维度已经在
            ``/spc`` 与 ``/trace`` 页面按参数点拆开，首页不做二次切分。

    Returns:
        含 ``vehicles / paintRecords / okRate / nokCount / defectCount /
        spc / rwClosed / rwOpen / minHealth / cpkAvg / cpkLow /
        dailyTrend / lines`` 的字典，另附 ``*Window`` 元信息与 ``linesUnit``。
    """
    d = clamp_int(days, 0, lo=0, hi=365)
    ds_start, ds_end = _dataset_bounds(d, start, end)
    if ds_start or ds_end:
        tr_start, tr_end = ds_start, ds_end
    else:
        tr_start, tr_end = _recent_bounds(DAYS_TREND)

    counts = _counts(ds_start, ds_end)
    defects = _defects(ds_start, ds_end)
    spc = _spc_levels(ds_start, ds_end)
    rectify = _rectify()
    health = _health()
    trend = _daily_trend(tr_start, tr_end)
    cap = quality.summary(start=start, end=end, days=0 if (start or end) else d)

    window_in = {"start": fmt_time(ds_start), "stop": fmt_time(ds_end), "days": d}

    return {
        # —— 累计口径 ——
        "vehicles": counts["vehicles"],
        "paintRecords": counts["paintRecords"],
        "okCount": counts["okCount"],
        "nokCount": counts["nokCount"],
        "okRate": counts["okRate"],
        "defectCount": defects["defectCount"],
        "defectTop": defects["defectTop"],
        "spc": spc,
        "rwClosed": rectify["rwClosed"],
        "rwOpen": rectify["rwOpen"],
        "minHealth": health["minHealth"],
        "worstEquipment": health["worstEquipment"],
        "healthDate": health["healthDate"],
        # —— 能力口径 ——
        "cpkAvg": cap["cpkAvg"],
        "cpkLow": cap["cpkLow"],
        "cpkLowCount": cap["cpkLowCount"],
        "cpkGrade": cap["cpkGrade"],
        "worstCpk": cap["worst"],
        "cpkWindow": cap["window"],
        # —— 趋势 ——
        "dailyTrend": trend,
        "trendWindow": {"start": fmt_time(tr_start), "stop": fmt_time(tr_end)},
        # —— 产线接入量 ——
        "lines": lines(),
        "linesUnit": "采集点数",
        # —— 元信息 ——
        "window": window_in,
        "filters": {"line": nn(line), "process": nn(process)},
        "generatedAt": fmt_time(now()),
    }
