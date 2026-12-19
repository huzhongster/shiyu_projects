#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/benchmark_response_time.py —— 3.1 基准测试（响应时间）实测脚本。

测量三组对象
------------
1. **核心只读 API**（默认每接口预热 2 次后顺序请求 30 次）
   记录 min / 平均 / P50 / P95 / P99 / max、HTTP 状态、成功次数。
2. **AI 生成 / 全量计算类接口**（默认各测 3 次）
   ``POST /api/v1/inspect/run-all``、``POST /api/v1/qa/ask``、``POST /api/v1/qa/stream``。
   问答类耗时取决于外部大模型，按「AI 生成类接口」专项口径单独统计；SSE 额外记录
   首帧耗时、首 token 耗时与总耗时。
3. **模板遗留路径核对**
   ``GET /api/v1/supplier/overview``、``GET /api/v1/ts/summary`` 在当前路由表不存在，
   单独记录状态码与耗时，避免与真实核心接口混算。

判定口径（写入报告）
--------------------
* 核心只读 API 平均响应时间：关键 < 500 ms / 全部 < 1000 ms。
* AI 生成类接口单列：问答同步 / 全量巡检不超过前端超时阈值（90 s），
  SSE 首帧 < 3 s 且总耗时不超过前端流式超时（180 s）。
* 所有阈值仅为本次基准测试登记口径，最终以项目负责人确认为准。

用法
----
    /root/anaconda3/envs/shiyu/bin/python tools/benchmark_response_time.py \\
        --base http://127.0.0.1:8012 --rounds 30 --ai-rounds 3 \\
        --out data/log/benchmark/api_response.json

令牌来源：优先环境变量 ``JAC_TEST_TOKEN``，否则复用 ``tests/conftest.py::auth_token_for``
自动登录/注册测试账号 ``jac_test_user``。脚本不修改库表，问答测量结束后会清理本次
新建的会话（DELETE /api/v1/conversations/{id}?hard=1）。
"""
from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_BASE = os.environ.get("JAC_TEST_BASE", "http://127.0.0.1:8012")

#: 核心只读 API：均为页面上实际调用的 GET 接口（2026-12-17 路由表核对）
CORE_ENDPOINTS: list[tuple[str, str]] = [
    ("GET", "/health"),
    ("GET", "/api/v1/overview/kpi"),
    ("GET", "/api/v1/spc/package?include_series=0"),
    ("GET", "/api/v1/alarm/list"),
    ("GET", "/api/v1/supplier/profile"),
    ("GET", "/api/v1/supplier/t1/summary"),
    ("GET", "/api/v1/supplier/alerts"),
    ("GET", "/api/v1/tightening/filters"),
    ("GET", "/api/v1/tightening/spc"),
    ("GET", "/api/v1/tightening/stats"),
    ("GET", "/api/v1/equipment/health"),
    ("GET", "/api/v1/equipment/pdm/overview"),
    ("GET", "/api/v1/ts/sources"),
    ("GET", "/api/v1/ts/points"),
    ("GET", "/api/v1/trace/package"),
    ("GET", "/api/v1/rectify/list"),
    ("GET", "/api/v1/inspect/overview"),
    ("GET", "/api/v1/inspect/plans"),
    ("GET", "/api/v1/inspect/runs?page_size=5"),
    ("GET", "/api/v1/inspect/alarms?page_size=5"),
    ("GET", "/api/v1/knowledge/package"),
    ("GET", "/api/v1/fmea/list"),
    ("GET", "/api/v1/qa/suggestions"),
    ("GET", "/api/v1/qa/health"),
    ("GET", "/api/v1/conversations?page_size=20"),
]

#: 报告模板遗留、当前路由表不存在的路径（记录真实状态，不参与平均值）
LEGACY_PATHS: list[tuple[str, str]] = [
    ("GET", "/api/v1/supplier/overview"),
    ("GET", "/api/v1/ts/summary"),
]

#: AI / 全量计算类接口专项口径
AI_THRESHOLDS_MS = {
    "inspect_run_all": {"total_ms": 90_000, "note": "前端 run-all 超时 90s"},
    "qa_ask": {"total_ms": 90_000, "note": "前端 qa/ask 超时 90s"},
    "qa_stream": {"first_frame_ms": 3_000, "total_ms": 180_000, "note": "前端流式总超时 180s"},
}
QA_QUESTION = "面漆排风机 EAU102 的轴承温度近期有什么变化？请简要说明。"


# ============================================================
# 统计与网络
# ============================================================
def percentile(values: list[float], p: float) -> float:
    """线性插值分位数（p ∈ [0,1]）；空列表返回 0。"""
    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    rank = (len(xs) - 1) * p
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return xs[int(rank)]
    return xs[lo] + (xs[hi] - xs[lo]) * (rank - lo)


def summarize(samples: list[float]) -> dict[str, float]:
    if not samples:
        return {
            "count": 0, "min": 0.0, "avg": 0.0, "p50": 0.0,
            "p95": 0.0, "p99": 0.0, "max": 0.0,
        }
    return {
        "count": len(samples),
        "min": round(min(samples), 1),
        "avg": round(statistics.fmean(samples), 1),
        "p50": round(percentile(samples, 0.50), 1),
        "p95": round(percentile(samples, 0.95), 1),
        "p99": round(percentile(samples, 0.99), 1),
        "max": round(max(samples), 1),
    }


def resolve_token(base: str) -> str:
    from tools._bench_auth import resolve_bench_token  # noqa: PLC0415

    return resolve_bench_token(base)


def request_once(
    base: str,
    method: str,
    path: str,
    *,
    token: str = "",
    body: Any = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """发一次请求并读取完整响应体，返回耗时（ms）与状态/校验信息。"""
    url = base.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    t0 = time.perf_counter()
    status = 0
    payload: Any = None
    raw = b""
    error = ""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            raw = resp.read()
    except urllib.error.HTTPError as e:
        status = e.code
        raw = e.read()
    except Exception as e:  # noqa: BLE001
        error = f"{type(e).__name__}: {e}"
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    try:
        payload = json.loads(raw.decode("utf-8", "replace")) if raw else None
    except Exception:  # noqa: BLE001
        payload = None
    ok = status == 200
    if path != "/health" and isinstance(payload, dict):
        ok = ok and payload.get("code") == 0
        err = payload.get("error")
        if not ok and isinstance(err, dict):
            error = error or f"{payload.get('code')} {err.get('symbol')}: {payload.get('message')}"
    elif path == "/health":
        ok = ok and isinstance(payload, dict) and payload.get("status") == "ok"
    return {
        "status": status,
        "ms": round(elapsed_ms, 1),
        "ok": bool(ok),
        "bytes": len(raw),
        "error": error,
    }


def stream_once(
    base: str,
    path: str,
    *,
    token: str,
    body: dict[str, Any],
    timeout: float = 200.0,
) -> dict[str, Any]:
    """POST SSE 端点，逐行读取直到 EOF；记录首帧、首 token 与总耗时。"""
    url = base.rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {
        "Accept": "text/event-stream",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    t0 = time.perf_counter()
    first_frame_ms: float | None = None
    first_token_ms: float | None = None
    frames = 0
    types: list[str] = []
    thread_id = ""
    done_seen = False
    error = ""
    status = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            while True:
                line = resp.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").strip()
                if not text.startswith("data:"):
                    continue
                if first_frame_ms is None:
                    first_frame_ms = (time.perf_counter() - t0) * 1000.0
                raw = text[len("data:"):].strip()
                try:
                    obj = json.loads(raw)
                except Exception:  # noqa: BLE001
                    continue
                if not isinstance(obj, dict):
                    continue
                frames += 1
                typ = str(obj.get("type") or "")
                if typ:
                    types.append(typ)
                if typ == "start" and not thread_id:
                    thread_id = str(obj.get("thread_id") or "")
                if typ in ("token", "message") and first_token_ms is None:
                    first_token_ms = (time.perf_counter() - t0) * 1000.0
                if typ == "done":
                    done_seen = True
                    if not thread_id:
                        thread_id = str(obj.get("thread_id") or "")
    except urllib.error.HTTPError as e:
        status = e.code
        error = f"HTTP {e.code}: {e.read()[:200].decode('utf-8', 'replace')}"
    except Exception as e:  # noqa: BLE001
        error = f"{type(e).__name__}: {e}"
    total_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "status": status,
        "ok": status == 200 and frames > 0 and done_seen and not error,
        "ms": round(total_ms, 1),
        "first_frame_ms": round(first_frame_ms, 1) if first_frame_ms is not None else None,
        "first_token_ms": round(first_token_ms, 1) if first_token_ms is not None else None,
        "frames": frames,
        "done": done_seen,
        "types_sample": sorted(set(types))[:10],
        "thread_id": thread_id,
        "error": error,
    }


# ============================================================
# 会话清理（问答类接口会写归档库）
# ============================================================
def list_conversation_ids(base: str, token: str) -> set[str]:
    r = request_once(base, "GET", "/api/v1/conversations?page_size=200", token=token, timeout=20.0)
    if not r["ok"]:
        return set()
    # request_once 不返回 payload，这里单独再取一次（清理尽力而为，失败不影响计时）
    req = urllib.request.Request(
        base.rstrip("/") + "/api/v1/conversations?page_size=200",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
        rows = (payload.get("data") or {}).get("items") or []
        return {str(x.get("threadId")) for x in rows if isinstance(x, dict) and x.get("threadId")}
    except Exception:  # noqa: BLE001
        return set()


def cleanup_conversations(base: str, token: str, before: set[str], extra: set[str]) -> list[str]:
    removed: list[str] = []
    after = list_conversation_ids(base, token) | set(extra)
    for tid in sorted((after - before)):
        if not tid:
            continue
        path = "/api/v1/conversations/" + urllib.parse.quote(tid, safe="") + "?hard=1"
        r = request_once(base, "DELETE", path, token=token, timeout=20.0)
        if r["ok"]:
            removed.append(tid)
    return removed


# ============================================================
# 主流程
# ============================================================
def bench_core(base: str, token: str, rounds: int) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for method, path in CORE_ENDPOINTS:
        # 预热 2 次（绕过冷连接/首次计算缓存），同时记录首调冷耗时
        cold = request_once(base, method, path, token=token, timeout=60.0)
        for _ in range(1):
            request_once(base, method, path, token=token, timeout=60.0)
        samples: list[float] = []
        statuses: dict[int, int] = {}
        ok_count = 0
        errors: list[str] = []
        for _ in range(max(1, rounds)):
            r = request_once(base, method, path, token=token, timeout=60.0)
            samples.append(r["ms"])
            statuses[r["status"]] = statuses.get(r["status"], 0) + 1
            if r["ok"]:
                ok_count += 1
            elif r["error"] and len(errors) < 3:
                errors.append(r["error"])
        st = summarize(samples)
        entry = {
            "method": method,
            "path": path,
            "rounds": max(1, rounds),
            "cold_ms": cold["ms"],
            "cold_status": cold["status"],
            "ok": ok_count,
            "statuses": statuses,
            "stats": st,
            "errors": errors,
        }
        results.append(entry)
        print(
            f"  {method:4s} {path:48s} n={entry['rounds']:2d} "
            f"avg={st['avg']:7.1f} p95={st['p95']:7.1f} p99={st['p99']:7.1f} "
            f"ok={ok_count}/{entry['rounds']} cold={cold['ms']:.1f}"
        )
    return results


def bench_legacy(base: str, token: str, rounds: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for method, path in LEGACY_PATHS:
        samples: list[float] = []
        statuses: dict[int, int] = {}
        errors: list[str] = []
        for _ in range(max(1, min(rounds, 5))):
            r = request_once(base, method, path, token=token, timeout=30.0)
            samples.append(r["ms"])
            statuses[r["status"]] = statuses.get(r["status"], 0) + 1
            if r["error"] and len(errors) < 3:
                errors.append(r["error"])
        out.append({
            "method": method,
            "path": path,
            "rounds": len(samples),
            "statuses": statuses,
            "stats": summarize(samples),
            "errors": errors,
        })
        print(f"  [legacy] {method} {path} -> statuses={statuses} avg={out[-1]['stats']['avg']}ms errors={errors[:1]}")
    return out


def bench_ai(base: str, token: str, rounds: int) -> dict[str, Any]:
    out: dict[str, Any] = {}

    # 1) inspect/run-all
    samples: list[float] = []
    ok_count = 0
    errors: list[str] = []
    for i in range(max(1, rounds)):
        r = request_once(base, "POST", "/api/v1/inspect/run-all", token=token, timeout=180.0)
        samples.append(r["ms"])
        ok_count += int(r["ok"])
        if not r["ok"] and r["error"] and len(errors) < 3:
            errors.append(r["error"])
        print(f"  [AI] POST /api/v1/inspect/run-all #{i + 1}: {r['ms']:.1f}ms ok={r['ok']} status={r['status']}")
    out["inspect_run_all"] = {
        "method": "POST",
        "path": "/api/v1/inspect/run-all",
        "rounds": max(1, rounds),
        "ok": ok_count,
        "stats": summarize(samples),
        "threshold_ms": AI_THRESHOLDS_MS["inspect_run_all"],
        "errors": errors,
    }

    # 2) qa/ask
    samples = []
    ok_count = 0
    errors = []
    thread_ids: set[str] = set()
    for i in range(max(1, rounds)):
        body = {"question": QA_QUESTION}
        req_path = "/api/v1/qa/ask"
        # 用 request_once 拿不到 payload/threadId；这里手写一次以记录 threadId 便于清理
        url = base.rstrip("/") + req_path
        req = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
            method="POST",
        )
        t0 = time.perf_counter()
        status = 0
        payload: Any = None
        err_text = ""
        try:
            with urllib.request.urlopen(req, timeout=180.0) as resp:
                status = resp.status
                payload = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            status = e.code
            raw = e.read()[:300].decode("utf-8", "replace")
            err_text = f"HTTP {e.code}: {raw}"
        except Exception as e:  # noqa: BLE001
            err_text = f"{type(e).__name__}: {e}"
        ms = (time.perf_counter() - t0) * 1000.0
        ok = status == 200 and isinstance(payload, dict) and payload.get("code") == 0
        answer = ""
        engine = ""
        if ok:
            data = payload.get("data") or {}
            answer = str(data.get("answer") or "")
            engine = str(data.get("engine") or "")
            tid = str(data.get("threadId") or "")
            if tid:
                thread_ids.add(tid)
            if not answer:
                ok = False
                err_text = err_text or "answer 为空"
        else:
            if isinstance(payload, dict):
                msg = payload.get("message") or (payload.get("error") or {}).get("message") or ""
                err_text = err_text or f"{payload.get('code')}: {msg}"
        samples.append(ms)
        ok_count += int(ok)
        if not ok and err_text and len(errors) < 3:
            errors.append(err_text)
        print(
            f"  [AI] POST /api/v1/qa/ask #{i + 1}: {ms:.1f}ms ok={ok} "
            f"engine={engine or '-'} answer_chars={len(answer)}"
        )
    out["qa_ask"] = {
        "method": "POST",
        "path": "/api/v1/qa/ask",
        "rounds": max(1, rounds),
        "ok": ok_count,
        "stats": summarize(samples),
        "threshold_ms": AI_THRESHOLDS_MS["qa_ask"],
        "errors": errors,
        "thread_ids": sorted(thread_ids),
    }

    # 3) qa/stream
    samples = []
    first_frames: list[float] = []
    first_tokens: list[float] = []
    ok_count = 0
    errors = []
    frames_list: list[int] = []
    for i in range(max(1, rounds)):
        r = stream_once(
            base,
            "/api/v1/qa/stream",
            token=token,
            body={"question": QA_QUESTION},
            timeout=200.0,
        )
        samples.append(r["ms"])
        if r["first_frame_ms"] is not None:
            first_frames.append(r["first_frame_ms"])
        if r["first_token_ms"] is not None:
            first_tokens.append(r["first_token_ms"])
        frames_list.append(r["frames"])
        ok_count += int(r["ok"])
        if r["thread_id"]:
            thread_ids.add(r["thread_id"])
        if not r["ok"] and r["error"] and len(errors) < 3:
            errors.append(r["error"])
        print(
            f"  [AI] POST /api/v1/qa/stream #{i + 1}: {r['ms']:.1f}ms "
            f"first_frame={r['first_frame_ms']}ms first_token={r['first_token_ms']}ms "
            f"frames={r['frames']} done={r['done']} ok={r['ok']}"
        )
    out["qa_stream"] = {
        "method": "POST",
        "path": "/api/v1/qa/stream",
        "rounds": max(1, rounds),
        "ok": ok_count,
        "stats": summarize(samples),
        "first_frame_stats": summarize(first_frames),
        "first_token_stats": summarize(first_tokens),
        "frames": frames_list,
        "threshold_ms": AI_THRESHOLDS_MS["qa_stream"],
        "errors": errors,
        "thread_ids": sorted(thread_ids),
    }
    out["_thread_ids"] = sorted(thread_ids)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="3.1 基准测试（响应时间）")
    ap.add_argument("--base", default=DEFAULT_BASE, help="后端地址，默认 http://127.0.0.1:8012")
    ap.add_argument("--rounds", type=int, default=30, help="核心只读 API 每接口请求次数（默认 30）")
    ap.add_argument("--ai-rounds", type=int, default=3, help="AI/全量接口测量次数（默认 3）")
    ap.add_argument("--out", default=str(ROOT / "data" / "log" / "benchmark" / "api_response.json"))
    ap.add_argument("--skip-core", action="store_true")
    ap.add_argument("--skip-ai", action="store_true")
    args = ap.parse_args()

    base = args.base.rstrip("/")
    token = resolve_token(base)
    if not token:
        print("无法获取测试令牌（检查 /api/v1/auth/* 与 jac_user/jac_captcha 表）", file=sys.stderr)
        return 2

    started_at = datetime.now().isoformat(timespec="seconds")
    print(f"API 响应时间基准测试 | base={base} rounds={args.rounds} ai_rounds={args.ai_rounds}")

    report: dict[str, Any] = {
        "started_at": started_at,
        "base": base,
        "env": {"rounds": args.rounds, "ai_rounds": args.ai_rounds},
        "core_read_api": [],
        "legacy_paths": [],
        "ai": {},
    }

    if not args.skip_core:
        print("\n[1/3] 核心只读 API")
        report["core_read_api"] = bench_core(base, token, args.rounds)
        print("\n[2/3] 模板遗留路径核对")
        report["legacy_paths"] = bench_legacy(base, token, args.rounds)

    if not args.skip_ai:
        print("\n[3/3] AI 生成 / 全量计算类接口")
        before = list_conversation_ids(base, token)
        ai = bench_ai(base, token, args.ai_rounds)
        thread_ids = set(ai.pop("_thread_ids", []))
        removed = cleanup_conversations(base, token, before, thread_ids)
        ai["cleanup"] = {"new_thread_ids": sorted(thread_ids), "removed": removed}
        report["ai"] = ai

    # 汇总：核心只读 API 的总体平均与达标情况
    core = report["core_read_api"]
    all_core_samples: list[float] = []
    # 重新从统计结果无法还原原始样本；直接在 bench_core 里已经算过 per-endpoint，
    # 这里用每接口 avg 按轮次加权近似总体平均（每接口轮次相同，即等权平均）。
    avgs = [x["stats"]["avg"] for x in core if x["rounds"] and x["ok"] == x["rounds"]]
    if avgs:
        report["summary"] = {
            "core_endpoints": len(core),
            "core_all_ok": all(x["ok"] == x["rounds"] for x in core),
            "core_avg_ms": round(statistics.fmean(avgs), 1),
            "core_max_avg_ms": round(max(avgs), 1),
            "core_under_500ms": sum(1 for a in avgs if a < 500.0),
            "core_under_1000ms": sum(1 for a in avgs if a < 1000.0),
        }
    report["finished_at"] = datetime.now().isoformat(timespec="seconds")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n原始结果已写入: {out_path}")
    if report.get("summary"):
        s = report["summary"]
        print(
            f"核心只读 API: {s['core_endpoints']} 个，平均={s['core_avg_ms']}ms，"
            f"单接口最大均值={s['core_max_avg_ms']}ms，<500ms={s['core_under_500ms']}/{len(avgs)}，"
            f"<1000ms={s['core_under_1000ms']}/{len(avgs)}，全部成功={s['core_all_ok']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
