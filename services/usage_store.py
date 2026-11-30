# -*- coding: utf-8 -*-
"""用量账本 —— 每次对话落一行到 ``data/store/service.sqlite3`` 的 ``usage_events``。

## 只记账，不阻塞

``record()`` **不抛异常**。统计失败绝不能把用户的对话搞崩 —— 宁可丢一行用量，
也不能让一次成功的问答因为 sqlite 锁竞争而返回 500。

## 时间怎么比

``ts`` 统一由 ``time.strftime("%Y-%m-%dT%H:%M:%S")`` 生成（本地时间、``T`` 分隔）。
截断点在 Python 侧算好再当参数传，不用 sqlite 的 ``datetime('now')`` ——
后者是 UTC 且用空格分隔，跟本表格式不一致，跨时区会算错一天的边界。
"""
from __future__ import annotations

import json
import logging
import statistics
import time
from pathlib import Path
from typing import Any

from core import paths, sqlite_store

__all__ = [
    "FIELDS",
    "record",
    "summary",
    "trend",
    "requests",
    "pricing",
    "cost",
    "cost_summary",
    "purge",
    "count",
]

LOGGER = logging.getLogger("mes.usage")

#: 可写列的**白名单** —— 动态拼 SQL 前必须过这一关。
#: 后 7 列由 ``core.sqlite_store._ensure_columns`` 在老库上补出，顺序不要调整。
FIELDS: tuple[str, ...] = (
    "ts",
    "thread_id",
    "kind",
    "model",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "elapsed_ms",
    "tool_calls",
    "llm_calls",
    "steps",
    "ok",
    "error",
    "message_chars",
    "answer_chars",
    "request_id",
    "endpoint",
    "intent",
    "cache_hit_tokens",
    "cache_miss_tokens",
    "user_id",
    "username",
)

PRICING_PATH = paths.CONF_DIR / "usage_pricing.json"

_INSERT = (
    "INSERT INTO usage_events ("
    + ", ".join(FIELDS)
    + ") VALUES ("
    + ", ".join("?" for _ in FIELDS)
    + ")"
)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _cutoff(days: int) -> str:
    """``days`` 天前的时间戳；``days <= 0`` 返回空串表示不限制。"""
    if not days or days <= 0:
        return ""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400))


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def record(
    *,
    thread_id: str = "",
    kind: str = "chat",
    model: str = "",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    elapsed_ms: int = 0,
    tool_calls: int = 0,
    llm_calls: int = 0,
    steps: int = 0,
    ok: bool = True,
    error: str = "",
    message_chars: int = 0,
    answer_chars: int = 0,
    request_id: str = "",
    endpoint: str = "",
    intent: str = "",
    cache_hit_tokens: int = 0,
    cache_miss_tokens: int | None = None,
    user_id: int = 0,
    username: str = "",
) -> int:
    """记一次用量。**永不抛异常**，失败只打日志并返回 0。

    后 7 个参数都是可选的，老调用点不改也能跑（列默认空/0）。
    ``cache_miss_tokens`` 不传时按 ``prompt_tokens - cache_hit_tokens`` 推算。
    """
    prompt_tokens = _int(prompt_tokens)
    completion_tokens = _int(completion_tokens)
    total_tokens = _int(total_tokens) or (prompt_tokens + completion_tokens)
    cache_hit = max(_int(cache_hit_tokens), 0)
    cache_miss = _int(cache_miss_tokens)
    if cache_miss_tokens is None:
        cache_miss = max(prompt_tokens - cache_hit, 0)
    values = (
        _now(),
        str(thread_id or ""),
        str(kind or "chat"),
        str(model or ""),
        prompt_tokens,
        completion_tokens,
        total_tokens,
        _int(elapsed_ms),
        _int(tool_calls),
        _int(llm_calls),
        _int(steps),
        1 if ok else 0,
        str(error or "") or None,
        _int(message_chars),
        _int(answer_chars),
        str(request_id or ""),
        str(endpoint or ""),
        str(intent or "") or None,
        cache_hit,
        cache_miss,
        _int(user_id),
        str(username or "") or None,
    )
    try:
        return sqlite_store.execute(_INSERT, values)
    except Exception as exc:  # noqa: BLE001 - 记账失败不能影响主流程
        LOGGER.warning("用量落盘失败（已忽略）: %s", exc)
        return 0


def count() -> int:
    return int(sqlite_store.scalar("SELECT COUNT(*) FROM usage_events", default=0) or 0)


def _where(days: int, thread_id: str, kind: str = "") -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    cutoff = _cutoff(days)
    if cutoff:
        clauses.append("ts >= ?")
        params.append(cutoff)
    if thread_id:
        clauses.append("thread_id = ?")
        params.append(thread_id)
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def summary(*, days: int = 30, thread_id: str = "") -> dict[str, Any]:
    """总量 + 分模型 + 分类型 + 分天。"""
    where, params = _where(days, thread_id)
    totals = sqlite_store.query(
        "SELECT COUNT(*) AS requests,"
        " SUM(CASE WHEN ok = 1 THEN 1 ELSE 0 END) AS ok_requests,"
        " SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END) AS failed_requests,"
        " COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,"
        " COALESCE(SUM(completion_tokens), 0) AS completion_tokens,"
        " COALESCE(SUM(total_tokens), 0) AS total_tokens,"
        " COALESCE(SUM(elapsed_ms), 0) AS elapsed_ms,"
        " COALESCE(SUM(tool_calls), 0) AS tool_calls,"
        " COALESCE(SUM(llm_calls), 0) AS llm_calls,"
        " COALESCE(SUM(answer_chars), 0) AS answer_chars,"
        " COUNT(DISTINCT thread_id) AS threads"
        f" FROM usage_events{where}",
        params,
    )
    row = totals[0] if totals else {}
    requests = _int(row.get("requests"))
    ok_requests = _int(row.get("ok_requests"))

    elapsed = [
        _int(item.get("elapsed_ms"))
        for item in sqlite_store.query(
            f"SELECT elapsed_ms FROM usage_events{where}", params
        )
        if _int(item.get("elapsed_ms")) > 0
    ]
    latencies = {
        "avg_ms": round(statistics.fmean(elapsed), 1) if elapsed else None,
        "p95_ms": round(_percentile(elapsed, 0.95), 1) if elapsed else None,
        "max_ms": max(elapsed) if elapsed else None,
    }

    by_model = sqlite_store.query(
        "SELECT model, COUNT(*) AS requests,"
        " COALESCE(SUM(total_tokens), 0) AS total_tokens,"
        " COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,"
        " COALESCE(SUM(completion_tokens), 0) AS completion_tokens,"
        " COALESCE(AVG(elapsed_ms), 0) AS avg_ms"
        f" FROM usage_events{where}"
        " GROUP BY model ORDER BY requests DESC",
        params,
    )
    by_kind = sqlite_store.query(
        "SELECT kind, COUNT(*) AS requests,"
        " COALESCE(SUM(total_tokens), 0) AS total_tokens"
        f" FROM usage_events{where}"
        " GROUP BY kind ORDER BY requests DESC",
        params,
    )
    daily = sqlite_store.query(
        "SELECT substr(ts, 1, 10) AS day, COUNT(*) AS requests,"
        " COALESCE(SUM(total_tokens), 0) AS total_tokens,"
        " COALESCE(SUM(CASE WHEN ok = 1 THEN 1 ELSE 0 END), 0) AS ok_requests,"
        " COALESCE(AVG(elapsed_ms), 0) AS avg_ms"
        f" FROM usage_events{where}"
        " GROUP BY day ORDER BY day DESC LIMIT 90",
        params,
    )

    return {
        "days": days,
        "thread_id": thread_id,
        "totals": {
            "requests": requests,
            "ok_requests": ok_requests,
            "failed_requests": _int(row.get("failed_requests")),
            "threads": _int(row.get("threads")),
            "prompt_tokens": _int(row.get("prompt_tokens")),
            "completion_tokens": _int(row.get("completion_tokens")),
            "total_tokens": _int(row.get("total_tokens")),
            "elapsed_ms": _int(row.get("elapsed_ms")),
            "tool_calls": _int(row.get("tool_calls")),
            "llm_calls": _int(row.get("llm_calls")),
            "answer_chars": _int(row.get("answer_chars")),
            "success_rate": round(ok_requests / requests, 4) if requests else None,
            "tokens_per_request": round(_int(row.get("total_tokens")) / requests, 1) if requests else None,
        },
        "latency": latencies,
        "by_model": by_model,
        "by_kind": by_kind,
        "daily": list(reversed(daily)),
    }


def _percentile(values: list[int], ratio: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, int(round(ratio * (len(ordered) - 1)))))
    return float(ordered[index])


_GRANULARITY: dict[str, str] = {
    "day": "substr(ts, 1, 10)",
    "week": "strftime('%Y-W%W', ts)",
    "month": "substr(ts, 1, 7)",
    "hour": "substr(ts, 1, 13)",
}


def trend(
    *, granularity: str = "day", days: int = 30, thread_id: str = "", kind: str = ""
) -> dict[str, Any]:
    """按天/周/月/小时聚合。未知粒度按天处理。"""
    key = (granularity or "day").lower()
    granularity = key if key in _GRANULARITY else "day"
    expression = _GRANULARITY[granularity]
    where, params = _where(days, thread_id, kind)
    rows = sqlite_store.query(
        f"SELECT {expression} AS bucket, COUNT(*) AS requests,"
        " COALESCE(SUM(total_tokens), 0) AS total_tokens,"
        " COALESCE(SUM(CASE WHEN ok = 1 THEN 1 ELSE 0 END), 0) AS ok_requests,"
        " COALESCE(AVG(elapsed_ms), 0) AS avg_ms,"
        " COALESCE(SUM(tool_calls), 0) AS tool_calls"
        f" FROM usage_events{where}"
        " GROUP BY bucket ORDER BY bucket",
        params,
    )
    return {
        "granularity": granularity,
        "days": days,
        "thread_id": thread_id,
        "points": rows,
        "count": len(rows),
    }


def requests(
    *, limit: int = 50, offset: int = 0, thread_id: str = "", ok: bool | None = None, days: int = 0
) -> dict[str, Any]:
    """分页列出明细（新→旧）。"""
    where, params = _where(days, thread_id)
    if ok is not None:
        where = (where + " AND " if where else " WHERE ") + "ok = ?"
        params.append(1 if ok else 0)
    total = int(sqlite_store.scalar(f"SELECT COUNT(*) FROM usage_events{where}", params, default=0) or 0)
    rows = sqlite_store.query(
        f"SELECT {', '.join(FIELDS)}, id FROM usage_events{where} ORDER BY id DESC LIMIT ? OFFSET ?",
        [*params, limit, offset],
    )
    return {"items": rows, "total": total, "limit": limit, "offset": offset}


# ── 成本（价格可空：空就只报用量）─────────────────────────────
_PRICE_CACHE: tuple[float, dict[str, Any]] | None = None


def _read_json(path: Path) -> dict[str, Any]:
    """读价格表；文件不存在/不是合法 JSON 都按「未配置」处理。"""
    global _PRICE_CACHE
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return {}
    if _PRICE_CACHE is not None and _PRICE_CACHE[0] == stamp:
        return _PRICE_CACHE[1]
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        LOGGER.warning("价格表读取失败（按未配置处理）: %s", exc)
        return {}
    payload = data if isinstance(data, dict) else {}
    _PRICE_CACHE = (stamp, payload)
    return payload


def pricing() -> dict[str, Any]:
    raw = _read_json(PRICING_PATH)
    models = raw.get("models") or {}
    default = raw.get("default") or {}
    configured = any(
        (item or {}).get("input") is not None or (item or {}).get("output") is not None
        for item in models.values()
    )
    return {
        "currency": raw.get("currency") or "CNY",
        "unit": raw.get("unit") or "per_1m_tokens",
        "models": models,
        "default": default,
        "configured": configured,
        "path": str(PRICING_PATH),
        "hint": ""
        if configured
        else f"还没填单价：在 {PRICING_PATH} 的 models 里写上每百万 token 的价格即可显示成本",
    }


def cost(prompt_tokens: int, completion_tokens: int, model: str = "") -> float | None:
    """按价格表算一次调用成本；任何一侧价格为空 → ``None``（不猜）。"""
    table = pricing()
    entry = (table["models"] or {}).get(model) or table["default"] or {}
    price_in = entry.get("input")
    price_out = entry.get("output")
    # 单边缺价也算不出来；之前只判“两边都空”，会静默把缺的一边按 0 计。
    if price_in is None or price_out is None:
        return None
    return round(
        _int(prompt_tokens) / 1e6 * float(price_in or 0)
        + _int(completion_tokens) / 1e6 * float(price_out or 0),
        6,
    )


def cost_summary(*, days: int = 30) -> dict[str, Any]:
    """按模型汇总成本；没配价格时 ``cost`` 全为 ``None``。"""
    table = pricing()
    where, params = _where(days, "")
    rows = sqlite_store.query(
        "SELECT model, COUNT(*) AS requests,"
        " COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,"
        " COALESCE(SUM(completion_tokens), 0) AS completion_tokens,"
        " COALESCE(SUM(total_tokens), 0) AS total_tokens"
        f" FROM usage_events{where}"
        " GROUP BY model ORDER BY total_tokens DESC",
        params,
    )
    total = 0.0
    priced = False
    for row in rows:
        value = cost(row["prompt_tokens"], row["completion_tokens"], row["model"])
        row["cost"] = value
        if value is not None:
            priced = True
            total += value
    return {
        "days": days,
        "currency": table["currency"],
        "configured": table["configured"],
        "models": rows,
        "total_cost": round(total, 6) if priced else None,
        "hint": table["hint"],
    }


def purge(*, days: int = 180, dry_run: bool = True) -> dict[str, Any]:
    """删掉 ``days`` 天之前的明细。默认只演练。"""
    cutoff = _cutoff(days)
    matched = int(
        sqlite_store.scalar("SELECT COUNT(*) FROM usage_events WHERE ts < ?", [cutoff], default=0) or 0
    )
    payload = {"days": days, "cutoff": cutoff, "matched": matched, "deleted": 0, "dry_run": dry_run}
    if dry_run or not matched:
        return payload
    with sqlite_store.connect() as conn:
        cur = conn.execute("DELETE FROM usage_events WHERE ts < ?", (cutoff,))
        payload["deleted"] = int(cur.rowcount or 0)
    return payload
