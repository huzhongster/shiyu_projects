# -*- coding: utf-8 -*-
"""services.ts_chart —— AI 问答内联趋势图的图表 DTO 编排（只读）。

职责边界
========
* **不重复实现检测算法**：曲线与异常段都来自 :func:`services.ts_anomaly.detect_point`，
  因此时间窗、``run_state``、小时聚合、基线口径与数据底座/巡检完全一致。
* **只输出有界数据**：问答的 SSE 帧里只放图表元数据；真正的曲线由
  ``GET /api/v1/ts/chart`` 现查，最多 800~1200 点，避免把整窗原始点塞进模型上下文。
* **不画图**：本模块只生成前端 ECharts 可消费的 DTO，渲染在
  ``frontend/src/components/ask/AskChartCard.vue``。

图表 DTO 设计为可持久化的“元数据 + 有界数据”：
``describe_chart()`` 给 Agent 工具返回紧凑元数据；``build_chart()`` 给前端返回
曲线与异常点/段。
"""
from __future__ import annotations

import hashlib
import json
import math
import statistics
from typing import Any, Iterable

from services import ts_anomaly as ts_anomaly_service

__all__ = [
    "DEFAULT_MAX_POINTS",
    "MAX_POINTS_HARD",
    "describe_chart",
    "build_chart",
    "chart_artifact",
]

DEFAULT_MAX_POINTS = 800
MAX_POINTS_HARD = 2000
MAX_POINTS_SOFT = 1200
MAX_POINTS_ANOMALY = 200
MAX_SEGMENTS = 100


def _num(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _device_name(out: dict[str, Any]) -> str:
    dev = out.get("device") or {}
    return str(dev.get("device_name") or dev.get("device_code") or out.get("entity") or "")


def _chart_id(entity: str, param: str, start: str | None, end: str | None,
              methods: Iterable[str] | None, run_state: int) -> str:
    raw = "|".join([
        str(entity), str(param), str(start or ""), str(end or ""),
        ",".join(methods or []), str(run_state),
    ])
    return "chart_" + hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def _title(out: dict[str, Any]) -> str:
    name = _device_name(out)
    label = str(out.get("label") or out.get("param") or "")
    win = out.get("window") or {}
    start = str(win.get("start") or "")
    stop = str(win.get("stop") or "")
    suffix = f" · {start[:10]} ~ {stop[:10]}" if start and stop else ""
    return f"{name} {label}{suffix}".strip()


def _query(out: dict[str, Any], methods: Iterable[str] | None,
           run_state: int, max_points: int) -> dict[str, Any]:
    win = out.get("window") or {}
    return {
        "entity": out.get("entity"),
        "param": out.get("param"),
        "start": win.get("start"),
        "end": win.get("stop"),
        "methods": list(methods or []),
        "runState": int(run_state),
        "maxPoints": int(max_points),
    }


def _stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "min": None, "max": None, "mean": None, "sd": None}
    return {
        "n": len(values),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "mean": round(statistics.fmean(values), 4),
        "sd": round(statistics.pstdev(values), 4) if len(values) > 1 else 0.0,
    }


def _cap_even(items: list[Any], limit: int) -> list[Any]:
    """按顺序均匀取点，保留首尾；用于异常点/段上限。"""
    if len(items) <= limit:
        return items
    if limit <= 1:
        return items[:limit]
    step = (len(items) - 1) / float(limit - 1)
    picked = [items[round(i * step)] for i in range(limit)]
    # 去重并保持顺序
    seen = set()
    out = []
    for x in picked:
        key = id(x)
        if key not in seen:
            seen.add(key)
            out.append(x)
    return out


def _downsample(samples: list[dict[str, Any]], max_points: int) -> tuple[list[dict[str, Any]], int, str]:
    """按时间桶均值降采样；返回 (series, bucket_ms, profile)。

    曲线只负责“看趋势”；异常点/段始终保留原始检测结果，绝不能从降采样线
    重新检测。
    """
    n = len(samples)
    if n <= max_points:
        return samples, 0, "raw"
    first = int(samples[0]["tsMs"])
    last = int(samples[-1]["tsMs"])
    span = max(1, last - first)
    bucket_ms = max(1000, int(math.ceil(span / max_points / 1000.0) * 1000))
    buckets: dict[int, list[float]] = {}
    for row in samples:
        ts = int(row["tsMs"])
        key = first + ((ts - first) // bucket_ms) * bucket_ms
        buckets.setdefault(key, []).append(float(row["value"]))
    series = [
        {"tsMs": ts, "value": round(statistics.fmean(vals), 4)}
        for ts, vals in sorted(buckets.items())
    ]
    return series, bucket_ms, "decimated"


def _base_dto(out: dict[str, Any], *, methods: Iterable[str] | None,
              run_state: int, max_points: int) -> dict[str, Any]:
    win = out.get("window") or {}
    return {
        "specVersion": "1",
        "id": _chart_id(
            str(out.get("entity") or ""), str(out.get("param") or ""),
            win.get("start"), win.get("stop"), methods, run_state,
        ),
        "kind": "ts_line",
        "format": "echarts",
        "title": _title(out),
        "entity": out.get("entity"),
        "param": out.get("param"),
        "label": out.get("label"),
        "unit": out.get("unit") or "",
        "runState": int(run_state),
        "query": _query(out, methods, run_state, max_points),
        "window": win,
        "dataWindow": out.get("dataWindow") or {},
        "coarse": bool(out.get("coarse")),
        "summary": out.get("summary") or {},
        "baseline": out.get("baseline") or {},
        "detectors": out.get("detectors") or {},
        "rulesNature": out.get("rulesNature") or "建议",
        "device": out.get("device") or {},
        "notes": list(out.get("notes") or []),
    }


def describe_chart(
    entity: str,
    param: str,
    *,
    start: Any = None,
    end: Any = None,
    days: int = 1,
    methods: Iterable[str] | None = None,
    run_state: int = 1,
    max_points: int = DEFAULT_MAX_POINTS,
) -> dict[str, Any]:
    """校验参数并返回 Agent 工具用的紧凑图表元数据（不返回曲线点）。"""
    cap = max(100, min(int(max_points or DEFAULT_MAX_POINTS), MAX_POINTS_HARD))
    method_list = [str(x).strip() for x in (methods or []) if str(x).strip()] or None
    out = ts_anomaly_service.detect_point(
        entity, param,
        start=start, end=end, days=days, run_state=run_state,
        methods=method_list, include_samples=False,
    )
    chart = _base_dto(out, methods=method_list, run_state=run_state, max_points=cap)
    chart["insufficient"] = bool((out.get("summary") or {}).get("insufficient"))
    chart["n"] = int((out.get("summary") or {}).get("n") or 0)
    return chart


def build_chart(
    entity: str,
    param: str,
    *,
    start: Any = None,
    end: Any = None,
    days: int = 1,
    methods: Iterable[str] | None = None,
    run_state: int = 1,
    max_points: int = DEFAULT_MAX_POINTS,
) -> dict[str, Any]:
    """返回前端图表卡片的完整有界 DTO：曲线 + 异常点/段 + 统计。"""
    cap = max(100, min(int(max_points or DEFAULT_MAX_POINTS), MAX_POINTS_SOFT))
    method_list = [str(x).strip() for x in (methods or []) if str(x).strip()] or None
    out = ts_anomaly_service.detect_point(
        entity, param,
        start=start, end=end, days=days, run_state=run_state,
        methods=method_list, include_samples=True,
    )
    chart = _base_dto(out, methods=method_list, run_state=run_state, max_points=cap)
    samples = list(out.get("samples") or [])
    values = [_num(x.get("value")) for x in samples]
    values = [x for x in values if x is not None]
    series, bucket_ms, profile = _downsample(samples, cap)
    chart.update({
        "profile": profile,
        "bucketMs": bucket_ms,
        "count": len(series),
        "totalCount": len(samples),
        "truncated": len(series) < len(samples),
        "series": series,
        "points": _cap_even(list(out.get("points") or []), MAX_POINTS_ANOMALY),
        "segments": _cap_even(list(out.get("segments") or []), MAX_SEGMENTS),
        "stats": _stats(values),
    })
    return chart


def chart_artifact(tool_name: str, output: Any) -> dict[str, Any] | None:
    """从 ``render_ts_chart`` 的工具输出中提取可持久化的图表元数据。

    工具输出是紧凑 JSON（不含曲线点）；QA 流和同步 ``/qa/ask`` 都调用这里，
    保证 live / history 使用同一套字段。非法或数据不足的输出返回 ``None``。
    """
    if tool_name != "render_ts_chart":
        return None
    content = getattr(output, "content", None)
    if content is not None:
        output = content
    try:
        payload = json.loads(output) if isinstance(output, str) else dict(output or {})
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict) or not payload.get("ok"):
        return None
    chart = payload.get("chart")
    if not isinstance(chart, dict):
        return None
    query = chart.get("query")
    if not isinstance(query, dict):
        return None
    entity = str(query.get("entity") or "").strip()
    param = str(query.get("param") or "").strip()
    if not entity or not param:
        return None
    cid = str(chart.get("id") or "").strip()
    if not cid:
        return None
    try:
        methods = [str(x) for x in (query.get("methods") or [])]
        run_state = int(query.get("runState") if query.get("runState") is not None else 1)
        max_points = int(query.get("maxPoints") or DEFAULT_MAX_POINTS)
    except (TypeError, ValueError):
        return None
    return {
        "id": cid[:64],
        "kind": "chart",
        "format": "echarts",
        "specVersion": str(chart.get("specVersion") or "1"),
        "title": str(chart.get("title") or "")[:120],
        "entity": entity,
        "param": param,
        "label": str(chart.get("label") or param)[:64],
        "unit": str(chart.get("unit") or "")[:16],
        "runState": run_state,
        "query": {
            "entity": entity,
            "param": param,
            "start": query.get("start"),
            "end": query.get("end"),
            "methods": methods,
            "runState": run_state,
            "maxPoints": max(100, min(max_points, MAX_POINTS_HARD)),
        },
        "window": chart.get("window") or {},
        "dataWindow": chart.get("dataWindow") or {},
        "coarse": bool(chart.get("coarse")),
        "summary": chart.get("summary") or {},
        "rulesNature": chart.get("rulesNature") or "建议",
        "notes": list(chart.get("notes") or []),
        "status": "ready",
    }
