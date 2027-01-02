#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/benchmark_concurrency.py —— 3.2 并发性能测试实测脚本。

压测口径
--------
* 工作负载：12 个核心只读 GET API 组成的真实页面链路混合负载，每个虚拟用户按
  轮询顺序连续请求（无思考时间），衡量单实例后端在并发下的承载能力。
* 梯度：预热(5 并发 5s) → 单用户基线(1 并发) → 10 / 25 / 50 / 100 并发；
  每档默认 30s（可用 ``--duration`` 调整），记录吞吐 RPS、平均/P50/P95/P99、
  错误率、逐接口延迟，以及每秒系统 CPU / 内存 / 服务进程 RSS/线程数采样。
* 关键功能响应退化：与单用户基线比较 avg / P95 倍数（检查标准：不超过 2 倍）。
* 资源预警：系统 CPU 峰值 < 80%、系统内存使用率峰值 < 90%（同时单列服务进程 RSS）。
* 长尾场景：可选并发 N 个 ``POST /api/v1/qa/ask``（默认 N=5），验证大模型链路在
  并发下的成功/降级/超时情况；结束后清理本次新建会话。

用法
----
    /root/anaconda3/envs/shiyu/bin/python tools/benchmark_concurrency.py \\
        --base http://127.0.0.1:8012 --users 10,25,50,100 --duration 30 \\
        --qa-users 5 --out data/log/benchmark/concurrency.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_BASE = os.environ.get("JAC_TEST_BASE", "http://127.0.0.1:8012")

#: 模拟真实页面首屏/切换的只读 API 组合（与 3.1 基准测试同一批接口）
ENDPOINTS: list[str] = [
    "/api/v1/overview/kpi",
    "/api/v1/alarm/list",
    "/api/v1/spc/package?include_series=0",
    "/api/v1/supplier/profile",
    "/api/v1/tightening/spc",
    "/api/v1/ts/sources",
    "/api/v1/equipment/health",
    "/api/v1/trace/package",
    "/api/v1/rectify/list",
    "/api/v1/inspect/overview",
    "/api/v1/knowledge/package",
    "/api/v1/qa/suggestions",
]
QA_QUESTION = "面漆排风机 EAU102 的轴承温度近期有什么变化？请简要说明。"
CLK_TCK = os.sysconf("SC_CLK_TCK")


# ============================================================
# 基础工具
# ============================================================
def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    rank = (len(xs) - 1) * p
    lo = int(rank)
    hi = min(lo + 1, len(xs) - 1)
    if lo == hi:
        return xs[lo]
    return xs[lo] + (xs[hi] - xs[lo]) * (rank - lo)


def stat(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "min": 0.0, "avg": 0.0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    return {
        "count": len(values),
        "min": round(min(values), 1),
        "avg": round(statistics.fmean(values), 1),
        "p50": round(percentile(values, 0.50), 1),
        "p95": round(percentile(values, 0.95), 1),
        "p99": round(percentile(values, 0.99), 1),
        "max": round(max(values), 1),
    }


def find_listener_pid(port: int) -> int | None:
    try:
        out = subprocess.check_output(["ss", "-ltnp"], text=True, stderr=subprocess.DEVNULL, timeout=5)
    except Exception:  # noqa: BLE001
        return None
    for line in out.splitlines():
        if f":{port} " in line and "pid=" in line:
            m = re.search(r"pid=(\d+)", line)
            if m:
                return int(m.group(1))
    return None


# ============================================================
# 资源采样（/proc，无需 psutil）
# ============================================================
def read_cpu_jiffies() -> tuple[int, int]:
    line = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0]
    parts = line.split()[1:]
    vals = [int(x) for x in parts]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    total = sum(vals)
    return total, idle


def read_proc_cpu(pid: int) -> tuple[int, int]:
    """返回进程 utime+stime jiffies 与线程数；进程消失返回 (-1, 0)。"""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        # comm 可能含空格/括号，取最后一个 ')' 之后的字段
        rest = raw[raw.rfind(")") + 2:].split()
        utime = int(rest[11])
        stime = int(rest[12])
        threads = int(rest[17])
        return utime + stime, threads
    except Exception:  # noqa: BLE001
        return -1, 0


def read_rss_mb(pid: int) -> float:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def read_mem() -> tuple[float, float]:
    vals: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition(":")
            vals[k.strip()] = int(v.split()[0])
        total = vals.get("MemTotal", 0)
        avail = vals.get("MemAvailable", 0)
        used_pct = 100.0 * (total - avail) / total if total else 0.0
        return round(used_pct, 1), round(total / 1024.0 / 1024.0, 1)
    except Exception:  # noqa: BLE001
        return 0.0, 0.0


class ResourceSampler:
    """后台按固定间隔采样系统 CPU/内存与服务进程资源。"""

    def __init__(self, pid: int | None, interval: float = 0.5) -> None:
        self.pid = pid
        self.interval = interval
        self.samples: list[dict[str, Any]] = []
        self._task: asyncio.Task | None = None
        self._stop = False
        self.cpu_count = os.cpu_count() or 1

    def _snapshot(self) -> dict[str, Any]:
        total, idle = read_cpu_jiffies()
        proc_jiffies, threads = read_proc_cpu(self.pid) if self.pid else (0, 0)
        mem_pct, mem_total = read_mem()
        return {
            "ts": time.time(),
            "cpu_total": total,
            "cpu_idle": idle,
            "proc_jiffies": proc_jiffies,
            "threads": threads,
            "rss_mb": read_rss_mb(self.pid) if self.pid else 0.0,
            "mem_pct": mem_pct,
            "mem_total_gb": mem_total,
        }

    async def _run(self) -> None:
        prev = self._snapshot()
        self.samples.append({**prev, "sys_cpu_pct": 0.0, "proc_cpu_pct": 0.0})
        while not self._stop:
            await asyncio.sleep(self.interval)
            cur = self._snapshot()
            dt = max(cur["ts"] - prev["ts"], 0.001)
            d_total = max(cur["cpu_total"] - prev["cpu_total"], 1)
            d_idle = cur["cpu_idle"] - prev["cpu_idle"]
            sys_cpu = max(0.0, 100.0 * (d_total - d_idle) / d_total)
            d_proc = cur["proc_jiffies"] - prev["proc_jiffies"]
            proc_cpu = max(0.0, 100.0 * (d_proc / CLK_TCK) / dt) if d_proc >= 0 else 0.0
            self.samples.append({
                **cur,
                "sys_cpu_pct": round(sys_cpu, 1),
                "proc_cpu_pct": round(proc_cpu, 1),
                "proc_cpu_total_pct": round(proc_cpu / self.cpu_count, 1),
            })
            prev = cur

    def start(self) -> None:
        self._stop = False
        self.samples = []
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stop = True
        if self._task:
            try:
                await self._task
            except Exception:  # noqa: BLE001
                pass
            self._task = None

    def summary(self) -> dict[str, Any]:
        rows = self.samples[1:] if len(self.samples) > 1 else self.samples
        if not rows:
            return {}
        return {
            "samples": len(rows),
            "sys_cpu_avg": round(statistics.fmean(x["sys_cpu_pct"] for x in rows), 1),
            "sys_cpu_peak": round(max(x["sys_cpu_pct"] for x in rows), 1),
            "proc_cpu_avg_top": round(statistics.fmean(x["proc_cpu_pct"] for x in rows), 1),
            "proc_cpu_peak_top": round(max(x["proc_cpu_pct"] for x in rows), 1),
            "proc_cpu_peak_total": round(max(x.get("proc_cpu_total_pct", 0.0) for x in rows), 1),
            "mem_used_pct_avg": round(statistics.fmean(x["mem_pct"] for x in rows), 1),
            "mem_used_pct_peak": round(max(x["mem_pct"] for x in rows), 1),
            "rss_mb_avg": round(statistics.fmean(x["rss_mb"] for x in rows), 1),
            "rss_mb_peak": round(max(x["rss_mb"] for x in rows), 1),
            "threads_peak": max(x["threads"] for x in rows),
            "mem_total_gb": rows[-1]["mem_total_gb"],
            "cpu_count": os.cpu_count() or 1,
        }


# ============================================================
# HTTP 压测
# ============================================================
async def stage_load(
    base: str,
    token: str,
    users: int,
    duration_s: float,
    pid: int | None,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    limits = httpx.Limits(max_connections=max(users + 10, 20), max_keepalive_connections=max(users, 10))
    timeout = httpx.Timeout(60.0)
    results: list[tuple[str, float, bool, str]] = []
    sampler = ResourceSampler(pid, interval=0.5)

    async with httpx.AsyncClient(limits=limits, timeout=timeout, headers=headers) as client:
        # 预热少量请求，防止把首次连接/缓存抖动算入正式档位
        for path in ENDPOINTS[:4]:
            try:
                await client.get(base + path)
            except Exception:  # noqa: BLE001
                pass

        async def worker(uid: int) -> None:
            idx = uid % len(ENDPOINTS)
            while time.perf_counter() < deadline:
                path = ENDPOINTS[idx]
                idx = (idx + 1) % len(ENDPOINTS)
                t0 = time.perf_counter()
                status = 0
                err = ""
                ok = False
                try:
                    r = await client.get(base + path)
                    status = r.status_code
                    ms = (time.perf_counter() - t0) * 1000.0
                    if status == 200:
                        try:
                            payload = r.json()
                            ok = isinstance(payload, dict) and payload.get("code") == 0
                            if not ok:
                                err = f"code={payload.get('code') if isinstance(payload, dict) else 'non-dict'}"
                        except Exception as e:  # noqa: BLE001
                            err = f"json: {type(e).__name__}"
                    else:
                        err = f"HTTP {status}"
                except Exception as e:  # noqa: BLE001
                    ms = (time.perf_counter() - t0) * 1000.0
                    err = f"{type(e).__name__}: {str(e)[:120]}"
                results.append((path, ms, ok, err))

        deadline = time.perf_counter() + duration_s
        started = time.time()
        sampler.start()
        t_stage = time.perf_counter()
        tasks = [asyncio.create_task(worker(i)) for i in range(users)]
        # 轻微错峰（0~10ms），避免同一微秒全部发出
        for i, task in enumerate(tasks):
            if i % 10 == 0:
                await asyncio.sleep(0.001)
        await asyncio.gather(*tasks)
        elapsed = time.perf_counter() - t_stage
        await sampler.stop()

    ok_rows = [r for r in results if r[2]]
    err_rows = [r for r in results if not r[2]]
    lat_all = [r[1] for r in results]
    per_endpoint: dict[str, Any] = {}
    for path in ENDPOINTS:
        rows = [r for r in results if r[0] == path]
        if not rows:
            continue
        per_endpoint[path] = {
            "count": len(rows),
            "errors": sum(1 for r in rows if not r[2]),
            "latency_ms": stat([r[1] for r in rows if r[2]] or [r[1] for r in rows]),
        }
    err_samples = {}
    for r in err_rows[:200]:
        key = r[3][:80]
        err_samples[key] = err_samples.get(key, 0) + 1

    return {
        "users": users,
        "duration_s": round(elapsed, 2),
        "started_at": datetime.fromtimestamp(started).isoformat(timespec="seconds"),
        "requests": len(results),
        "ok": len(ok_rows),
        "errors": len(err_rows),
        "error_rate_pct": round(100.0 * len(err_rows) / len(results), 3) if results else 0.0,
        "rps": round(len(results) / elapsed, 1) if elapsed > 0 else 0.0,
        "latency_ms": stat(lat_all),
        "latency_ok_ms": stat([r[1] for r in ok_rows]),
        "per_endpoint": per_endpoint,
        "error_samples": err_samples,
        "resources": sampler.summary(),
    }


async def qa_concurrency(
    base: str,
    token: str,
    users: int,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "Content-Type": "application/json"}
    results: list[dict[str, Any]] = []
    threads: set[str] = set()

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s), headers=headers) as client:
        async def one(i: int) -> None:
            t0 = time.perf_counter()
            rec: dict[str, Any] = {"i": i, "ok": False, "engine": "", "answer_chars": 0, "thread_id": ""}
            try:
                r = await client.post(base + "/api/v1/qa/ask", json={"question": QA_QUESTION})
                rec["status"] = r.status_code
                rec["ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
                payload = r.json()
                data = payload.get("data") if isinstance(payload, dict) else None
                if r.status_code == 200 and isinstance(payload, dict) and payload.get("code") == 0 and isinstance(data, dict):
                    rec["engine"] = str(data.get("engine") or "")
                    rec["answer_chars"] = len(str(data.get("answer") or ""))
                    rec["thread_id"] = str(data.get("threadId") or "")
                    rec["ok"] = rec["answer_chars"] > 0
                else:
                    rec["error"] = f"code={payload.get('code') if isinstance(payload, dict) else None} msg={payload.get('message') if isinstance(payload, dict) else ''}"
            except Exception as e:  # noqa: BLE001
                rec["ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
                rec["error"] = f"{type(e).__name__}: {str(e)[:160]}"
            if rec.get("thread_id"):
                threads.add(rec["thread_id"])
            results.append(rec)

        started = time.time()
        await asyncio.gather(*[one(i) for i in range(users)])
        elapsed = (time.time() - started) * 1000.0

    ok_rows = [r for r in results if r.get("ok")]
    return {
        "users": users,
        "duration_ms": round(elapsed, 1),
        "ok": len(ok_rows),
        "errors": len(results) - len(ok_rows),
        "error_rate_pct": round(100.0 * (len(results) - len(ok_rows)) / len(results), 2) if results else 0.0,
        "latency_ms": stat([r.get("ms", 0.0) for r in results]),
        "engines": {e: sum(1 for r in ok_rows if r.get("engine") == e) for e in sorted({r.get("engine", "") for r in ok_rows})},
        "details": results,
        "thread_ids": sorted(threads),
    }


# ============================================================
# 会话清理
# ============================================================
async def cleanup_threads(base: str, token: str, before: set[str], extra: set[str]) -> list[str]:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    removed: list[str] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), headers=headers) as client:
        try:
            r = await client.get(base + "/api/v1/conversations?page_size=200")
            payload = r.json()
            rows = (payload.get("data") or {}).get("items") or []
            after = {str(x.get("threadId")) for x in rows if isinstance(x, dict) and x.get("threadId")}
        except Exception:  # noqa: BLE001
            after = set()
        for tid in sorted((after | extra) - before):
            if not tid:
                continue
            try:
                d = await client.delete(base + "/api/v1/conversations/" + urllib.parse.quote(tid, safe="") + "?hard=1")
                if d.status_code == 200:
                    removed.append(tid)
            except Exception:  # noqa: BLE001
                pass
    return removed


# ============================================================
# 主流程
# ============================================================
async def main_async(args: argparse.Namespace) -> int:
    from tools._bench_auth import resolve_bench_token  # noqa: PLC0415

    base = args.base.rstrip("/")
    token = resolve_bench_token(base)
    if not token:
        print("无法获取测试令牌", file=sys.stderr)
        return 2
    port = urllib.parse.urlparse(base).port or 80
    pid = args.pid or find_listener_pid(port)
    cpu_count = os.cpu_count() or 1
    mem_pct, mem_total = read_mem()

    started_at = datetime.now().isoformat(timespec="seconds")
    print(
        f"并发性能基准测试 | base={base} users={args.users} duration={args.duration}s "
        f"pid={pid} cpu={cpu_count} mem={mem_total}GB used={mem_pct}%",
        flush=True,
    )
    report: dict[str, Any] = {
        "started_at": started_at,
        "base": base,
        "server_pid": pid,
        "hardware": {
            "cpu_count": cpu_count,
            "mem_total_gb": mem_total,
            "mem_used_pct_before": mem_pct,
            "loadavg_before": list(os.getloadavg()),
        },
        "workload": {
            "strategy": "round-robin core read-only API mix, no think time",
            "endpoints": ENDPOINTS,
        },
        "warmup": None,
        "baseline": None,
        "stages": [],
    }

    # 1) 预热阶段（5 并发 5s，不计入统计）
    print("\n[0] 预热 5 并发 5s", flush=True)
    report["warmup"] = await stage_load(base, token, users=5, duration_s=5.0, pid=pid)

    # 2) 单用户基线
    print(f"\n[1] 单用户基线 1 并发 {args.baseline_duration}s", flush=True)
    baseline = await stage_load(base, token, users=1, duration_s=args.baseline_duration, pid=pid)
    report["baseline"] = baseline
    b = baseline["latency_ms"]
    print(
        f"  baseline: req={baseline['requests']} err={baseline['errors']} rps={baseline['rps']} "
        f"avg={b['avg']} p95={b['p95']} p99={b['p99']}",
        flush=True,
    )

    # 3) 梯度并发
    users_list = [int(x) for x in str(args.users).split(",") if x.strip()]
    for idx, users in enumerate(users_list, start=1):
        print(f"\n[{idx + 1}] {users} 并发 {args.duration}s", flush=True)
        st = await stage_load(base, token, users=users, duration_s=args.duration, pid=pid)
        lat = st["latency_ms"]
        base_avg = baseline["latency_ms"]["avg"] or 0.0
        base_p95 = baseline["latency_ms"]["p95"] or 0.0
        st["ratio_to_baseline"] = {
            "avg": round(lat["avg"] / base_avg, 2) if base_avg else None,
            "p95": round(lat["p95"] / base_p95, 2) if base_p95 else None,
        }
        # 关键接口相对基线的平均耗时倍数（逐接口）
        ratios: dict[str, float] = {}
        for path, ep in st["per_endpoint"].items():
            b_ep = baseline["per_endpoint"].get(path, {}).get("latency_ms", {}).get("avg")
            if b_ep:
                ratios[path] = round(ep["latency_ms"]["avg"] / b_ep, 2)
        st["endpoint_avg_ratios"] = ratios
        st["max_endpoint_avg_ratio"] = max(ratios.values()) if ratios else None
        res = st["resources"]
        print(
            f"  users={users}: req={st['requests']} ok={st['ok']} err={st['errors']} "
            f"err%={st['error_rate_pct']} rps={st['rps']} "
            f"avg={lat['avg']} p95={lat['p95']} p99={lat['p99']} "
            f"ratio_avg={st['ratio_to_baseline']['avg']} ratio_p95={st['ratio_to_baseline']['p95']} "
            f"cpu_peak={res.get('sys_cpu_peak')}% mem_peak={res.get('mem_used_pct_peak')}% "
            f"rss_peak={res.get('rss_mb_peak')}MB",
            flush=True,
        )
        report["stages"].append(st)

    # 4) 长尾：QA 并发
    if args.qa_users > 0:
        print(f"\n[QA] 长尾场景：{args.qa_users} 并发 /api/v1/qa/ask", flush=True)
        # 会话快照
        before: set[str] = set()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), headers={"Authorization": f"Bearer {token}"}) as client:
                r = await client.get(base + "/api/v1/conversations?page_size=200")
                rows = (r.json().get("data") or {}).get("items") or []
                before = {str(x.get("threadId")) for x in rows if isinstance(x, dict) and x.get("threadId")}
        except Exception:  # noqa: BLE001
            pass
        qa = await qa_concurrency(base, token, args.qa_users, timeout_s=args.qa_timeout)
        extra = set(qa.pop("thread_ids", []))
        qa["cleanup"] = await cleanup_threads(base, token, before, extra)
        report["qa_concurrency"] = qa
        print(
            f"  QA users={qa['users']} ok={qa['ok']}/{qa['users']} err%={qa['error_rate_pct']} "
            f"wall={qa['duration_ms']}ms latency={qa['latency_ms']} engines={qa['engines']}",
            flush=True,
        )

    # 5) 汇总判定
    stages = report["stages"]
    summary: dict[str, Any] = {
        "baseline_avg_ms": baseline["latency_ms"]["avg"],
        "baseline_p95_ms": baseline["latency_ms"]["p95"],
        "stages": [],
        "max_stable_concurrency": 0,
        "all_stages_error_free": all(s["errors"] == 0 for s in stages),
    }
    for s in stages:
        res = s["resources"]
        within_2x = all(
            v is not None and v <= 2.0
            for v in (s["ratio_to_baseline"]["avg"], s["ratio_to_baseline"]["p95"])
        )
        resource_ok = (res.get("sys_cpu_peak", 0) < 80.0) and (res.get("mem_used_pct_peak", 0) < 90.0)
        entry = {
            "users": s["users"],
            "rps": s["rps"],
            "error_rate_pct": s["error_rate_pct"],
            "avg_ms": s["latency_ms"]["avg"],
            "p95_ms": s["latency_ms"]["p95"],
            "ratio_avg": s["ratio_to_baseline"]["avg"],
            "ratio_p95": s["ratio_to_baseline"]["p95"],
            "within_2x": within_2x,
            "sys_cpu_peak": res.get("sys_cpu_peak"),
            "mem_peak": res.get("mem_used_pct_peak"),
            "resource_ok": resource_ok,
        }
        summary["stages"].append(entry)
        if s["errors"] == 0:
            summary["max_stable_concurrency"] = s["users"]
    report["summary"] = summary
    report["finished_at"] = datetime.now().isoformat(timespec="seconds")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n原始结果已写入: {out}", flush=True)
    print(
        f"最大无错误并发={summary['max_stable_concurrency']}，"
        f"各档错误率={[s['error_rate_pct'] for s in summary['stages']]}，"
        f"avg 倍数={[s['ratio_avg'] for s in summary['stages']]}，"
        f"p95 倍数={[s['ratio_p95'] for s in summary['stages']]}",
        flush=True,
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="3.2 并发性能测试")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--users", default="10,25,50,100", help="逗号分隔的并发梯度，默认 10,25,50,100")
    ap.add_argument("--duration", type=float, default=30.0, help="每个并发档位持续秒数")
    ap.add_argument("--baseline-duration", type=float, default=20.0, help="单用户基线持续秒数")
    ap.add_argument("--qa-users", type=int, default=5, help="长尾 QA 并发数；0=跳过")
    ap.add_argument("--qa-timeout", type=float, default=120.0)
    ap.add_argument("--pid", type=int, default=0, help="后端进程 PID；缺省按监听端口自动探测")
    ap.add_argument("--out", default=str(ROOT / "data" / "log" / "benchmark" / "concurrency.json"))
    args = ap.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
