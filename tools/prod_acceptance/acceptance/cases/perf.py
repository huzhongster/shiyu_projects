# -*- coding: utf-8 -*-
"""PERF-001：生产只读接口的小流量基线。"""
from __future__ import annotations

import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from ..context import CaseContext
from ..errors import Blocked
from ..http import TransportError
from ..models import CaseSpec, Outcome

_ALLOWED_PATHS = (
    "/api/v1/overview/kpi",
    "/api/v1/alarm/list",
    "/api/v1/spc/package",
    "/api/v1/supplier/list",
    "/api/v1/iqc/stats",
)
_DEFAULT_ENDPOINTS = (
    {"path": "/api/v1/overview/kpi", "query": {}},
    {"path": "/api/v1/alarm/list", "query": {"page": 1, "page_size": 20}},
    {"path": "/api/v1/spc/package", "query": {"include_series": 0, "days": 14}},
)


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(p * len(ordered)) - 1))
    return round(ordered[idx], 1)


def run(ctx: CaseContext) -> Outcome:
    perf = ctx.config.section("perf")
    if not perf.get("enabled"):
        raise Blocked("perf.enabled=false")
    if ctx.config.target.kind == "production" and not perf.get("allowed_on_production"):
        raise Blocked("生产性能测试未获 perf.allowed_on_production 确认")
    _, token = ctx.any_token()

    raw_endpoints = perf.get("endpoints") or _DEFAULT_ENDPOINTS
    endpoints: list[dict[str, Any]] = []
    for item in raw_endpoints[:5]:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        if path not in _ALLOWED_PATHS:
            ctx.check(
                "性能测试端点白名单",
                False,
                expected="仅允许预审的只读接口",
                actual=path,
                severity=2,
            )
            return ctx.outcome
        query = item.get("query") if isinstance(item.get("query"), dict) else {}
        endpoints.append({"path": path, "query": query})
    if not endpoints:
        raise Blocked("perf.endpoints 为空")

    try:
        levels = sorted({int(x) for x in (perf.get("concurrency") or [1])})
    except (TypeError, ValueError):
        raise Blocked("perf.concurrency 必须是整数数组")
    hard_max = 10 if ctx.config.target.kind == "production" else 20
    max_concurrency = min(int(perf.get("max_concurrency") or hard_max), hard_max)
    levels = [x for x in levels if 1 <= x <= max_concurrency]
    if not levels:
        raise Blocked(f"并发配置为空或超过上限 {max_concurrency}")

    try:
        per_level = int(perf.get("requests_per_level") or 20)
        warmup = int(perf.get("warmup_requests") or 2)
    except (TypeError, ValueError):
        raise Blocked("perf.requests_per_level / warmup_requests 必须是整数")
    per_level = max(1, min(per_level, 100))
    warmup = max(0, min(warmup, 20))
    max_total = int(ctx.config.section("limits").get("max_total_requests") or 500)
    remaining = max_total - ctx.gate.total_requests
    if remaining <= warmup:
        raise Blocked("请求总量预算不足以完成性能基线和预热，请调整 limits.max_total_requests")
    if warmup + per_level * len(levels) > remaining:
        per_level = max(1, (remaining - warmup) // len(levels))
    if warmup + per_level * len(levels) > remaining or per_level < 1:
        raise Blocked("请求总量预算不足以完成性能基线，请调整 limits.max_total_requests")
    raw_error_rate = perf.get("max_error_rate")
    max_error_rate = float(0.01 if raw_error_rate is None else raw_error_rate)
    p95_target = perf.get("p95_target_ms")
    p95_target = float(p95_target) if p95_target is not None else None
    avg_target = perf.get("avg_target_ms")
    avg_target = float(avg_target) if avg_target is not None else None
    tps_target = perf.get("tps_target")
    tps_target = float(tps_target) if tps_target is not None else None
    dataset = str(perf.get("dataset") or "生产只读现有数据")

    def one(index: int) -> tuple[bool, float, int | None]:
        item = endpoints[index % len(endpoints)]
        t0 = time.perf_counter()
        try:
            resp = ctx.http.request("GET", item["path"], query=item["query"] or None, token=token)
            ok = resp.success
            status = resp.status
        except TransportError:
            ok, status = False, None
        return ok, (time.perf_counter() - t0) * 1000.0, status

    for idx in range(warmup):
        ok, _, status = one(idx)
        if not ok:
            ctx.check(
                "性能预热请求",
                False,
                expected="预热成功",
                actual=f"HTTP {status}",
                severity=2,
            )
            return ctx.outcome

    level_results: list[dict[str, Any]] = []
    for level in levels:
        latencies: list[float] = []
        errors = 0
        completed = 0
        aborted = False
        started = time.perf_counter()
        pending = list(range(per_level))
        next_index = 0
        stop = threading.Event()
        cancelled = 0
        with ThreadPoolExecutor(max_workers=level) as pool:
            while next_index < len(pending) and not stop.is_set():
                batch = pending[next_index:next_index + level * 2]
                next_index += len(batch)
                futures = {pool.submit(one, i): i for i in batch}
                for fut in as_completed(futures):
                    ok, ms, _ = fut.result()
                    completed += 1
                    latencies.append(ms)
                    if not ok:
                        errors += 1
                    if completed >= 5:
                        if completed and errors / completed > max_error_rate:
                            stop.set()
                        if p95_target is not None and _pct(latencies, 0.95) > p95_target * 1.5:
                            stop.set()
                    if stop.is_set():
                        for other in futures:
                            if not other.done() and other.cancel():
                                cancelled += 1
        elapsed = max(time.perf_counter() - started, 1e-6)
        avg = round(sum(latencies) / len(latencies), 1) if latencies else None
        p95 = _pct(latencies, 0.95)
        result = {
            "concurrency": level,
            "completed": completed,
            "requested": per_level,
            "cancelled": cancelled,
            "aborted": stop.is_set(),
            "avgMs": avg,
            "p50Ms": _pct(latencies, 0.50),
            "p95Ms": p95,
            "p99Ms": _pct(latencies, 0.99),
            "tps": round(completed / elapsed, 1),
            "errorRate": round(errors / completed, 4) if completed else None,
            "maxErrorRate": max_error_rate,
            "p95TargetMs": p95_target,
        }
        result["avgTargetMs"] = avg_target
        result["tpsTarget"] = tps_target
        result["ok"] = (
            completed > 0
            and not result["aborted"]
            and (result["errorRate"] or 0) <= max_error_rate
            and (avg_target is None or (avg is not None and avg <= avg_target))
            and (tps_target is None or result["tps"] >= tps_target)
            and (p95_target is None or (p95 is not None and p95 <= p95_target))
        )
        level_results.append(result)
        ctx.check(
            f"{level} 并发只读基线",
            bool(result["ok"]),
            expected=(
                f"错误率≤{max_error_rate:.2%}"
                + (f"，P95≤{p95_target}ms" if p95_target is not None else "")
                + (f"，平均≤{avg_target}ms" if avg_target is not None else "")
                + (f"，吞吐≥{tps_target}TPS" if tps_target is not None else "")
            ),
            actual=(
                f"完成 {completed}/{per_level}，错误率={result['errorRate']}，"
                f"P95={p95}ms，TPS={result['tps']}"
            ),
            severity=2,
            category="performance",
        )
        if stop.is_set():
            break

    ctx.outcome.metrics["performance"] = {
        "name": f"{len(endpoints)} 个只读接口组合",
        "dataset": dataset,
        "endpoints": [e["path"] for e in endpoints],
        "levels": level_results,
        "note": "闭环压测，吞吐量受客户端串行/并发方式影响；CPU、内存未采集",
    }
    ctx.outcome.evidence["perf"] = {
        "levels": level_results,
        "warmupRequests": warmup,
        "maxConcurrency": max_concurrency,
    }
    return ctx.outcome


PERF_CASE = CaseSpec(
    id="PERF-001",
    name="生产只读接口响应时间与吞吐基线",
    module="性能",
    l1="基准测试",
    l2="只读接口",
    point="配置并发档位下平均响应时间、P95、TPS、错误率",
    test_content="固定只读请求组合，小流量闭环施压，达到错误率或时延阈值立即熔断",
    section="4.2、6.2",
    profiles=("perf",),
    endpoints=_ALLOWED_PATHS,
    read_only=True,
    max_requests=500,
    category="performance",
    t04_section="6.2",
    standard_requirement="只读接口在批准并发下满足响应时间、吞吐量和错误率阈值",
    priority="中",
    run=run,
)
