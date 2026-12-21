# -*- coding: utf-8 -*-
"""services.ts_live —— 时序异常「实时扫描」编排层。

定位：把周期巡检的 ``ts_anomaly.scan_window`` 包装成前端 2s 轮询可用的
轻量快照（全厂 ~602 条序列、60 分钟窗，实测 0.68s），并补上：

* 展平 finding（``occurredMs`` 等），生成按等级/规则/测点/设备的聚合；
* 2s 结果缓存（cursor 按 30s 取整）与单飞锁，避免轮询把 TDengine 打满；
* 最近一次成功结果兜底（``stale=true`` / ``available=false``）；
* 回放时钟语义：``cursor`` 缺省 = 数据末端；``anchor=now`` 用于生产真时钟。

只读：不写 TDengine / MySQL，也不写告警池（写库仍由 ``services.inspect`` 负责）。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Any

from core.api_errors import bad_param
from routes.api_v1.envelope import TZ, fmt_time, now, parse_time
from services import ts_anomaly as ts_anomaly_service

__all__ = ["scan_fleet", "reset_cache"]

#: 同一 cursor 桶内的结果缓存时长（秒）。前端轮询间隔 2s。
CACHE_TTL = 2.0
#: cursor 取整粒度（毫秒）：30s。轮询抖动不应造成缓存穿透。
CURSOR_BUCKET_MS = 30_000
#: 缓存条目上限；超过后淘汰最旧写入。
CACHE_MAX = 64
#: 单飞锁等待上限：并发请求不排队打 TDengine，直接返回 last_good / 忙提示。
LOCK_TIMEOUT = 2.5

_LEVELS = ("预警", "判异", "红灯")
_LEVEL_RANK = {"预警": 1, "判异": 2, "红灯": 3}
_METHODS = {"limit", "jitter", "ajit", "outlier", "drift", "stuck", "missing"}
_DEFAULT_METHODS = ["limit", "outlier", "jitter", "ajit", "stuck"]

_CACHE: dict[tuple, dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()
_SCAN_LOCK = threading.Lock()
_LAST_GOOD: dict[str, Any] | None = None


# ============================================================
# 基础解析
# ============================================================
def _clamp_int(value: Any, low: int, high: int, field: str) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise bad_param(f"{field} 必须是 {low}..{high} 的整数") from None
    return max(low, min(high, n))


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = str(value).replace(";", ",").split(",")
    return [str(x).strip() for x in raw if str(x).strip()]


def _metric_codes() -> set[str]:
    """从规则字典推导当前可用测点码（TMP/CUR/SPD/VIB/UNB/BRG/BRG_INDEX）。"""
    codes: set[str] = set()
    try:
        catalog = ts_anomaly_service.rule_catalog()
    except Exception:  # noqa: BLE001 - 规则字典不可用时退回默认集合
        catalog = {}
    for rule in catalog.get("rules") or []:
        codes |= set((rule.get("metrics") or {}).keys())
    return codes or {"TMP", "CUR", "SPD", "VIB", "UNB", "BRG", "BRG_INDEX"}


def _ms_of(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        secs = float(value)
        return int(secs if secs > 1e11 else secs * 1000.0)
    try:
        dt = parse_time(value)
    except Exception:  # noqa: BLE001
        dt = None
    if dt is None:
        return None
    return int(dt.replace(tzinfo=TZ).timestamp() * 1000)


def _lag_minutes(data_end: str | None) -> int | None:
    dt = parse_time(data_end) if data_end else None
    if dt is None:
        return None
    return int(round((now() - dt).total_seconds() / 60.0))


# ============================================================
# 整形
# ============================================================
def _finding_out(finding: dict[str, Any]) -> dict[str, Any]:
    payload = finding.get("payload") or {}
    occurred = finding.get("occurred_at")
    subject = str(finding.get("subject") or "")
    return {
        "kind": finding.get("kind"),
        "level": finding.get("level") or "预警",
        "source": finding.get("source") or "设备时序",
        "ruleCode": finding.get("rule_code"),
        "ruleName": finding.get("rule_name"),
        "metric": finding.get("metric") or payload.get("metric"),
        "entity": payload.get("entity") or subject.split("|", 1)[0],
        "deviceCode": payload.get("deviceCode"),
        "deviceName": payload.get("deviceName"),
        "param": payload.get("param"),
        "unit": payload.get("unit"),
        "value": finding.get("value"),
        "threshold": finding.get("threshold"),
        "occurredAt": occurred,
        "occurredMs": _ms_of(occurred),
        "segment": payload.get("segment"),
        "point": payload.get("point"),
        "direction": payload.get("direction"),
        "outlierCount": payload.get("outlierCount"),
        "baseline": payload.get("baseline"),
        "counts": payload.get("counts"),
        "verdict": payload.get("verdict"),
        "insufficient": payload.get("insufficient"),
        "bucket": finding.get("bucket"),
        "title": finding.get("title"),
        "detail": finding.get("detail"),
    }


def _counts(findings: list[dict[str, Any]]) -> dict[str, Any]:
    by_level = {level: 0 for level in _LEVELS}
    by_rule: dict[str, int] = {}
    by_metric: dict[str, int] = {}
    for finding in findings:
        level = str(finding.get("level") or "预警")
        by_level[level] = by_level.get(level, 0) + 1
        rule = str(finding.get("ruleCode") or "UNKNOWN")
        by_rule[rule] = by_rule.get(rule, 0) + 1
        metric = str(finding.get("metric") or "UNKNOWN")
        by_metric[metric] = by_metric.get(metric, 0) + 1
    return {"total": len(findings), "byLevel": by_level, "byRule": by_rule, "byMetric": by_metric}


def _top_devices(findings: list[dict[str, Any]], limit: int = 6) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for finding in findings:
        key = str(finding.get("deviceCode") or finding.get("entity") or "-")
        group = groups.setdefault(
            key,
            {
                "deviceCode": finding.get("deviceCode") or key,
                "deviceName": finding.get("deviceName") or key,
                "entity": finding.get("entity"),
                "count": 0,
                "worst": "预警",
                "lastSeen": None,
            },
        )
        group["count"] += 1
        level = str(finding.get("level") or "预警")
        if _LEVEL_RANK.get(level, 0) > _LEVEL_RANK.get(group["worst"], 0):
            group["worst"] = level
        occurred = finding.get("occurredAt")
        if occurred and (group["lastSeen"] is None or occurred > group["lastSeen"]):
            group["lastSeen"] = occurred
    rows = sorted(
        groups.values(),
        key=lambda g: (-_LEVEL_RANK.get(g["worst"], 0), -g["count"], str(g["deviceCode"])),
    )
    return rows[:limit]


def _shape(
    raw: dict[str, Any],
    *,
    anchor: str,
    cursor: str | None,
    compute_ms: int,
    window_minutes: int,
    baseline_hours: int,
) -> dict[str, Any]:
    findings = [_finding_out(f) for f in (raw.get("findings") or [])]
    watermark = raw.get("watermark")
    data_end = fmt_time(watermark) if watermark else None
    scanned = int(raw.get("scanned") or 0)
    window = raw.get("window") or {}

    available = scanned > 0 and data_end is not None
    reason = None
    if data_end is None:
        available = False
        reason = raw.get("note") or "TDengine 无数据"
    elif scanned <= 0:
        # 回放时窗口落在数据空档是正常现象；生产真时钟无数据才是不可用。
        available = anchor != "now"
        reason = raw.get("note") or ("当前时间窗内无数据" if anchor == "now" else "回放窗口内无数据")

    return {
        "available": available,
        "cached": False,
        "stale": False,
        "reason": reason,
        "anchor": anchor,
        "cursor": cursor or data_end,
        "windowMinutes": int(window.get("minutes") or window_minutes),
        "baselineHours": int(window.get("baselineHours") or baseline_hours),
        "dataEnd": data_end,
        "lagMinutes": _lag_minutes(data_end),
        "generatedAt": fmt_time(now()),
        "computeMs": int(compute_ms),
        "scanned": scanned,
        "window": window or None,
        "findings": findings,
        "counts": _counts(findings),
        "topDevices": _top_devices(findings),
        "series": list(raw.get("series") or []),
        "note": raw.get("note"),
    }


def _empty_result(reason: str, *, anchor: str = "data_end", window_minutes: int = 60,
                  baseline_hours: int = 2) -> dict[str, Any]:
    return {
        "available": False,
        "cached": False,
        "stale": False,
        "reason": reason,
        "anchor": anchor,
        "cursor": None,
        "windowMinutes": window_minutes,
        "baselineHours": baseline_hours,
        "dataEnd": None,
        "lagMinutes": None,
        "generatedAt": fmt_time(now()),
        "computeMs": 0,
        "scanned": 0,
        "window": None,
        "findings": [],
        "counts": _counts([]),
        "topDevices": [],
        "series": [],
        "note": reason,
    }


def _degraded(reason: str, *, anchor: str = "data_end", window_minutes: int = 60,
              baseline_hours: int = 2) -> dict[str, Any]:
    """返回最近一次成功结果；没有则返回不可用空结果。"""
    global _LAST_GOOD
    with _CACHE_LOCK:
        last = dict(_LAST_GOOD) if _LAST_GOOD else None
    if last:
        last["cached"] = True
        last["stale"] = True
        last["available"] = False
        last["reason"] = reason
        last["generatedAt"] = fmt_time(now())
        return last
    return _empty_result(reason, anchor=anchor, window_minutes=window_minutes,
                         baseline_hours=baseline_hours)


# ============================================================
# 缓存
# ============================================================
def _cache_get(key: tuple) -> dict[str, Any] | None:
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if not entry:
            return None
        if time.monotonic() - entry["at"] > CACHE_TTL:
            _CACHE.pop(key, None)
            return None
        return dict(entry["value"])


def _cache_put(key: tuple, value: dict[str, Any]) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = {"at": time.monotonic(), "value": value}
        while len(_CACHE) > CACHE_MAX:
            oldest = min(_CACHE, key=lambda k: _CACHE[k]["at"])
            _CACHE.pop(oldest, None)


def reset_cache() -> None:
    """清空缓存（测试 / 运维重置用）。"""
    global _LAST_GOOD
    with _CACHE_LOCK:
        _CACHE.clear()
        _LAST_GOOD = None


# ============================================================
# 对外入口
# ============================================================
def scan_fleet(
    *,
    cursor: str | None = None,
    window_minutes: int = 60,
    baseline_hours: int = 2,
    metrics: Any = None,
    entities: Any = None,
    methods: Any = None,
    max_series: int = 800,
    max_findings: int = 200,
    anchor: str = "data_end",
    include_series: bool = False,
    refresh: bool = False,
) -> dict[str, Any]:
    """全厂 / 指定设备的 60 分钟窗口扫描，返回前端可消费的快照。

    ``cursor`` 是回放时钟的右端点；缺省取数据末端。``anchor="now"`` 时
    忽略 cursor，用真实/演示时钟（``JAC_NOW``）作为窗口右端点。
    """
    anchor = (anchor or "data_end").strip()
    if anchor not in ("data_end", "now"):
        raise bad_param("anchor 仅支持 data_end / now")

    window_minutes = _clamp_int(window_minutes or 60, 1, 1440, "window_minutes")
    baseline_hours = _clamp_int(baseline_hours or 2, 1, 24, "baseline_hours")
    max_series = _clamp_int(max_series or 800, 1, 800, "max_series")
    max_findings = _clamp_int(max_findings or 200, 1, 500, "max_findings")

    requested_metrics = [m.upper() for m in _as_list(metrics)]
    if requested_metrics:
        allowed = _metric_codes()
        unknown = [m for m in requested_metrics if m not in allowed]
        if unknown:
            raise bad_param(
                f"未知测点 {','.join(unknown)}",
                hint=f"可选：{','.join(sorted(allowed))}",
            )

    requested_entities = _as_list(entities)
    for code in requested_entities:
        if not ts_anomaly_service.resolve_entities(code):
            raise bad_param(f"未找到设备 {code}", hint="可用设备码见 /api/v1/ts/points?live=0")

    requested_methods = [m.lower() for m in _as_list(methods)]
    if requested_methods:
        unknown = [m for m in requested_methods if m not in _METHODS]
        if unknown:
            raise bad_param(
                f"未知检测方法 {','.join(unknown)}",
                hint="可选：limit,jitter,ajit,outlier,drift,stuck,missing",
            )
    else:
        requested_methods = list(_DEFAULT_METHODS)

    cursor_dt: datetime | None = None
    if cursor:
        cursor_dt = parse_time(cursor)
        if cursor_dt is None:
            raise bad_param("cursor 时间无法解析", hint="格式：YYYY-MM-DD HH:mm:ss 或 epoch 毫秒")
    cursor_str = fmt_time(cursor_dt) if cursor_dt else None

    bucket = int(cursor_dt.replace(tzinfo=TZ).timestamp() * 1000) // CURSOR_BUCKET_MS if cursor_dt else None
    key = (
        anchor,
        bucket,
        window_minutes,
        baseline_hours,
        tuple(sorted(requested_metrics)),
        tuple(sorted(requested_entities)),
        tuple(sorted(requested_methods)),
        max_series,
        max_findings,
        bool(include_series),
    )

    if not refresh:
        hit = _cache_get(key)
        if hit is not None:
            hit["cached"] = True
            return hit

    if not _SCAN_LOCK.acquire(timeout=LOCK_TIMEOUT):
        return _degraded(
            "检测繁忙，已返回上一批结果",
            anchor=anchor,
            window_minutes=window_minutes,
            baseline_hours=baseline_hours,
        )

    try:
        if not refresh:
            hit = _cache_get(key)
            if hit is not None:
                hit["cached"] = True
                return hit

        params: dict[str, Any] = {
            "window_minutes": window_minutes,
            "baseline_hours": baseline_hours,
            "run_state": 1,
            "methods": requested_methods,
            "max_series": max_series,
            "max_findings": max_findings,
            "include_series": 1 if include_series else 0,
        }
        if cursor_str:
            # cursor 是回放时钟的右端点；scan_window 只认 start/end，
            # 因此显式给出 [cursor - window, cursor]，避免被 days 放大成 1 天。
            params["start"] = fmt_time(cursor_dt - timedelta(minutes=window_minutes))
            params["end"] = cursor_str
        if requested_metrics:
            params["metrics"] = requested_metrics
        if requested_entities:
            params["entities"] = requested_entities

        started = time.perf_counter()
        try:
            raw = ts_anomaly_service.scan_window(params, anchor=anchor)
        except Exception as exc:  # noqa: BLE001 - 巡检失败不拖垮页面
            return _degraded(
                f"检测失败：{str(exc)[:160]}",
                anchor=anchor,
                window_minutes=window_minutes,
                baseline_hours=baseline_hours,
            )
        compute_ms = int((time.perf_counter() - started) * 1000)

        result = _shape(
            raw,
            anchor=anchor,
            cursor=cursor_str,
            compute_ms=compute_ms,
            window_minutes=window_minutes,
            baseline_hours=baseline_hours,
        )
        if result.get("available"):
            _cache_put(key, result)
            global _LAST_GOOD
            with _CACHE_LOCK:
                _LAST_GOOD = result
        return result
    finally:
        _SCAN_LOCK.release()
