# -*- coding: utf-8 -*-
"""services.health_daily_etl —— 设备健康日快照计算与 MES 回写。

## 它解决什么

``mes_equipment_health`` 原本是 MES 侧每日生成的源表；本项目只读。POC 数据
由 ``poc_demo_data/generate_data.py`` 预生成，所以过了数据截止日以后，页面
永远不会出现新日期。本模块把“TDengine 日聚合 + 规则阈值 + health-v1 评分”
算成一行日快照，并通过**独立 ETL 写账号**按日幂等回写：

    DELETE FROM mes_equipment_health WHERE snapshot_date = 目标日
    INSERT ...（同一事务）

## 边界

* 扫描/计算阶段只读 TDengine 与 ``conf/ts_anomaly_rules.json``，不写任何库；
* 只有 :func:`persist` 会写 MES，且连接来自 :mod:`core.etl_config` 的
  ``JAC_ETL_DB_*``，不复用应用只读通道；
* 缺失设备/无阈值设备跳过，不写 unknown 占位行；
* 不新增 MES 唯一键：目标日视为本 ETL 独占，整日 DELETE 后批量 INSERT；
* **每轮例行重算并覆盖**：不再判断“今天是否已经算过”，每次调度都重新计算、
  整日覆盖；唯一的保护是 :func:`persist` 的 ``preserve_ratio``——
  本轮可写行数显著少于库中已有行数时**不删不写**（只向上覆盖，不向下覆盖）；
* 故障窗口只按“当前是否越限”写 active（``目标日 ~ 目标日``），不生成预测窗口。
* ``run_state=1`` 无样本的设备，用 ``idle_metrics``（默认 ``TMP``/``BRG``）回退取
  停机样本，``confidence`` 压到 ``idle_confidence_max``；振动/电流停机值是常量，
  不进回退白名单，避免把停机设备刷成满分。

## 任务接入

``services.inspect_scanners.scan_health_daily_etl`` 调用 :func:`plan`（只读），
``services.inspect.run_task`` 在扫描成功后调用 :func:`persist`，再调用
:func:`archive` 把 MES 新日期归档到 ``jac_health_score_snapshot``。
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, time, timedelta
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

from core import etl_config
from routes.api_v1.envelope import fmt_time, now
from skills._shared import jac_health_score as health_model
from skills._shared import jac_ts, jac_ts_anomaly
from services import production_mask as pm

logger = logging.getLogger("jac_s800.health_daily_etl")

__all__ = [
    "TABLE",
    "TARGET_TZ",
    "target_date",
    "precheck",
    "plan",
    "persist",
    "archive",
]

TABLE = "mes_equipment_health"
TARGET_TZ = ZoneInfo("Asia/Shanghai")
MODEL_VERSION = health_model.MODEL_VERSION

#: ETL 支持的退化指标（按优先级回退；只保留有绝对上限的规则）
METRIC_COLUMNS: dict[str, str] = {
    "VIB": "vib_mm_s",
    "BRG": "bearing_temp_c",
    "TMP": "temp_c",
}
METRIC_LABELS: dict[str, str] = {
    "VIB": "振动 mm/s",
    "BRG": "轴承温度 ℃",
    "TMP": "温度 ℃",
}
ROOT_CAUSE: dict[str, str] = {
    "VIB": "设备磨损",
    "BRG": "设备磨损",
    "TMP": "计划保养",
}
#: 停机（``run_state != 1``）样本可回退的指标；振动/电流停机值是常量，不参与评分
IDLE_METRICS: tuple[str, ...] = ("TMP", "BRG")
#: 停机样本的置信度上限（样本再全也不当作满置信）
IDLE_CONFIDENCE_MAX = 0.6
#: 本轮行数低于库中已有行数的该比例时，视为降级，不覆盖
PRESERVE_RATIO = 0.8
#: 已废弃的任务参数（旧 DB 里可能仍在），忽略并各告警一次
_LEGACY_PARAMS = ("min_rows", "force", "require_ready")
_legacy_param_warned: set[str] = set()
DEFAULT_FALLBACKS: tuple[str, ...] = ("VIB", "BRG", "TMP")

_INSERT_COLS = (
    "equipment_id", "health_score", "score_margin", "score_trend", "score_window",
    "score_legacy", "score_version", "degrade_metric", "current_value",
    "threshold_value", "failure_window", "maintain_window", "root_cause_cat",
    "confidence", "snapshot_date",
)
_INSERT_SQL = (
    "INSERT INTO mes_equipment_health (" + ", ".join(_INSERT_COLS) + ") VALUES ("
    + ", ".join(["%s"] * len(_INSERT_COLS)) + ")"
)


# ============================================================
# 小工具
# ============================================================
def _num(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)[:10]
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _day_bounds(day: date) -> tuple[int, int]:
    """本地自然日 ``[00:00:00, 23:59:59.999]`` 的毫秒端点。"""
    start = datetime.combine(day, time.min, tzinfo=TARGET_TZ)
    end = start + timedelta(days=1) - timedelta(milliseconds=1)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


def _local(ms: Any) -> datetime | None:
    parsed = jac_ts.td_parse_ts(ms)
    if parsed is None:
        return None
    return datetime.fromtimestamp(parsed / 1000, TARGET_TZ)


def target_date(params: Mapping[str, Any] | None = None, *, today: Any = None) -> date:
    """目标快照日：``params.target_date`` 优先，否则业务“今天”的前一天。"""
    raw = (params or {}).get("target_date")
    if raw not in (None, ""):
        parsed = _as_date(raw)
        if parsed is None:
            raise ValueError(f"target_date 非法：{raw!r}（应为 YYYY-MM-DD）")
        return parsed
    base = _as_date(today) or now().date()
    return base - timedelta(days=1)


def _trend_days(params: Mapping[str, Any] | None) -> int:
    try:
        value = int((params or {}).get("trend_days") or 7)
    except (TypeError, ValueError):
        value = 7
    return max(1, min(value, health_model.TREND_WINDOW))


def _agg(params: Mapping[str, Any] | None) -> tuple[str, str]:
    """返回 ``(SQL 聚合表达式模板, 口径说明)``。"""
    wanted = _text((params or {}).get("agg") or "max").lower()
    if wanted == "avg":
        return "AVG({col})", "avg"
    if wanted == "p95":
        # 超表上的 PERCENTILE 不被 TDengine 3.4 支持（只在单表查询可用），
        # 日任务不能为 100 台设备各发 7 条单表查询，因此退化为 MAX 并留痕。
        return "MAX({col})", "max（p95 在超表不可用，降级为 max）"
    return "MAX({col})", "max"


def _state_clause(params: Mapping[str, Any] | None) -> str:
    raw = (params or {}).get("run_state", 1)
    if raw in (None, "", "all"):
        return ""
    try:
        state = int(raw)
    except (TypeError, ValueError):
        state = 1
    return f" AND run_state = {state}"


def _confidence(samples: int) -> float:
    if samples >= 900:
        return 0.9
    if samples >= 600:
        return 0.8
    if samples >= 100:
        return 0.7
    return 0.6


def _idle_metrics(params: Mapping[str, Any] | None) -> tuple[str, ...]:
    """``params.idle_metrics`` → 可回退指标元组；``[]``/``null`` 表示不回退。"""
    raw = (params or {}).get("idle_metrics", None)
    if raw is None:
        return IDLE_METRICS
    if isinstance(raw, str):
        raw = [part for part in raw.replace("，", ",").split(",")]
    if not isinstance(raw, (list, tuple, set)):
        return IDLE_METRICS
    out: list[str] = []
    for item in raw:
        metric = _text(item).upper()
        if metric in METRIC_COLUMNS and metric not in out:
            out.append(metric)
    return tuple(out)


def _idle_confidence_max(params: Mapping[str, Any] | None) -> float:
    value = _num((params or {}).get("idle_confidence_max"))
    if value is None:
        return IDLE_CONFIDENCE_MAX
    return max(0.1, min(value, 1.0))


def _preserve_ratio(params: Mapping[str, Any] | None) -> float:
    value = _num((params or {}).get("preserve_ratio"))
    if value is None:
        return PRESERVE_RATIO
    return max(0.0, min(value, 1.0))


def _cell_state(cell: Mapping[str, Any]) -> int:
    """聚合 cell 的样本状态：``1`` = 运行样本，``0`` = 停机回退样本。"""
    raw = cell.get("state")
    if raw is None:
        return 1
    number = _num(raw)
    return 1 if number is None else int(number)


def _override_for(
    mapping: Mapping[str, Any] | None,
    uid: str,
    sub: str,
    metric: str | None = None,
) -> Any:
    """按 ``uid > 子表名 > *`` 查覆盖值；metric 给出时支持二级字典。"""
    if not isinstance(mapping, Mapping):
        return None
    entry = mapping.get(uid)
    if entry is None:
        entry = mapping.get(sub)
    if entry is None:
        entry = mapping.get("*")
    if metric and isinstance(entry, Mapping):
        return entry.get(metric)
    return entry


# ============================================================
# 设备与指标选择
# ============================================================
def _devices(devices: Sequence[Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
    if devices is not None:
        raw_items = list(devices)
    else:
        from services import ts_tdengine

        raw_items = list((ts_tdengine.registry().get("items") or {}).values())
    out: list[dict[str, Any]] = []
    for item in raw_items:
        uid = _text(item.get("physical_key")).replace("|", "/")
        sub = _text(item.get("subtable_name"))
        if not uid or not sub:
            continue
        columns = {str(c) for c in (item.get("columns") or [])}
        out.append({
            "uid": uid,
            "subtable": sub,
            "system_kind": _text(item.get("system_kind")),
            "columns": columns,
            "device_code": _text(item.get("device_code")),
            "device_name": _text(item.get("device_name")),
            "area_name": _text(item.get("area_name")),
        })
    return out


def _metric_candidates(
    item: Mapping[str, Any],
    params: Mapping[str, Any] | None,
    rules: Mapping[str, Any],
) -> list[tuple[str, str]]:
    """设备可用的 ``[(metric, column)]``，首项为配置/默认指标。"""
    uid, sub = item["uid"], item["subtable"]
    columns = item["columns"]
    configured = _override_for(
        (params or {}).get("device_metric_overrides"), uid, sub,
    )
    wanted = _text(configured).upper() or "VIB"
    order: list[str] = []
    if wanted in METRIC_COLUMNS:
        order.append(wanted)
    for metric in DEFAULT_FALLBACKS:
        if metric not in order:
            order.append(metric)

    metric_columns = dict(rules.get("metric_columns") or {})
    out: list[tuple[str, str]] = []
    for metric in order:
        col = METRIC_COLUMNS.get(metric) or metric_columns.get(metric)
        if not col:
            continue
        if columns and col not in columns:
            continue
        pair = (metric, col)
        if pair not in out:
            out.append(pair)
    return out


def _threshold(
    metric: str,
    item: Mapping[str, Any],
    params: Mapping[str, Any] | None,
    rules: Mapping[str, Any],
) -> tuple[float | None, dict[str, Any]]:
    resolved = jac_ts_anomaly.resolve_rules(
        metric,
        system_kind=item.get("system_kind"),
        device_uid=item.get("uid"),
        rules=rules,
    )
    limit = resolved.get("limit") or {}
    if limit.get("enabled") is False:
        return None, resolved
    override = _override_for(
        (params or {}).get("threshold_overrides"),
        item["uid"], item["subtable"], metric,
    )
    high = _num(override)
    if high is None:
        high = _num(limit.get("high"))
    if high is None or high <= 0:
        return None, resolved
    return high, resolved


# ============================================================
# TDengine 日聚合
# ============================================================
def _td_query(sql: str) -> list[dict[str, Any]]:
    return jac_ts.td_query(sql)


def _subtable_list(values: Sequence[Any]) -> list[str]:
    """子表名白名单过滤（拼进 ``tbname IN (...)`` 前必过）。"""
    out: list[str] = []
    for value in values:
        try:
            name = jac_ts.td_subtable(value)
        except Exception:  # noqa: BLE001 - 非法子表名直接丢掉，不阻断整轮
            continue
        if name not in out:
            out.append(name)
    return out


def _load_aggregates(
    metrics: Sequence[str],
    dates: Sequence[date],
    params: Mapping[str, Any] | None,
    *,
    td_query: Any = None,
    subtables: Sequence[Any] | None = None,
    nonprod_enabled: bool = False,
) -> tuple[dict[str, dict[str, dict[str, dict[str, Any]]]], list[str]]:
    """``{metric: {day: {subtable: {value, n, state}}}}``。

    第一趟按 ``run_state`` 过滤；若给了 ``subtables`` 且 ``idle_metrics`` 非空，
    第二趟只对**第一趟没取到**的子表再查一次不带 state 的聚合，标记
    ``state=0``。``nonprod_enabled=True``（PF-01 生产掩码开启）时不再做停机样本
    回退：停机/非生产时段样本不得进入健康度评分。
    """
    query = td_query or _td_query
    table = jac_ts.td_table("equip")
    agg_expr, agg_note = _agg(params)
    state = _state_clause(params)
    raw_min = _num((params or {}).get("min_samples"))
    min_samples = max(1, int(raw_min)) if raw_min is not None else 1
    out: dict[str, dict[str, dict[str, dict[str, Any]]]] = {
        metric: {} for metric in metrics
    }
    idle = set(_idle_metrics(params)) if state and not nonprod_enabled else set()
    allowed = _subtable_list(subtables or [])
    idle_queries = 0
    for metric in metrics:
        col = METRIC_COLUMNS.get(metric) or jac_ts.metric_column(metric)
        if not col:
            continue
        expr = agg_expr.format(col=col)
        can_fallback = bool(idle) and metric in idle and state
        for day in dates:
            start, end = _day_bounds(day)
            sql = (
                f"SELECT tbname, {expr} AS v, COUNT({col}) AS n "
                f"FROM {table} WHERE {col} IS NOT NULL AND ts >= {start} AND ts <= {end}"
                f"{state} PARTITION BY tbname"
            )
            rows = query(sql) or []
            bucket: dict[str, dict[str, Any]] = {}
            for row in rows:
                sub = _text(row.get("tbname"))
                value = _num(row.get("v"))
                samples = int(_num(row.get("n")) or 0)
                if sub and value is not None and samples >= min_samples:
                    bucket[sub] = {"value": value, "n": samples, "state": 1}
            if can_fallback:
                missing = [sub for sub in allowed if sub not in bucket]
                if missing:
                    in_clause = ", ".join("'%s'" % sub for sub in missing)
                    idle_sql = (
                        f"SELECT tbname, {expr} AS v, COUNT({col}) AS n "
                        f"FROM {table} WHERE {col} IS NOT NULL AND ts >= {start} "
                        f"AND ts <= {end} AND tbname IN ({in_clause}) PARTITION BY tbname"
                    )
                    idle_queries += 1
                    for row in query(idle_sql) or []:
                        sub = _text(row.get("tbname"))
                        value = _num(row.get("v"))
                        samples = int(_num(row.get("n")) or 0)
                        if sub and value is not None and samples >= min_samples:
                            bucket[sub] = {"value": value, "n": samples, "state": 0}
            out.setdefault(metric, {})[day.isoformat()] = bucket
    notes = [f"日聚合口径={agg_note}"]
    if agg_note != "max":
        notes.append("agg 可配置为 max/avg；p95 因超表限制降级为 max。")
    if nonprod_enabled:
        notes.append("非生产掩码启用：跳过停机样本回退")
    elif idle_queries:
        notes.append(f"停机样本回退 {idle_queries} 条查询（指标 {'/'.join(sorted(idle))}）")
    return out, notes


# ============================================================
# PF-01 非生产掩码辅助
# ============================================================
def _mask_enabled(params: Mapping[str, Any], *, injected: bool = False) -> bool:
    """是否启用生产掩码。

    - 显式 ``nonprod_mask`` 参数优先（便于灰度/回滚/单测）；
    - 未显式指定时：注入设备/聚合的离线调用保持向后兼容（默认关闭），
      真正走 TDengine 的 ETL 路径按 ``conf/nonprod_mask_rules.json`` 启用。
    """
    if "nonprod_mask" in params and params.get("nonprod_mask") is not None:
        return bool(params.get("nonprod_mask"))
    if injected:
        return False
    cfg = pm.load_rules()
    return bool(cfg.get("enabled", True)) and str(cfg.get("mode") or "enforce").lower() != "off"


def _probe_exceedance(
    target: date,
    sub: str,
    col: str,
    threshold: float,
    params: Mapping[str, Any],
    *,
    td_query: Any = None,
) -> dict[str, Any] | None:
    """查询目标日运行样本，按时间跨度判断是否持续超阈值（只对超限设备调用）。"""
    safe = _subtable_list([sub])
    if not safe:
        return None
    query = td_query or _td_query
    table = jac_ts.td_table("equip")
    start, end = _day_bounds(target)
    state = _state_clause(params)
    limit = 5000
    sql = (
        f"SELECT ts, {col} AS v FROM {table} "
        f"WHERE tbname = '{safe[0]}' AND {col} IS NOT NULL "
        f"AND ts >= {start} AND ts <= {end}{state} ORDER BY ts ASC LIMIT {limit}"
    )
    try:
        rows = query(sql) or []
    except Exception as exc:  # noqa: BLE001 - 查询失败回退旧口径，避免漏报
        logger.debug("持续超阈值探测失败，回退 max>threshold | device=%s metric=%s err=%s",
                     sub, col, exc)
        return None
    if not rows:
        return None
    points: list[dict[str, Any]] = []
    for row in rows:
        ms = jac_ts.td_parse_ts(row.get("ts") if isinstance(row, dict) else None)
        val = _num(row.get("v") if isinstance(row, dict) else None)
        if ms is not None and val is not None:
            points.append({"tsMs": ms, "value": val})
    if not points:
        return None
    rules = pm.load_rules()
    dwell = _num((params or {}).get("exceeded_dwell_minutes"))
    if dwell is None:
        dwell = _num(rules.get("exceeded_dwell_minutes")) or 10.0
    gap = _num((params or {}).get("exceedance_gap_minutes"))
    if gap is None:
        gap = _num(rules.get("exceedance_gap_minutes")) or 3.0
    return pm.sustained_exceedance(points, threshold, dwell_minutes=dwell, gap_minutes=gap)


# ============================================================
# 计算计划（只读）
# ============================================================
def plan(
    params: Mapping[str, Any] | None = None,
    *,
    today: Any = None,
    devices: Sequence[Mapping[str, Any]] | None = None,
    rules: Mapping[str, Any] | None = None,
    aggregates: Mapping[str, Mapping[str, Mapping[str, Mapping[str, Any]]]] | None = None,
    td_query: Any = None,
    exceedance_probe: Any = None,
) -> dict[str, Any]:
    """计算目标日全部设备行；不写库。"""
    p = dict(params or {})
    target = target_date(p, today=today)
    dates = [target - timedelta(days=i) for i in range(_trend_days(p) - 1, -1, -1)]
    items = _devices(devices)
    rule_cfg = dict(rules or jac_ts_anomaly.load_rules())
    candidates = {item["uid"]: _metric_candidates(item, p, rule_cfg) for item in items}
    wanted_metrics = sorted({
        metric for pairs in candidates.values() for metric, _col in pairs
    })
    injected = aggregates is not None or devices is not None
    mask_enabled = _mask_enabled(p, injected=injected)
    mask_rules = pm.load_rules()
    mask_override = p.get("nonprod_mode")
    agg_notes: list[str] = []
    if aggregates is None:
        aggregates, agg_notes = _load_aggregates(
            wanted_metrics, dates, p, td_query=td_query,
            subtables=[item["subtable"] for item in items],
            nonprod_enabled=mask_enabled,
        )
    else:
        aggregates = {
            metric: {
                str(day): dict(rows or {})
                for day, rows in (by_day or {}).items()
            }
            for metric, by_day in aggregates.items()
        }
        agg_notes = ["使用注入的日聚合数据"]

    mask_windows: list[dict[str, Any]] = []
    day_start_ms, day_end_ms = pm._day_bounds_ms(target)
    if mask_enabled:
        try:
            mask_windows = pm.load_windows_in_range(day_start_ms, day_end_ms)
        except Exception:  # noqa: BLE001 - 窗口不可用 fail-open
            mask_windows = []

    idle_metrics = set(_idle_metrics(p))
    idle_conf_max = _idle_confidence_max(p)
    rows: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    idle_devices: list[str] = []
    nonprod_devices: list[str] = []
    would_exclude_devices: list[str] = []
    skip_reason_counts: dict[str, int] = {}
    metric_counts: dict[str, int] = {}
    for item in items:
        uid, sub = item["uid"], item["subtable"]
        day_mask: dict[str, Any] = {}
        if mask_enabled:
            day_mask = pm.day_decision(
                item, target, rules=mask_rules, windows=mask_windows,
                mode_override=mask_override,
            )
            if day_mask.get("would_exclude"):
                would_exclude_devices.append(uid)
            if not day_mask.get("is_production"):
                reason = "非生产时段已排除"
                nonprod_devices.append(uid)
                skip_reason_counts[reason] = skip_reason_counts.get(reason, 0) + 1
                skipped.append({
                    "equipment": uid,
                    "metric": ((candidates.get(uid) or [("VIB", "")])[0])[0],
                    "reason": reason,
                    "mask_reason": day_mask.get("mask_reason"),
                    "mask_source": day_mask.get("mask_source"),
                    "calendar_source": day_mask.get("calendar_source"),
                    "manual_override": (
                        dict(day_mask.get("override"))
                        if isinstance(day_mask.get("override"), Mapping) else None
                    ),
                    "device_code": item.get("device_code") or "",
                    "device_name": item.get("device_name") or "",
                    "area_name": item.get("area_name") or "",
                })
                logger.info(
                    "健康日快照设备跳过 | target=%s device=%s reason=%s mask=%s",
                    target, uid, reason, day_mask.get("mask_reason") or "-",
                )
                continue
        chosen: tuple[str, str, dict[str, Any], float] | None = None
        idle_choice: tuple[str, str, dict[str, Any], float] | None = None
        has_data = False
        has_threshold = False
        for metric, col in candidates.get(uid) or []:
            cell = (aggregates.get(metric) or {}).get(target.isoformat(), {}).get(sub)
            if not cell:
                continue
            has_data = True
            threshold, _resolved = _threshold(metric, item, p, rule_cfg)
            if threshold is None:
                continue
            has_threshold = True
            if _cell_state(cell) == 1:
                chosen = (metric, col, cell, threshold)
                break
            # 只有停机样本：先记着，若整台设备都没有运行样本再回退（老口径；
            # 掩码开启时禁止用停机样本回退）
            if idle_choice is None and metric in idle_metrics:
                idle_choice = (metric, col, cell, threshold)
        if chosen is None and not mask_enabled:
            chosen = idle_choice
        if chosen is None:
            metric_name = ((candidates.get(uid) or [("VIB", "")])[0])[0]
            if not has_data:
                reason = "目标日无运行数据"
            elif not has_threshold:
                reason = "无可用阈值"
            else:
                reason = "仅有停机数据（指标不在回退白名单）"
            skip_reason_counts[reason] = skip_reason_counts.get(reason, 0) + 1
            skipped.append({
                "equipment": uid,
                "metric": metric_name,
                "reason": reason,
                # 设备号/设备名/工位一并带出，巡检日志里才能直接定位到现场
                "device_code": item.get("device_code") or "",
                "device_name": item.get("device_name") or "",
                "area_name": item.get("area_name") or "",
            })
            logger.info(
                "健康日快照设备跳过 | target=%s device=%s code=%s name=%s area=%s "
                "metric=%s reason=%s has_data=%s has_threshold=%s",
                target, uid, item.get("device_code") or "-",
                item.get("device_name") or "-", item.get("area_name") or "-",
                metric_name, reason, has_data, has_threshold,
            )
            continue

        metric, _col, cell, threshold = chosen
        is_idle = _cell_state(cell) != 1
        if is_idle:
            idle_devices.append(uid)
        current = round(float(cell["value"]), 4)
        ratio_history: list[float] = []
        for day in dates:
            hist = (aggregates.get(metric) or {}).get(day.isoformat(), {}).get(sub)
            if hist:
                ratio = health_model.threshold_ratio(hist["value"], threshold)
                if ratio is not None:
                    ratio_history.append(ratio)
        exceeded = current > threshold
        exceed_meta: dict[str, Any] | None = None
        if mask_enabled and current > threshold:
            probe = exceedance_probe
            if probe is not None:
                try:
                    exceed_meta = probe(sub, metric, _col, target, threshold, p)
                except Exception:  # noqa: BLE001 - 探测失败回退旧口径
                    exceed_meta = None
            else:
                exceed_meta = _probe_exceedance(
                    target, sub, _col, threshold, p, td_query=td_query,
                )
            if isinstance(exceed_meta, dict):
                exceeded = bool(exceed_meta.get("exceeded"))
        failure_window = f"{target.isoformat()} ~ {target.isoformat()}" if exceeded else health_model.NO_ALERT
        score = health_model.score_snapshot(
            current=current,
            threshold=threshold,
            ratio_history=ratio_history,
            failure_window=failure_window,
            asof=target,
        )
        metric_counts[metric] = metric_counts.get(metric, 0) + 1
        logger.debug(
            "健康日快照设备明细 | target=%s device=%s code=%s name=%s area=%s metric=%s "
            "value=%s threshold=%s exceeded=%s score=%s idle=%s n=%s",
            target, uid, item.get("device_code") or "-",
            item.get("device_name") or "-", item.get("area_name") or "-",
            metric, current, round(float(threshold), 4), exceeded,
            score["total"], is_idle, cell.get("n"),
        )
        rows.append({
            "equipment_id": uid,
            "health_score": score["total"],
            "score_margin": score["margin"]["score"],
            "score_trend": score["trend"]["score"],
            "score_window": score["window"]["score"],
            "score_legacy": None,
            "score_version": MODEL_VERSION,
            "degrade_metric": METRIC_LABELS.get(metric, metric),
            "current_value": current,
            "threshold_value": round(float(threshold), 4),
            "failure_window": failure_window,
            "maintain_window": _text(p.get("maintain_window")) or "计划保养",
            "root_cause_cat": _text(
                _override_for(p.get("root_cause_overrides"), uid, sub, metric)
            ) or ROOT_CAUSE.get(metric, "计划保养"),
            "confidence": (
                min(_confidence(int(cell.get("n") or 0)), idle_conf_max)
                if is_idle else _confidence(int(cell.get("n") or 0))
            ),
            "snapshot_date": target,
            # 以下为内部/归档元数据：persist 不写 MES 表，由 archive 写入 breakdown JSON
            "mask_meta": {
                "maskVersion": pm.mask_version(mask_rules) if mask_enabled else None,
                "evaluationVersion": "health-v1-mask-v1" if mask_enabled else "health-v1",
                "productionStatus": day_mask.get("status") if mask_enabled else "production",
                "maskReason": day_mask.get("mask_reason"),
                "maskSource": day_mask.get("mask_source"),
                "maskConfidence": day_mask.get("mask_confidence"),
                "transitionBuffer": bool(day_mask.get("transition_buffer")),
                "calendarSource": day_mask.get("calendar_source"),
                "manualOverride": (
                    dict(day_mask.get("override"))
                    if isinstance(day_mask.get("override"), Mapping) else None
                ),
                "usedFallbackMetric": is_idle,
                "activeSamples": int(cell.get("n") or 0),
                "excludedSamples": 0,
                "maskEnabled": mask_enabled,
                "sustainedExceeded": exceeded,
                "exceededDurationMinutes": (
                    exceed_meta.get("duration_minutes") if isinstance(exceed_meta, dict) else None
                ),
                "exceededSamples": (
                    exceed_meta.get("exceeded_samples") if isinstance(exceed_meta, dict) else None
                ),
            },
        })

    coverage = {
        "scored": len(rows),
        "expected": len(items),
        "ratio": round(len(rows) / len(items), 4) if items else 0.0,
        "idle": len(idle_devices),
    }
    note = (
        f"目标日 {target.isoformat()}：候选设备 {len(items)} 台，可写 {len(rows)} 台"
        f"（覆盖率 {coverage['ratio']:.0%}，其中停机样本 {len(idle_devices)} 台），"
        f"跳过 {len(skipped)} 台 {skip_reason_counts or '{}'}；"
        f"指标分布 {metric_counts or '{}'}；" + "；".join(agg_notes)
    )
    if mask_enabled:
        note += (
            f"；非生产掩码 {pm.mask_version(mask_rules)}"
            f"：排除 {len(nonprod_devices)} 台"
            + (f"，影子模式本会排除 {len(would_exclude_devices)} 台" if mask_override == "shadow" else "")
        )
    logger.info(
        "健康日快照计算完成 | target=%s devices=%d rows=%d skipped=%d metrics=%s "
        "coverage=%s idle=%d nonprod=%d reasons=%s agg=%s",
        target, len(items), len(rows), len(skipped), metric_counts,
        coverage, len(idle_devices), len(nonprod_devices), skip_reason_counts, agg_notes,
    )
    return {
        "targetDate": target.isoformat(),
        "rows": rows,
        "skipped": skipped,
        "scanned": len(items),
        "metricCounts": metric_counts,
        "coverage": coverage,
        "idleDevices": idle_devices,
        "nonProductionDevices": nonprod_devices,
        "nonProductionCount": len(nonprod_devices),
        "wouldExcludeDevices": would_exclude_devices,
        "wouldExcludeCount": len(would_exclude_devices),
        "maskEnabled": mask_enabled,
        "maskVersion": pm.mask_version(mask_rules) if mask_enabled else None,
        "skipReasonCounts": skip_reason_counts,
        "notes": agg_notes,
        "note": note[:1000],
        "watermark": target.isoformat(),
    }


# ============================================================
# 预检（不落批次台账）
# ============================================================
def _open_conn(cfg: etl_config.EtlDbConfig):
    from core import db_driver

    return db_driver.connect(cfg.as_connect_dict(), autocommit=False)


def _count_rows(conn: Any, target: date) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM mes_equipment_health WHERE snapshot_date = %s",
            [target.isoformat()],
        )
        row = cur.fetchone()
    if isinstance(row, dict):
        return int(_num(row.get("n")) or 0)
    try:
        return int(_num(row[0]) or 0)
    except Exception:  # noqa: BLE001
        return 0


def _readiness(
    target: date,
    params: Mapping[str, Any] | None,
    *,
    td_query: Any = None,
) -> dict[str, Any]:
    query = td_query or _td_query
    table = jac_ts.td_table("equip")
    state = _state_clause(params)
    start, end = _day_bounds(target)
    rows = query(
        f"SELECT MAX(ts) AS last_ts FROM {table} "
        f"WHERE ts >= {start} AND ts <= {end}{state}"
    ) or []
    last_ms = jac_ts.td_parse_ts(rows[0].get("last_ts")) if rows else None
    last_local = _local(last_ms)

    next_start = end + 1
    next_end = next_start + 86400000 - 1
    next_rows = query(
        f"SELECT MAX(ts) AS last_ts FROM {table} "
        f"WHERE ts >= {next_start} AND ts <= {next_end}{state}"
    ) or []
    next_ms = jac_ts.td_parse_ts(next_rows[0].get("last_ts")) if next_rows else None

    lag = (params or {}).get("ready_lag_minutes", 10)
    try:
        lag = max(0, min(int(lag), 24 * 60))
    except (TypeError, ValueError):
        lag = 10
    cutoff = datetime.combine(target, time(23, 59, 59), tzinfo=TARGET_TZ) - timedelta(minutes=lag)
    complete_by_lag = last_local is not None and last_local >= cutoff
    # 次日已有运行样本 → 目标日已经被跨过，视为完整；这比“必须有 23:5x 数据”
    # 更适应夜班 22:30 收尾的现场，也避免 00:10 第一次触发时白等。
    next_has_data = next_ms is not None
    ready = bool(last_local is not None and (complete_by_lag or next_has_data))
    reason = "目标日数据已完整" if ready else (
        f"目标日数据未完整（最后样本 {fmt_time(last_local) if last_local else '无'}，"
        f"次日样本 {'有' if next_has_data else '无'}）"
    )
    return {
        "ready": ready,
        "reason": reason,
        "lastTs": fmt_time(last_local) if last_local else None,
        "nextDayHasData": next_has_data,
        "cutoff": fmt_time(cutoff),
    }


def precheck(
    params: Mapping[str, Any] | None = None,
    *,
    today: Any = None,
    conn: Any = None,
    cfg: etl_config.EtlDbConfig | None = None,
    td_query: Any = None,
    enabled_flag: bool | None = None,
) -> dict[str, Any]:
    """在打开 ``jac_inspect_run`` 之前做一次轻量前置检查。

    这里**不再拦截**“今天已经算过”（``already_done``）或“目标日数据未完整”
    （``not_ready``）：调度是例行重算并覆盖，每轮都真算、都重新 DELETE+INSERT。
    保留的只有真阻断项：ETL 未启用、配置缺失/不可达。

    ``dataInfo`` 仍会查一次目标日最后样本时间，仅用于诊断与日志（不决定写不写）。
    """
    p = dict(params or {})
    is_enabled = etl_config.enabled() if enabled_flag is None else bool(enabled_flag)
    if not is_enabled:
        return {"status": "disabled", "reason": "JAC_HEALTH_ETL_ENABLED=0", "targetDate": None}
    try:
        target = target_date(p, today=today)
    except ValueError as exc:
        return {"status": "error", "reason": str(exc), "targetDate": None}

    try:
        resolved_cfg = cfg or etl_config.load()
    except (etl_config.EtlConfigError, ValueError) as exc:
        logger.warning("健康日快照预检：ETL 配置不可用 | target=%s reason=%s", target, exc)
        return {"status": "config_missing", "reason": str(exc), "targetDate": target.isoformat()}

    own = conn is None
    existing = 0
    target_info: dict[str, Any] = {}
    try:
        db_conn = conn or _open_conn(resolved_cfg)
        target_info = etl_config.assert_target(db_conn, resolved_cfg)
        existing = _count_rows(db_conn, target)
    except Exception as exc:  # noqa: BLE001 - 连接/权限问题要留痕，不在这里抛给调度器
        logger.exception(
            "健康日快照预检：ETL 目标不可用 | target=%s", target,
        )
        return {
            "status": "error",
            "reason": f"ETL 写库不可用：{type(exc).__name__}: {exc}",
            "targetDate": target.isoformat(),
        }
    finally:
        if own and "db_conn" in locals():
            try:
                db_conn.close()
            except Exception:  # noqa: BLE001
                logger.warning("健康日快照预检：关闭 ETL 连接失败", exc_info=True)

    for name in _LEGACY_PARAMS:
        if name in p and name not in _legacy_param_warned:
            _legacy_param_warned.add(name)
            logger.warning(
                "健康日快照预检：参数 %s 已废弃（现为每轮例行重算并覆盖），已忽略",
                name,
            )

    # 数据就绪信息只作诊断，不再阻断写入：早于收班就跑的那几轮会写入较少行，
    # 后续轮次会覆盖成完整数据（preserve_ratio 保证不会被“少量行”反向覆盖）。
    try:
        data_info = _readiness(target, p, td_query=td_query)
    except Exception as exc:  # noqa: BLE001 - 诊断失败不影响本轮执行
        logger.warning(
            "健康日快照预检：TDengine 数据就绪检查失败（不阻断） | target=%s err=%s",
            target, exc,
        )
        data_info = {
            "ready": None,
            "reason": f"就绪检查失败：{type(exc).__name__}: {exc}",
            "lastTs": None,
            "nextDayHasData": None,
            "cutoff": None,
        }

    logger.info(
        "健康日快照预检：可以执行（例行覆盖） | target=%s existing=%d data_ready=%s "
        "last_ts=%s next_day=%s",
        target, existing, data_info.get("ready"),
        data_info.get("lastTs"), data_info.get("nextDayHasData"),
    )
    return {
        "status": "ready",
        "reason": "可以执行（每轮重算并覆盖）",
        "targetDate": target.isoformat(),
        "existing": existing,
        "target": target_info,
        "dataInfo": data_info,
    }


# ============================================================
# 持久化（唯一写 MES 的入口）
# ============================================================
def _previous_scores(conn: Any, target: date) -> dict[str, float]:
    previous = target - timedelta(days=1)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT equipment_id, health_score FROM mes_equipment_health "
            "WHERE snapshot_date = %s",
            [previous.isoformat()],
        )
        rows = cur.fetchall() or []
    out: dict[str, float] = {}
    for row in rows:
        if isinstance(row, dict):
            code = _text(row.get("equipment_id"))
            score = _num(row.get("health_score"))
        else:
            code = _text(row[0])
            score = _num(row[1])
        if code and score is not None:
            out[code] = score
    return out


def persist(
    rows: Sequence[Mapping[str, Any]],
    *,
    target_date: Any,
    run_id: str | None = None,
    params: Mapping[str, Any] | None = None,
    conn: Any = None,
    cfg: etl_config.EtlDbConfig | None = None,
    allow_empty_clear: bool = False,
    allow_shrink: bool = False,
) -> dict[str, Any]:
    """事务内 ``DELETE 目标日 + 批量 INSERT``；失败回滚，不留下半日数据。

    ``allow_empty_clear`` / ``allow_shrink`` 仅由显式“立即重算”调用传入：
    - 默认 ``rows=[]`` 直接跳过，避免定时 ETL 因上游短暂无数据清空已有快照；
    - 默认保持 ``preserve_ratio`` 只向上覆盖，避免数据不全时删掉更好的结果。
    """
    target = _as_date(target_date)
    if target is None:
        raise ValueError(f"target_date 非法：{target_date!r}")
    if not rows and not allow_empty_clear:
        logger.info("健康日快照写入跳过：没有可写设备 | target=%s", target)
        return {"written": 0, "deleted": 0, "targetDate": target.isoformat(),
                "runId": run_id, "skipped": True, "reason": "no_rows"}

    resolved_cfg = cfg or etl_config.load()
    own = conn is None
    db_conn = conn or _open_conn(resolved_cfg)
    p = dict(params or {})
    batch_size = max(1, min(int(_num(p.get("batch_size")) or 500), 5000))
    deleted = 0
    existing = 0
    try:
        target_info = etl_config.assert_target(db_conn, resolved_cfg)
        legacy = _previous_scores(db_conn, target)
        existing = _count_rows(db_conn, target)
        ratio = _preserve_ratio(p)
        min_rows = max(1, int(_num(p.get("min_rows")) or 1))
        if rows and not allow_shrink and existing >= min_rows and len(rows) < existing * ratio:
            # 只向上覆盖：本轮数据明显不全（TDengine 只回了一部分设备），
            # 不能把上一轮更好的结果删成更差的结果。
            logger.warning(
                "健康日快照写入跳过：本轮行数低于已有行数的 preserve_ratio，"
                "保留上一轮结果 | target=%s incoming=%d existing=%d ratio=%s run_id=%s",
                target, len(rows), existing, ratio, run_id or "-",
            )
            return {
                "written": 0,
                "deleted": 0,
                "existing": existing,
                "incoming": len(rows),
                "preserveRatio": ratio,
                "targetDate": target.isoformat(),
                "runId": run_id,
                "skipped": True,
                "reason": "coverage_regressed",
            }
        prepared: list[list[Any]] = []
        for row in rows:
            item = dict(row)
            if item.get("score_legacy") is None:
                item["score_legacy"] = legacy.get(item.get("equipment_id"))
            item["snapshot_date"] = target
            prepared.append([item.get(col) for col in _INSERT_COLS])

        with db_conn.cursor() as cur:
            cur.execute(
                "DELETE FROM mes_equipment_health WHERE snapshot_date = %s",
                [target.isoformat()],
            )
            deleted = int(getattr(cur, "rowcount", 0) or 0)
            for start in range(0, len(prepared), batch_size):
                cur.executemany(_INSERT_SQL, prepared[start:start + batch_size])
        db_conn.commit()
    except Exception:
        try:
            db_conn.rollback()
        except Exception:  # noqa: BLE001
            logger.warning("健康日快照回滚失败 | target=%s", target, exc_info=True)
        logger.exception(
            "健康日快照写入失败，已回滚 | target=%s rows=%d", target, len(rows),
        )
        raise
    finally:
        if own:
            try:
                db_conn.close()
            except Exception:  # noqa: BLE001
                logger.warning("健康日快照关闭 ETL 连接失败 | target=%s", target, exc_info=True)

    from core.cache import clear_prefix

    clear_prefix("services.equipment.rows")
    clear_prefix("services.pdm")
    logger.info(
        "健康日快照写入完成 | target=%s rows=%d existing=%d deleted=%d batch=%d",
        target, len(rows), existing, deleted, batch_size,
    )
    return {
        "written": len(rows),
        "deleted": deleted,
        "existing": existing,
        "targetDate": target.isoformat(),
        "runId": run_id,
        "skipped": False,
    }


def archive(
    target_date: Any,
    *,
    run_id: str | None = None,
    mask_rows: Sequence[Mapping[str, Any]] | None = None,
    replace: bool = False,
) -> dict[str, Any]:
    """把 MES 目标日归档到 ``jac_health_score_snapshot``（失败由调用方决定是否降级）。"""
    target = _as_date(target_date)
    if target is None:
        raise ValueError(f"target_date 非法：{target_date!r}")
    from core.cache import clear_prefix

    # health_snapshot.write_date() 会读 equipment.health()，先失效 MES 行缓存，
    # 否则刚写入的新日期会被 300s TTL 的旧结果挡住。
    clear_prefix("services.equipment.rows")
    from services import health_snapshot

    mask_meta: dict[str, dict[str, Any]] = {}
    for row in mask_rows or []:
        uid = _text(row.get("equipment_id"))
        meta = row.get("mask_meta")
        if uid and isinstance(meta, Mapping):
            mask_meta[uid] = dict(meta)
    out = health_snapshot.write_date(
        target.isoformat(), run_id=run_id, mask_meta=mask_meta or None,
        replace=replace,
    )
    logger.info(
        "健康日快照归档完成 | target=%s written=%s run_id=%s",
        target, out.get("written"), run_id or "-",
    )
    return out
