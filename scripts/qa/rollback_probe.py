#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""隔离实例探测：AI 故障时确定性 MES 接口是否仍可用。"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any


def _get(base: str, path: str, timeout: float = 20.0) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(base.rstrip("/") + path, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
            return {
                "status": response.status,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                "body": body[:800],
            }
    except urllib.error.HTTPError as exc:
        return {
            "status": exc.code,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "body": exc.read().decode("utf-8", "replace")[:800],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": 0,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "body": f"{type(exc).__name__}: {exc}",
        }


def _post(base: str, path: str, payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
    request = urllib.request.Request(
        base.rstrip("/") + path,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return {
                "status": response.status,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                "body": response.read().decode("utf-8", "replace")[:800],
            }
    except urllib.error.HTTPError as exc:
        return {
            "status": exc.code,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "body": exc.read().decode("utf-8", "replace")[:800],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": 0,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "body": f"{type(exc).__name__}: {exc}",
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8023")
    parser.add_argument("--out", default="log/qa")
    args = parser.parse_args()

    checks = {
        "health": _get(args.base, "/health"),
        "ts_config": _get(args.base, "/api/ts/config"),
        "ts_devices": _get(args.base, "/api/ts/devices"),
        "plan_kpis": _get(args.base, "/api/v1/plan/board?parts=kpis"),
        "chat": _post(args.base, "/chat", {"message": "circuit-probe", "thread_id": "qa-circuit-probe"}),
    }
    deterministic = ("ts_config", "ts_devices", "plan_kpis")
    ok = all(checks[name]["status"] == 200 for name in deterministic)
    report = {
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "base": args.base,
        "ok": ok,
        "ai_failed_or_blocked": checks["chat"]["status"] != 200,
        "checks": checks,
    }
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"rollback-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
