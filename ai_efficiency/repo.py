# -*- coding: utf-8 -*-
"""AI 人效仓储 —— 只碰 ``ai_efficiency_record`` 一张表，全部**实时聚合**。

## 为什么没有日聚合表

长城用 ``ai_efficiency_daily`` 做预聚合，代价是双写一致性与
``rebuild_daily`` 的口径漂移（硬编码 ``source_type IN (...)``、BIGINT 逐事件取整）。
华翔的账本是 SQLite 单机、量级万行，``SUM()`` 走索引在毫秒级 ——
**少一张表就少一类 bug**，所以这里全部实时算。

## 日期过滤

一律左闭右开 ``created_at >= 'YYYY-MM-DD 00:00:00' AND created_at < 次日``，
能用上 ``idx_eff_created``；``substr()`` 只用在 **SELECT 的桶表达式**上，不在 WHERE 里。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from core import ai_efficiency_config as config_module
from core import datewin, intent as intent_module, sqlite_store

from . import models

__all__ = [
    "insert_record",
    "totals",
    "timeline",
    "by_dimension",
    "by_user",
    "records",
    "conversation",
    "count",
]

_INSERT_SQL = (
    "INSERT OR IGNORE INTO ai_efficiency_record ("
    "event_id, source_type, user_id, username, endpoint, intent, skill_name, thread_id,"
    " request_id, ai_elapsed_ms, multiplier, multiplier_key, hourly_rate, saved_hours,"
    " saved_value, currency, capped, status, metadata_json, created_at"
    ") VALUES (" + ", ".join("?" for _ in range(20)) + ")"
)

_INSERT_ORDER: tuple[str, ...] = (
    "event_id", "source_type", "user_id", "username", "endpoint", "intent", "skill_name",
    "thread_id", "request_id", "ai_elapsed_ms", "multiplier", "multiplier_key",
    "hourly_rate", "saved_hours", "saved_value", "currency", "capped", "status",
    "metadata_json", "created_at",
)

#: 维度 → (分组表达式, 中文标签表)
_DIMENSIONS: dict[str, tuple[str, dict[str, str]]] = {
    "intent": (
        "COALESCE(NULLIF(intent, ''), 'unknown')",
        intent_module.INTENT_LABELS,
    ),
    "skill": (
        "COALESCE(NULLIF(skill_name, ''), 'unknown')",
        {},
    ),
    "source": (
        "source_type",
        {models.SOURCE_CONVERSATION: "对话", models.SOURCE_REPORT: "报告", models.SOURCE_TOOL: "技能调用"},
    ),
}

_SOURCE_LABEL_FALLBACK = "未分类"


def insert_record(payload: dict[str, Any]) -> int:
    """插一行；``event_id`` 已存在则忽略（幂等，回填可重复跑）。返回行 id，忽略时为 0。"""
    values = tuple(payload.get(key) for key in _INSERT_ORDER)
    if not sqlite_store.execute_many(_INSERT_SQL, [values]):
        return 0
    return int(
        sqlite_store.scalar(
            "SELECT id FROM ai_efficiency_record WHERE event_id = ?",
            (payload.get("event_id"),),
            default=0,
        )
        or 0
    )


def _window(start: date, end: date) -> tuple[str, list[Any]]:
    return "created_at >= ? AND created_at < ?", [
        datewin.day_start(start),
        datewin.day_start(datewin.next_day(end)),
    ]


def _source_clause(cfg: dict[str, Any] | None = None) -> str:
    """去重开启时只算主记录（会话/报告），技能级明细仅作下钻。"""
    config = cfg or config_module.load()
    dedupe = bool((config.get("aggregation") or {}).get("dedupe_tool_under_conversation", True))
    if not dedupe:
        return ""
    joined = ", ".join(f"'{item}'" for item in models.PRIMARY_SOURCES)
    return f" AND source_type IN ({joined})"


def _where(
    start: date,
    end: date,
    cfg: dict[str, Any] | None = None,
    *,
    dedupe: bool = True,
) -> tuple[str, list[Any]]:
    """时间窗 +（可选）主记录过滤。

    ``dedupe=False`` 只给 **技能维度** 用 —— 技能名只在 tool 记录上，
    跟着去重走会让「技能分布」永远只剩 ``unknown``。
    """
    clause, params = _window(start, end)
    return f"WHERE {clause}{_source_clause(cfg) if dedupe else ''}", params


_AGG_COLUMNS = (
    "COUNT(*) AS event_count,"
    " COALESCE(SUM(ai_elapsed_ms), 0) AS total_elapsed_ms,"
    " COALESCE(SUM(saved_hours), 0) AS total_saved_hours,"
    " COALESCE(SUM(saved_value), 0) AS total_saved_value,"
    " COALESCE(AVG(multiplier), 0) AS avg_multiplier"
)


def _with_avg(payload: dict[str, Any]) -> dict[str, Any]:
    """``平均折算系数`` = 节省工时 / AI 耗时（不是 multiplier 的算术平均）。"""
    elapsed = float(payload.get("total_elapsed_ms") or 0)
    hours = float(payload.get("total_saved_hours") or 0)
    payload["avg_multiplier"] = round(hours / (elapsed / 3_600_000.0), 4) if elapsed > 0 else 0.0
    return payload


def totals(
    start: date,
    end: date,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """窗口内的总量（KPI 卡的数据源）。"""
    where, params = _where(start, end, cfg)
    rows = sqlite_store.query(f"SELECT {_AGG_COLUMNS} FROM ai_efficiency_record {where}", params)
    payload = models.normalize_record(rows[0]) if rows else models.normalize_record({})
    return _with_avg(payload)


def timeline(start: date, end: date, granularity: str = "day") -> list[dict[str, Any]]:
    """按日/周/月出趋势点。周桶用 Python 侧 ISO 周（sqlite 没有 ``YEARWEEK``）。"""
    where, params = _where(start, end)
    rows = sqlite_store.query(
        "SELECT substr(created_at, 1, 10) AS day,"
        f" {_AGG_COLUMNS}"
        f" FROM ai_efficiency_record {where}"
        " GROUP BY day ORDER BY day",
        params,
    )
    if granularity not in {"week", "month"}:
        return [
            {"period": str(row.pop("day")), **_with_avg(models.normalize_record(row))}
            for row in rows
        ]

    buckets: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            day = date.fromisoformat(str(row.get("day")))
        except ValueError:
            continue
        key = datewin.period_key(day, granularity)
        item = buckets.setdefault(
            key,
            {"event_count": 0, "total_elapsed_ms": 0, "total_saved_hours": 0.0, "total_saved_value": 0.0},
        )
        item["event_count"] += int(row.get("event_count") or 0)
        item["total_elapsed_ms"] += int(row.get("total_elapsed_ms") or 0)
        item["total_saved_hours"] += float(row.get("total_saved_hours") or 0)
        item["total_saved_value"] += float(row.get("total_saved_value") or 0)

    points: list[dict[str, Any]] = []
    for key in sorted(buckets):
        item = buckets[key]
        payload = _with_avg(
            models.normalize_record({**item, "event_count": item["event_count"]})
        )
        points.append({"period": key, **payload})
    return points


def by_dimension(start: date, end: date, dimension: str) -> list[dict[str, Any]]:
    """``intent`` / ``skill`` / ``source`` 三种分布，按节省工时倒序。"""
    if dimension not in _DIMENSIONS:
        raise ValueError(f"不支持的维度：{dimension}")
    expr, labels = _DIMENSIONS[dimension]
    # 技能分布必须读 tool 记录，否则只有 unknown 一行。
    where, params = _where(start, end, dedupe=dimension != "skill")
    rows = sqlite_store.query(
        f"SELECT {expr} AS key, {_AGG_COLUMNS}"
        f" FROM ai_efficiency_record {where}"
        " GROUP BY key ORDER BY total_saved_hours DESC, key",
        params,
    )
    payload: list[dict[str, Any]] = []
    for row in rows:
        key = str(row.pop("key"))
        item = _with_avg(models.normalize_record(row))
        item["key"] = key
        item["label"] = labels.get(key) or (_SOURCE_LABEL_FALLBACK if key == "unknown" else key)
        payload.append(item)
    return payload


def by_user(start: date, end: date) -> list[dict[str, Any]]:
    """用户排行 —— 华翔没有用户体系，至多一行「匿名用户」。"""
    aggregate = totals(start, end)
    if not aggregate["event_count"]:
        return []
    return [
        {
            "user_id": models.ANONYMOUS_USER_ID,
            "username": models.ANONYMOUS_USERNAME,
            "is_anonymous": True,
            **aggregate,
        }
    ]


def _filters(
    start: date,
    end: date,
    *,
    intent: str = "",
    skill: str = "",
    source_type: str = "",
    status: str = "",
    thread_id: str = "",
) -> tuple[str, list[Any]]:
    clause, params = _window(start, end)
    extras: list[str] = []
    if intent:
        extras.append("intent = ?")
        params.append(intent)
    if skill:
        extras.append("skill_name = ?")
        params.append(skill)
    if source_type:
        extras.append("source_type = ?")
        params.append(source_type)
    if status:
        extras.append("status = ?")
        params.append(status)
    if thread_id:
        extras.append("thread_id = ?")
        params.append(thread_id)
    where = "WHERE " + clause + ("".join(f" AND {item}" for item in extras))
    return where, params


def records(
    start: date,
    end: date,
    *,
    page: int = 1,
    page_size: int = 20,
    order_by: str = "created_at",
    order: str = "desc",
    intent: str = "",
    skill: str = "",
    source_type: str = "",
    status: str = "",
    thread_id: str = "",
) -> dict[str, Any]:
    """明细分页。``ORDER BY`` 补 ``id`` 兜底 —— 同一秒多行翻页不会重复/漏出。"""
    column = order_by if order_by in models.ORDER_BY_WHITELIST else "created_at"
    direction = "ASC" if str(order).lower() == "asc" else "DESC"
    size = max(1, min(int(page_size or 20), 200))
    current = max(1, int(page or 1))
    where, params = _filters(
        start, end, intent=intent, skill=skill, source_type=source_type,
        status=status, thread_id=thread_id,
    )
    total = int(sqlite_store.scalar(f"SELECT COUNT(*) FROM ai_efficiency_record {where}", params, default=0) or 0)
    rows = sqlite_store.query(
        f"SELECT {', '.join(models.RECORD_COLUMNS)} FROM ai_efficiency_record {where}"
        f" ORDER BY {column} {direction}, id {direction} LIMIT ? OFFSET ?",
        [*params, size, (current - 1) * size],
    )
    items = [models.row_to_json(row) for row in rows]
    return {"items": items, "total": total, "page": current, "page_size": size}


def conversation(thread_id: str) -> dict[str, Any]:
    """单个会话的人效溯源（只取主记录，避免技能级重复计工时）。"""
    joined = ", ".join(f"'{item}'" for item in models.PRIMARY_SOURCES)
    where = f"WHERE thread_id = ? AND source_type IN ({joined})"
    params: list[Any] = [str(thread_id or "")]
    aggregate_rows = sqlite_store.query(
        f"SELECT {_AGG_COLUMNS} FROM ai_efficiency_record {where}", params
    )
    aggregate = models.normalize_record(aggregate_rows[0] if aggregate_rows else {})
    if aggregate["event_count"]:
        aggregate = _with_avg(aggregate)
    records_rows = sqlite_store.query(
        f"SELECT {', '.join(models.RECORD_COLUMNS)} FROM ai_efficiency_record {where}"
        " ORDER BY created_at DESC, id DESC LIMIT 500",
        params,
    )
    return {
        "thread_id": str(thread_id or ""),
        "event_count": aggregate["event_count"],
        "ai_elapsed_ms": aggregate["total_elapsed_ms"],
        "saved_hours": aggregate["total_saved_hours"],
        "saved_value": aggregate["total_saved_value"],
        "avg_multiplier": aggregate.get("avg_multiplier", 0.0),
        "currency": user_currency(),
        "records": [models.row_to_json(row) for row in records_rows],
    }


def user_currency() -> str:
    return str(config_module.load().get("currency") or "CNY")


def count() -> int:
    return int(sqlite_store.scalar("SELECT COUNT(*) FROM ai_efficiency_record", default=0) or 0)
