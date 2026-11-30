# -*- coding: utf-8 -*-
"""人效视角的聚合 —— 把 ``usage_events`` 换算成「省了多少人工」。

## 这里是估算，不是实测

``saved_minutes`` = 成功请求数 × ``minutes_saved_per_success`` + 工具调用数 ×
``minutes_saved_per_tool_call``，系数全在 ``conf/efficiency_model.json``。
响应里一定同时返回 ``assumptions``，前端展示时必须带上 —— 一个不带口径的
「本月省了 87 小时」是没法被质询的，那也是这类看板最容易被质疑的地方。

``leverage``（等效工时 / AI 实际耗时）用来判断「值不值」：小于 1 说明 AI 花的时间
比它省下来的还多，这时候应该优化提示词或换更快的模型，而不是继续吹效率。
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from core import paths, sqlite_store
from services import usage_store

__all__ = ["MODEL_PATH", "assumptions", "summary", "threads", "hourly"]

LOGGER = logging.getLogger("mes.efficiency")

MODEL_PATH = paths.CONF_DIR / "efficiency_model.json"

_DEFAULTS: dict[str, Any] = {
    "currency": "CNY",
    "hourly_rate": 0,
    "minutes_saved_per_success": 0,
    "minutes_saved_per_tool_call": 0,
    "counted_kinds": ["chat", "chat_sync"],
}

_CACHE: tuple[float, dict[str, Any]] | None = None


def assumptions() -> dict[str, Any]:
    """当前换算口径（文件改了会自动生效，按 mtime 缓存）。"""
    global _CACHE
    try:
        stamp = MODEL_PATH.stat().st_mtime
    except OSError:
        return dict(_DEFAULTS)
    if _CACHE is not None and _CACHE[0] == stamp:
        return _CACHE[1]
    try:
        with MODEL_PATH.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError) as exc:
        LOGGER.warning("人效口径读取失败（用默认值）: %s", exc)
        return dict(_DEFAULTS)
    payload = dict(_DEFAULTS)
    if isinstance(raw, dict):
        payload.update({key: value for key, value in raw.items() if not key.startswith("_")})
    _CACHE = (stamp, payload)
    return payload


def _where(days: int) -> tuple[str, list[Any]]:
    if not days or days <= 0:
        return "", []
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400))
    return " WHERE ts >= ?", [cutoff]


def _saved(ok_requests: int, tool_calls: int, model: dict[str, Any]) -> dict[str, Any]:
    minutes = (
        ok_requests * float(model.get("minutes_saved_per_success") or 0)
        + tool_calls * float(model.get("minutes_saved_per_tool_call") or 0)
    )
    rate = float(model.get("hourly_rate") or 0)
    return {
        "saved_minutes": round(minutes, 1),
        "saved_hours": round(minutes / 60, 2),
        "saved_value": round(minutes / 60 * rate, 2) if rate else None,
        "currency": model.get("currency") or "CNY",
    }


def summary(*, days: int = 30) -> dict[str, Any]:
    """人效总览：请求量、AI 耗时、等效工时、杠杆比。"""
    model = assumptions()
    usage = usage_store.summary(days=days)
    totals = usage["totals"]
    ok_requests = int(totals.get("ok_requests") or 0)
    tool_calls = int(totals.get("tool_calls") or 0)
    ai_minutes = round(int(totals.get("elapsed_ms") or 0) / 60000, 2)
    saved = _saved(ok_requests, tool_calls, model)
    requests = int(totals.get("requests") or 0)

    return {
        "days": days,
        "requests": requests,
        "ok_requests": ok_requests,
        "active_threads": int(totals.get("threads") or 0),
        "requests_per_day": round(requests / days, 2) if days else None,
        "total_tokens": int(totals.get("total_tokens") or 0),
        "tokens_per_request": totals.get("tokens_per_request"),
        "tool_calls_per_request": round(tool_calls / requests, 2) if requests else None,
        "llm_calls_per_request": round(int(totals.get("llm_calls") or 0) / requests, 2)
        if requests
        else None,
        "success_rate": totals.get("success_rate"),
        "latency": usage["latency"],
        "ai_minutes": ai_minutes,
        **saved,
        "leverage": round(saved["saved_minutes"] / ai_minutes, 2) if ai_minutes else None,
        "leverage_note": ""
        if not ai_minutes
        else (
            "等效工时 / AI 耗时，>1 才划算"
            if saved["saved_minutes"] / ai_minutes >= 1
            else "AI 花的时间比省下来的还多：先优化提示词或换更快的模型"
        ),
        "assumptions": model,
        "disclaimer": "saved_minutes/saved_value 是按 conf/efficiency_model.json 的系数估算的等效值，不是实测节省。",
    }


def threads(*, days: int = 30, limit: int = 20) -> dict[str, Any]:
    """按会话聚合，找出「问得多、问得值」的题目类型。"""
    model = assumptions()
    where, params = _where(days)
    rows = sqlite_store.query(
        "SELECT thread_id, COUNT(*) AS requests,"
        " SUM(CASE WHEN ok = 1 THEN 1 ELSE 0 END) AS ok_requests,"
        " COALESCE(SUM(total_tokens), 0) AS total_tokens,"
        " COALESCE(SUM(tool_calls), 0) AS tool_calls,"
        " COALESCE(AVG(elapsed_ms), 0) AS avg_ms,"
        " MIN(ts) AS first_ts, MAX(ts) AS last_ts"
        f" FROM usage_events{where}"
        " GROUP BY thread_id ORDER BY requests DESC LIMIT ?",
        [*params, limit],
    )
    items = []
    for row in rows:
        saved = _saved(int(row["ok_requests"] or 0), int(row["tool_calls"] or 0), model)
        items.append(
            {
                "thread_id": row["thread_id"],
                "requests": row["requests"],
                "ok_requests": row["ok_requests"],
                "total_tokens": row["total_tokens"],
                "tool_calls": row["tool_calls"],
                "avg_ms": round(float(row["avg_ms"] or 0), 1),
                "first_ts": row["first_ts"],
                "last_ts": row["last_ts"],
                "saved_minutes": saved["saved_minutes"],
                "saved_value": saved["saved_value"],
            }
        )
    return {
        "days": days,
        "items": items,
        "count": len(items),
        "currency": model.get("currency") or "CNY",
        "assumptions": model,
    }


def hourly(*, days: int = 30) -> dict[str, Any]:
    """24 小时分布 —— 看看到底是哪个班次在用。"""
    where, params = _where(days)
    rows = sqlite_store.query(
        "SELECT substr(ts, 12, 2) AS hour, COUNT(*) AS requests,"
        " COALESCE(SUM(total_tokens), 0) AS total_tokens"
        f" FROM usage_events{where}"
        " GROUP BY hour ORDER BY hour",
        params,
    )
    peak = max(rows, key=lambda item: item["requests"]) if rows else None
    return {
        "days": days,
        "points": rows,
        "peak_hour": peak["hour"] if peak else None,
        "peak_requests": peak["requests"] if peak else 0,
        "note": "hour 是服务器本地时间的整点（00-23）",
    }
