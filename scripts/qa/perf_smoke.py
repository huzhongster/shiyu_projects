#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""本地只读性能基线：1/2/5 并发、短时间、GET，不压生产。

建议对隔离实例运行，并设置 INSPECT_SCHEDULER=0。
"""
from __future__ import annotations

import argparse
import json
import statistics
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

ENDPOINTS = [
    ("health", "/health"),
    ("ts_config", "/api/ts/config"),
    ("ts_devices", "/api/ts/devices"),
    ("dashboard", "/api/v1/dashboard/overview?days=1&bust=0"),
    ("plan_kpis", "/api/v1/plan/board?parts=kpis"),
    ("quality_overview", "/api/v1/quality/overview"),
]


def _request(base: str, path: str, timeout: float = 20.0) -> tuple[int, float, int]:
    started = time.perf_counter()
    request = urllib.request.Request(base.rstrip("/") + path, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            return response.status, (time.perf_counter() - started) * 1000.0, len(body)
    except urllib.error.HTTPError as exc:
        return exc.code, (time.perf_counter() - started) * 1000.0, 0
    except Exception:  # noqa: BLE001
        return 0, (time.perf_counter() - started) * 1000.0, 0


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    pos = max(0.0, min(1.0, q)) * (len(ordered) - 1)
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] * (1.0 - (pos - low)) + ordered[high] * (pos - low)


def _run_round(base: str, concurrency: int, duration: float) -> dict[str, Any]:
    deadline = time.time() + max(1.0, duration)
    lock = threading.Lock()
    stats: dict[str, dict[str, Any]] = {
        name: {"latencies": [], "statuses": defaultdict(int), "bytes": 0}
        for name, _ in ENDPOINTS
    }
    stop = threading.Event()

    def worker(index: int) -> None:
        cursor = index
        while not stop.is_set() and time.time() < deadline:
            name, path = ENDPOINTS[cursor % len(ENDPOINTS)]
            cursor += 1
            status, elapsed, size = _request(base, path)
            with lock:
                bucket = stats[name]
                bucket["latencies"].append(elapsed)
                bucket["statuses"][status] += 1
                bucket["bytes"] += size

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(concurrency)]
    for thread in threads:
        thread.start()
    while time.time() < deadline:
        time.sleep(0.2)
    stop.set()
    for thread in threads:
        thread.join(timeout=5)

    rows = []
    all_latencies: list[float] = []
    total = errors = 0
    for name, _ in ENDPOINTS:
        bucket = stats[name]
        latencies = list(bucket["latencies"])
        all_latencies.extend(latencies)
        statuses = dict(bucket["statuses"])
        count = len(latencies)
        errs = sum(value for code, value in statuses.items() if code == 0 or code >= 500)
        total += count
        errors += errs
        rows.append(
            {
                "endpoint": name,
                "requests": count,
                "errors": errs,
                "statuses": statuses,
                "p50_ms": round(_percentile(latencies, 0.50) or 0.0, 1),
                "p95_ms": round(_percentile(latencies, 0.95) or 0.0, 1),
                "p99_ms": round(_percentile(latencies, 0.99) or 0.0, 1),
                "bytes": bucket["bytes"],
            }
        )
    return {
        "concurrency": concurrency,
        "duration_s": duration,
        "requests": total,
        "errors": errors,
        "error_rate": round(errors / total, 6) if total else None,
        "p50_ms": round(_percentile(all_latencies, 0.50) or 0.0, 1),
        "p95_ms": round(_percentile(all_latencies, 0.95) or 0.0, 1),
        "p99_ms": round(_percentile(all_latencies, 0.99) or 0.0, 1),
        "endpoints": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8023")
    parser.add_argument("--concurrency", default="1,2,5")
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--out", default="log/qa")
    args = parser.parse_args()

    levels = [int(item.strip()) for item in args.concurrency.split(",") if item.strip()]
    # 预热一次，避免把首调缓存/建连算进 p95。
    for _, path in ENDPOINTS:
        _request(args.base, path, timeout=60)

    rounds = [_run_round(args.base, level, args.duration) for level in levels]
    report = {
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "base": args.base,
        "endpoints": [name for name, _ in ENDPOINTS],
        "rounds": rounds,
        "ok": all((row["error_rate"] or 0) < 0.01 and (row["p95_ms"] or 0) <= 2000 for row in rounds),
    }
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"perf-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
