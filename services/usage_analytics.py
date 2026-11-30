# -*- coding: utf-8 -*-
"""用量统计查询层 —— ``/api/usage/*`` 的全部读逻辑（只读 ``usage_events``）。

## 分桶只用「日」一种 SQL

周/月不是再写一条 ``GROUP BY``，而是**先按日聚合，再在 Python 里重贴标签**：

* sqlite 没有 ``YEARWEEK()``，手写周编号必错跨年
* 一个窗口最多 1098 个日桶，重贴标签的代价可以忽略

## 费用怎么算

费用依赖模型单价，而不同模型的 ``usage_events`` 混在一张表里，
所以 SQL 先按 ``(日, 模型)`` 分组，Python 再逐组乘单价后累加 ——
既避免逐行计算，也不会像长城那样因为 BIGINT 逐事件取整而漂移。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from core import datewin, sqlite_store
from services import usage_pricing

__all__ = [
    "summary",
    "buckets",
    "requests",
    "entrypoints",
    "GRANULARITIES",
    "DEFAULT_DAYS",
]

#: 粒度白名单（``/custom`` 的 ``granularity`` 参数）。
GRANULARITIES: tuple[str, ...] = ("day", "week", "month")

#: 各入口的默认窗口天数（照长城：日 30 / 周 56 / 月 365）。
DEFAULT_DAYS: dict[str, int] = {"daily": 30, "weekly": 56, "monthly": 365, "custom": 30, "requests": 30}

_AGG = (
    "COUNT(*) AS requests,"
    " COALESCE(SUM(CASE WHEN ok = 1 THEN 1 ELSE 0 END), 0) AS ok_count,"
    " COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) AS failed_count,"
    " COALESCE(SUM(llm_calls), 0) AS llm_calls,"
    " COALESCE(SUM(tool_calls), 0) AS tool_calls,"
    " COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,"
    " COALESCE(SUM(completion_tokens), 0) AS completion_tokens,"
    " COALESCE(SUM(total_tokens), 0) AS total_tokens,"
    " COALESCE(SUM(cache_hit_tokens), 0) AS cache_hit_tokens,"
    " COALESCE(SUM(elapsed_ms), 0) AS elapsed_ms"
)

_COUNTERS: tuple[str, ...] = (
    "requests", "ok_count", "failed_count", "llm_calls", "tool_calls",
    "prompt_tokens", "completion_tokens", "total_tokens", "cache_hit_tokens", "elapsed_ms",
)


def _window(start: date, end: date) -> tuple[str, list[Any]]:
    return "ts >= ? AND ts < ?", [datewin.day_start_iso(start), datewin.day_start_iso(datewin.next_day(end))]


def _zero_bucket() -> dict[str, Any]:
    payload: dict[str, Any] = {key: 0 for key in _COUNTERS}
    payload["cost"] = 0.0
    return payload


def _add_row(bucket: dict[str, Any], row: dict[str, Any]) -> None:
    for key in _COUNTERS:
        bucket[key] += int(row.get(key) or 0)
    bucket["cost"] += usage_pricing.calculate_cost(
        prompt_tokens=row.get("prompt_tokens") or 0,
        completion_tokens=row.get("completion_tokens") or 0,
        cache_hit_tokens=row.get("cache_hit_tokens") or 0,
        model=row.get("model") or "",
    )["total_cost"]


def _finish(bucket: dict[str, Any]) -> dict[str, Any]:
    requests = bucket["requests"]
    payload = dict(bucket)
    payload["cost"] = round(float(payload.get("cost") or 0.0), 6)
    payload["avg_elapsed_ms"] = round(bucket["elapsed_ms"] / requests, 1) if requests else 0.0
    payload["success_rate"] = round(bucket["ok_count"] / requests, 4) if requests else 0.0
    return payload


def _grouped(start: date, end: date) -> list[dict[str, Any]]:
    """按 ``(日, 模型)`` 分组；外层再按桶合并。"""
    clause, params = _window(start, end)
    return sqlite_store.query(
        "SELECT substr(ts, 1, 10) AS day,"
        " COALESCE(NULLIF(model, ''), '') AS model,"
        f" {_AGG}"
        f" FROM usage_events WHERE {clause}"
        " GROUP BY day, model ORDER BY day",
        params,
    )


def summary(start: date, end: date) -> dict[str, Any]:
    """窗口内总量（概况页三张 KPI + 明细页表头合计 + 按模型排行）。"""
    bucket = _zero_bucket()
    by_model: dict[str, dict[str, Any]] = {}
    for row in _grouped(start, end):
        _add_row(bucket, row)
        key = str(row.get("model") or "") or "（未记录）"
        item = by_model.setdefault(key, _zero_bucket())
        _add_row(item, row)

    payload = _finish(bucket)
    pricing = usage_pricing.load_pricing()
    payload["currency"] = pricing["currency"]
    payload["pricing_configured"] = pricing["configured"]
    payload["days"] = (end - start).days + 1
    payload["by_model"] = [
        {"model": name, **_finish(item)}
        for name, item in sorted(
            by_model.items(), key=lambda pair: pair[1]["total_tokens"], reverse=True
        )
    ]
    return payload


def buckets(start: date, end: date, granularity: str = "day") -> list[dict[str, Any]]:
    """按日/周/月分桶，按时间正序，缺口**不补零**（与长城一致）。"""
    label = granularity if granularity in GRANULARITIES else "day"
    merged: dict[str, dict[str, Any]] = {}
    for row in _grouped(start, end):
        raw_day = str(row.get("day") or "")
        try:
            key = datewin.period_key(date.fromisoformat(raw_day), label)
        except ValueError:
            continue
        bucket = merged.setdefault(key, _zero_bucket())
        _add_row(bucket, row)
    return [{"period": key, **_finish(merged[key])} for key in sorted(merged)]


def entrypoints() -> list[str]:
    """审计页「全部入口」下拉的选项。"""
    rows = sqlite_store.query(
        "SELECT DISTINCT kind FROM usage_events WHERE kind <> '' ORDER BY kind"
    )
    return [str(row.get("kind")) for row in rows if row.get("kind")]


def requests(
    start: date,
    end: date,
    *,
    page: int = 1,
    page_size: int = 20,
    kind: str = "",
    status: str = "",
    keyword: str = "",
) -> dict[str, Any]:
    """请求审计分页。``status``：``ok`` / ``failed``；``keyword`` 模糊匹配模型/线程/错误。"""
    clause, params = _window(start, end)
    extras: list[str] = []
    if kind:
        extras.append("kind = ?")
        params.append(kind)
    if status == "ok":
        extras.append("ok = 1")
    elif status == "failed":
        extras.append("ok = 0")
    if keyword:
        like = f"%{keyword}%"
        extras.append("(model LIKE ? OR thread_id LIKE ? OR request_id LIKE ? OR error LIKE ?)")
        params.extend([like, like, like, like])
    where = f"WHERE {clause}" + "".join(f" AND {item}" for item in extras)

    size = max(1, min(int(page_size or 20), 200))
    current = max(1, int(page or 1))
    total = int(sqlite_store.scalar(f"SELECT COUNT(*) FROM usage_events {where}", params, default=0) or 0)
    rows = sqlite_store.query(
        "SELECT id, ts, thread_id, request_id, endpoint, kind, model, ok, error, elapsed_ms,"
        " llm_calls, tool_calls, prompt_tokens, completion_tokens, total_tokens,"
        " cache_hit_tokens, intent, username"
        f" FROM usage_events {where}"
        " ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
        [*params, size, (current - 1) * size],
    )

    items: list[dict[str, Any]] = []
    for row in rows:
        cost = usage_pricing.calculate_cost(
            prompt_tokens=row.get("prompt_tokens") or 0,
            completion_tokens=row.get("completion_tokens") or 0,
            cache_hit_tokens=row.get("cache_hit_tokens") or 0,
            model=row.get("model") or "",
        )
        items.append(
            {
                "id": int(row.get("id") or 0),
                "created_at": str(row.get("ts") or "").replace("T", " ")[:19],
                "thread_id": str(row.get("thread_id") or ""),
                "request_id": str(row.get("request_id") or ""),
                "endpoint": str(row.get("endpoint") or ""),
                "kind": str(row.get("kind") or ""),
                "model": str(row.get("model") or ""),
                "intent": str(row.get("intent") or ""),
                "username": str(row.get("username") or ""),
                "status": "ok" if int(row.get("ok") or 0) else "failed",
                "ok": bool(row.get("ok")),
                "error": str(row.get("error") or ""),
                "elapsed_ms": int(row.get("elapsed_ms") or 0),
                "llm_calls": int(row.get("llm_calls") or 0),
                "tool_calls": int(row.get("tool_calls") or 0),
                "prompt_tokens": int(row.get("prompt_tokens") or 0),
                "completion_tokens": int(row.get("completion_tokens") or 0),
                "total_tokens": int(row.get("total_tokens") or 0),
                "cache_hit_tokens": int(row.get("cache_hit_tokens") or 0),
                "cost": round(float(cost["total_cost"]), 4),
                "pricing_key": cost["pricing_key"],
            }
        )
    return {"items": items, "total": total, "page": current, "page_size": size}
