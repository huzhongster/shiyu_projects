#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/stability_test.py —— 准入测试 3.3 稳定性测试实测脚本。

两个子命令
----------
1. ``soak``    正常负载连续运行 + 周期资源采样 + /health & 前端探针 + 错误日志审计 +
               周期性 AI 问答（/api/v1/qa/ask），输出可复核的 JSON 证据。
2. ``drills``  失效恢复演练：
               ① 进程重启（kill -9 后端 API，由 supervise_web.py 守护自动拉起）
               ② 数据库不可用（docker stop/start TDengine 容器）
               ③ LLM 不可用（iptables 临时封禁 api.deepseek.com:443，验证规则引擎降级与恢复）
               ④ 备份完整性/可恢复性校验（db_dump/jac_dump_20261209.tar.gz：sha256sum +
                  包内 SHA256SUMS + manifest 行数/字节数逐表核验）

用法
----
    /root/anaconda3/envs/shiyu/bin/python tools/stability_test.py soak \\
        --duration 1800 --users 6 --think 0.3 \\
        --out data/log/stability/soak.json

    /root/anaconda3/envs/shiyu/bin/python tools/stability_test.py drills \\
        --out data/log/stability/recovery.json

说明
----
* 测试账号使用稳定性测试专用持久账号 jac_stability_user（Bearer Token）；请求返回 401 时
  自动重新登录刷新令牌（记为 token_refreshes，正常应恒为 0），避免共享账号被其他测试清理
  导致整段 401（曾因 jac_bench_user 被清理而出现该问题）。
* 负载接口与 3.1/3.2 基准测试同一批核心只读 API（12 个），按 6 并发 + 0.3s 思考时间
  施压，约为 3.2 压测 100 并发饱和点的 6%，属于「正常负载（峰值 20%~50% 的轻量区间）」。
* 资源数据全部取自 /proc 与 MySQL SHOW GLOBAL STATUS，不依赖第三方监控。
* soak 期间周期性调用 /api/v1/qa/ask 产生的会话在结束时全部物理删除（只删本次新建）。
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tarfile
import tempfile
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
DEFAULT_WEB = os.environ.get("JAC_TEST_WEB", "http://127.0.0.1:5174")

#: 与 tools/benchmark_concurrency.py 相同的 12 个核心只读 GET 接口（真实页面链路混合）
READ_ENDPOINTS: list[str] = [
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
QA_FALLBACK_QUESTION = "MQ-03 为什么连续 7 点同侧？"
CLK_TCK = os.sysconf("SC_CLK_TCK")
LOG_DIR = ROOT / "logs"
BACKUP_TGZ = ROOT / "db_dump" / "jac_dump_20261209.tar.gz"
BACKUP_SHA = ROOT / "db_dump" / "jac_dump_20261209.tar.gz.sha256"
TDENGINE_CONTAINER = "deepagent-plc-tdengine"
LLM_HOST = "api.deepseek.com"
FALLBACK_MARKERS = ("规则引擎", "兜底路径", "Agent 不可用", "兜底")


# ============================================================
# 基础工具
# ============================================================
def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def iso_from_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="milliseconds")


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


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def linreg_slope(xs: list[float], ys: list[float]) -> float:
    """最小二乘斜率（y 对 x）。"""
    n = len(xs)
    if n < 2:
        return 0.0
    mx = statistics.fmean(xs)
    my = statistics.fmean(ys)
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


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
# /proc 与 MySQL 采样
# ============================================================
def read_cpu_jiffies() -> tuple[int, int]:
    line = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0]
    vals = [int(x) for x in line.split()[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return sum(vals), idle


def read_proc_stat(pid: int | None) -> tuple[int, int] | None:
    """返回 (utime+stime jiffies, threads)；进程不存在返回 None。"""
    if not pid:
        return None
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        rest = raw[raw.rfind(")") + 2:].split()
        return int(rest[11]) + int(rest[12]), int(rest[17])
    except Exception:  # noqa: BLE001
        return None


def read_rss_mb(pid: int | None) -> float:
    if not pid:
        return 0.0
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def read_fd_count(pid: int | None) -> int:
    if not pid:
        return 0
    try:
        return len(os.listdir(f"/proc/{pid}/fd"))
    except Exception:  # noqa: BLE001
        return 0


def read_mem() -> tuple[float, float, float]:
    """返回 (系统内存使用率%, 总内存GiB, 可用GiB)。"""
    vals: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition(":")
            vals[k.strip()] = int(v.split()[0])
    except Exception:  # noqa: BLE001
        return 0.0, 0.0, 0.0
    total = vals.get("MemTotal", 0)
    avail = vals.get("MemAvailable", 0)
    used_pct = 100.0 * (total - avail) / total if total else 0.0
    return round(used_pct, 1), round(total / 1048576.0, 1), round(avail / 1048576.0, 1)


def mysql_counters() -> dict[str, Any]:
    """连接本机 MySQL 取全局计数（Threads_connected / Slow_queries 等）。"""
    try:
        from tools._bench_auth import _load_dotenv  # noqa: PLC0415

        _load_dotenv()
        import pymysql  # noqa: PLC0415

        conn = pymysql.connect(
            host=os.environ.get("JAC_DB_HOST", "127.0.0.1"),
            port=int(os.environ.get("JAC_DB_PORT", "3306")),
            user=os.environ.get("JAC_DB_USER", "root"),
            password=os.environ.get("JAC_DB_PASSWORD", ""),
            connect_timeout=3,
            read_timeout=3,
            charset="utf8mb4",
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SHOW GLOBAL STATUS")
                rows = {str(r[0]): r[1] for r in cur.fetchall()}
                keys = ("Threads_connected", "Threads_running", "Slow_queries", "Queries", "Aborted_connects")
                return {k: int(rows.get(k, 0) or 0) for k in keys}
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        return {"_error": f"{type(e).__name__}: {e}"}


def read_supervisor_state() -> dict[str, Any]:
    try:
        return json.loads((ROOT / "log" / "supervisor_state.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def collect_raw(api_pid: int | None, web_pid: int | None) -> dict[str, Any]:
    total, idle = read_cpu_jiffies()
    mem_pct, mem_total, mem_avail = read_mem()
    api = read_proc_stat(api_pid)
    web = read_proc_stat(web_pid)
    return {
        "ts": time.time(),
        "cpu_total": total,
        "cpu_idle": idle,
        "mem_pct": mem_pct,
        "mem_total_gb": mem_total,
        "mem_avail_gb": mem_avail,
        "api_jiffies": api[0] if api else -1,
        "api_threads": api[1] if api else 0,
        "api_rss": read_rss_mb(api_pid),
        "api_fd": read_fd_count(api_pid),
        "web_jiffies": web[0] if web else -1,
        "web_threads": web[1] if web else 0,
        "web_rss": read_rss_mb(web_pid),
        "web_fd": read_fd_count(web_pid),
        "mysql": mysql_counters(),
    }


class ErrorLogScanner:
    """从测试开始时刻起增量扫描 logs/api-*.log 的 ERROR / CRITICAL 行。"""

    PAT = re.compile(r"\|\s*(ERROR|CRITICAL)\s*\|")

    def __init__(self, log_dir: Path = LOG_DIR) -> None:
        self.log_dir = log_dir
        self.offsets: dict[Path, int] = {}
        self.total = 0
        self.samples: list[str] = []
        for f in sorted(self.log_dir.glob("api-*.log")):
            try:
                self.offsets[f] = f.stat().st_size
            except OSError:
                pass

    def poll(self) -> int:
        new = 0
        for f in sorted(self.log_dir.glob("api-*.log")):
            try:
                size = f.stat().st_size
            except OSError:
                continue
            off = self.offsets.get(f, 0)
            if size < off:
                off = 0
            if size == off:
                continue
            try:
                with open(f, "rb") as fp:
                    fp.seek(off)
                    chunk = fp.read()
            except OSError:
                continue
            self.offsets[f] = off + len(chunk)
            text = chunk.decode("utf-8", "replace")
            for ln in text.splitlines():
                if self.PAT.search(ln):
                    new += 1
                    if len(self.samples) < 20:
                        self.samples.append(ln[:500])
        self.total += new
        return new


# ============================================================
# HTTP 小工具
# ============================================================
async def noop() -> None:
    return None


async def list_thread_ids(client: httpx.AsyncClient, base: str) -> set[str]:
    try:
        r = await client.get(base + "/api/v1/conversations?page_size=200", timeout=20.0)
        payload = r.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        rows = data if isinstance(data, list) else ((data or {}).get("items") if isinstance(data, dict) else [])
        return {str(x.get("threadId")) for x in (rows or []) if isinstance(x, dict) and x.get("threadId")}
    except Exception:  # noqa: BLE001
        return set()


async def delete_threads(client: httpx.AsyncClient, base: str, tids: set[str]) -> list[str]:
    removed: list[str] = []
    for tid in sorted(t for t in tids if t):
        try:
            r = await client.delete(base + "/api/v1/conversations/" + urllib.parse.quote(tid, safe="") + "?hard=1", timeout=20.0)
            if r.status_code == 200:
                removed.append(tid)
        except Exception:  # noqa: BLE001
            pass
    return removed


STAB_USER = "jac_stability_user"
STAB_PASSWORD = "Stability@123"
STAB_DISPLAY_NAME = "稳定性测试账号"


def resolve_stab_token(base: str) -> str:
    """获取稳定性测试专用账号 ``jac_stability_user`` 的 Bearer Token。

    为什么不复用 ``_bench_auth.resolve_bench_token``（``jac_bench_user``）：
    该账号被多个基准测试脚本共用，其他脚本/会话清理时可能删除该账号或会话，
    导致长稳测试中途出现 401（实测 13:51 的 pilot 即因账号被清理而整段 401）。
    稳定性测试使用独立且持久的账号，避免与其他测试互相干扰。
    """
    from tools import _bench_auth as ba  # noqa: PLC0415

    for action in ("login", "register"):
        pair = ba._captcha_pair(base)
        if not pair:
            return ""
        cid, code = pair
        body: dict[str, Any] = {
            "username": STAB_USER,
            "password": STAB_PASSWORD,
            "captchaId": cid,
            "captchaCode": code,
        }
        if action == "register":
            body.update({"displayName": STAB_DISPLAY_NAME})
        status, payload = ba._call(base, "POST", f"/api/v1/auth/{action}", body)
        if status == 200 and isinstance(payload, dict) and payload.get("code") == 0:
            return str((payload.get("data") or {}).get("token") or "")
    return ""


async def probe(client: httpx.AsyncClient, url: str, timeout: float = 5.0, kind: str = "") -> dict[str, Any]:
    t = time.perf_counter()
    try:
        # 前端 dev server 对 Accept: application/json 的 GET / 返回 404，探针按浏览器口径请求 HTML
        extra: dict[str, Any] = {"headers": {"Accept": "text/html"}} if kind == "web" else {}
        r = await client.get(url, timeout=httpx.Timeout(timeout), **extra)
        rec: dict[str, Any] = {
            "ok": r.status_code == 200,
            "status": r.status_code,
            "ms": round((time.perf_counter() - t) * 1000.0, 1),
        }
        if kind == "health":
            try:
                p = r.json()
                rec["agent_ready"] = bool(p.get("agent_ready"))
                rec["status_field"] = p.get("status")
            except Exception:  # noqa: BLE001
                rec["agent_ready"] = False
        return rec
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "status": 0,
            "ms": round((time.perf_counter() - t) * 1000.0, 1),
            "error": f"{type(e).__name__}: {str(e)[:140]}",
        }


async def qa_ask(client: httpx.AsyncClient, base: str, question: str, timeout: float = 90.0) -> dict[str, Any]:
    t = time.perf_counter()
    rec: dict[str, Any] = {"question": question, "ok": False, "fallback": False}
    try:
        r = await client.post(base + "/api/v1/qa/ask", json={"question": question}, timeout=httpx.Timeout(timeout))
        rec["status"] = r.status_code
        rec["ms"] = round((time.perf_counter() - t) * 1000.0, 1)
        payload = r.json()
        rec["code"] = payload.get("code") if isinstance(payload, dict) else None
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict):
            answer = str(data.get("answer") or "")
            rec["engine"] = data.get("engine")
            rec["answer_chars"] = len(answer)
            rec["answer_head"] = answer[:160]
            rec["fallback_marker"] = any(m in answer for m in FALLBACK_MARKERS)
            rec["error"] = data.get("error")
            rec["thread_id"] = str(data.get("threadId") or "")
            rec["ok"] = r.status_code == 200 and rec.get("code") == 0 and rec["answer_chars"] > 0
            rec["fallback"] = rec["engine"] == "fallback" or bool(rec["fallback_marker"])
        else:
            rec["message"] = payload.get("message") if isinstance(payload, dict) else ""
    except Exception as e:  # noqa: BLE001
        rec["ms"] = round((time.perf_counter() - t) * 1000.0, 1)
        rec["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    return rec


# ============================================================
# soak：正常负载长稳
# ============================================================
async def cmd_soak(args: argparse.Namespace) -> int:
    base = args.base.rstrip("/")
    web = args.web.rstrip("/")
    token = resolve_stab_token(base)
    if not token:
        print(f"无法获取测试令牌（{STAB_USER}）", file=sys.stderr)
        return 2
    port = urllib.parse.urlparse(base).port or 80
    web_port = urllib.parse.urlparse(web).port or 80
    api_pid = args.pid or find_listener_pid(port)
    web_pid = args.web_pid or find_listener_pid(web_port)
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    scanner = ErrorLogScanner(LOG_DIR)
    start_dt = datetime.now()
    t0 = time.time()
    end_time = t0 + args.duration
    started_at = start_dt.isoformat(timespec="seconds")

    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    client = httpx.AsyncClient(
        timeout=httpx.Timeout(120.0, connect=10.0),
        headers=headers,
        limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
    )
    token_state = {"token": token}
    token_lock = asyncio.Lock()
    token_refreshes = {"count": 0, "failed": 0}

    async def refresh_token(failed_token: str) -> str:
        """401 时重新登录刷新令牌（长稳期间若会话被外部清理，可自动恢复而不是整段报错）。"""
        async with token_lock:
            if token_state["token"] != failed_token:
                return token_state["token"]
            fresh = await asyncio.to_thread(resolve_stab_token, base)
            if fresh:
                token_state["token"] = fresh
                client.headers["Authorization"] = f"Bearer {fresh}"
                token_refreshes["count"] += 1
            else:
                token_refreshes["failed"] += 1
            return fresh

    before_threads = await list_thread_ids(client, base)

    ep_stats: dict[str, dict[str, Any]] = {
        ep: {"count": 0, "errors": 0, "latencies": [], "error_samples": []} for ep in READ_ENDPOINTS
    }
    totals = {"req": 0, "err": 0}
    pending = {"lat": [], "req": 0, "err": 0}
    qa_results: list[dict[str, Any]] = []
    created_threads: set[str] = set()
    samples: list[dict[str, Any]] = []
    health_probes: list[dict[str, Any]] = []
    web_probes: list[dict[str, Any]] = []
    api_pids_seen: set[int] = {api_pid} if api_pid else set()

    report: dict[str, Any] = {
        "started_at": started_at,
        "finished_at": None,
        "duration_planned_s": args.duration,
        "base": base,
        "web": web,
        "api_pid": api_pid,
        "web_pid": web_pid,
        "host": {
            "hostname": os.uname().nodename,
            "cpu_count": os.cpu_count() or 1,
            "kernel": os.uname().release,
            "mem_total_gb": read_mem()[1],
            "python": sys.version.split()[0],
        },
        "workload": {
            "users": args.users,
            "think_s": args.think,
            "sample_interval_s": args.sample_interval,
            "qa_every_s": args.qa_every,
            "qa_question": QA_QUESTION,
            "endpoints": READ_ENDPOINTS,
        },
        "samples": samples,
        "summary": None,
    }

    prev_raw = collect_raw(api_pid, web_pid)
    prev_ts = [time.time()]

    def build_sample(label: str = "") -> dict[str, Any]:
        nonlocal prev_raw, api_pid
        now = time.time()
        raw = collect_raw(api_pid, web_pid)
        dt = max(now - prev_ts[0], 0.001)
        d_total = max(raw["cpu_total"] - prev_raw["cpu_total"], 1)
        d_idle = raw["cpu_idle"] - prev_raw["cpu_idle"]
        sys_cpu = max(0.0, 100.0 * (d_total - d_idle) / d_total)
        d_api = raw["api_jiffies"] - prev_raw["api_jiffies"]
        api_cpu = max(0.0, 100.0 * (d_api / CLK_TCK) / dt) if d_api >= 0 and raw["api_jiffies"] >= 0 else 0.0
        d_web = raw["web_jiffies"] - prev_raw["web_jiffies"]
        web_cpu = max(0.0, 100.0 * (d_web / CLK_TCK) / dt) if d_web >= 0 and raw["web_jiffies"] >= 0 else 0.0
        new_log_errs = scanner.poll()
        interval_lats = pending["lat"]
        s: dict[str, Any] = {
            "label": label,
            "at": datetime.now().strftime("%H:%M:%S"),
            "elapsed_s": round(now - t0, 1),
            "run_min": round((now - t0) / 60.0, 2),
            "sys_cpu_pct": round(sys_cpu, 1),
            "sys_mem_used_pct": raw["mem_pct"],
            "sys_mem_avail_gb": raw["mem_avail_gb"],
            "api_pid": api_pid,
            "api_rss_mb": raw["api_rss"],
            "api_cpu_pct": round(api_cpu, 1),
            "api_threads": raw["api_threads"],
            "api_fd": raw["api_fd"],
            "web_rss_mb": raw["web_rss"],
            "web_cpu_pct": round(web_cpu, 1),
            "web_threads": raw["web_threads"],
            "web_fd": raw["web_fd"],
            "mysql": raw["mysql"],
            "interval_requests": pending["req"],
            "interval_errors": pending["err"],
            "interval_avg_ms": round(statistics.fmean(interval_lats), 1) if interval_lats else 0.0,
            "total_requests": totals["req"],
            "total_errors": totals["err"],
            "log_error_lines_total": scanner.total,
            "log_error_lines_new": new_log_errs,
        }
        prev_raw = raw
        prev_ts[0] = now
        pending["lat"] = []
        pending["req"] = 0
        pending["err"] = 0
        return s

    async def worker(wid: int) -> None:
        i = wid
        while time.time() < end_time:
            ep = READ_ENDPOINTS[i % len(READ_ENDPOINTS)]
            i += 1
            t = time.perf_counter()
            ok = False
            reason = ""
            try:
                r = await client.get(base + ep, timeout=httpx.Timeout(30.0))
                if r.status_code == 401:
                    fresh = await refresh_token(token_state["token"])
                    if fresh:
                        r = await client.get(base + ep, timeout=httpx.Timeout(30.0))
                ok = r.status_code == 200
                if ok:
                    try:
                        payload = r.json()
                        ok = isinstance(payload, dict) and payload.get("code") == 0
                        if not ok:
                            reason = (
                                f"code={payload.get('code')} message={str(payload.get('message'))[:80]}"
                                if isinstance(payload, dict) else "payload-not-dict"
                            )
                    except Exception as e:  # noqa: BLE001
                        ok = False
                        reason = f"json: {type(e).__name__}"
                else:
                    reason = f"status={r.status_code}"
            except Exception as e:  # noqa: BLE001
                ok = False
                reason = f"{type(e).__name__}: {str(e)[:100]}"
            ms = round((time.perf_counter() - t) * 1000.0, 1)
            st = ep_stats[ep]
            st["count"] += 1
            st["latencies"].append(ms)
            totals["req"] += 1
            pending["req"] += 1
            pending["lat"].append(ms)
            if not ok:
                st["errors"] += 1
                totals["err"] += 1
                pending["err"] += 1
                if len(st["error_samples"]) < 3:
                    st["error_samples"].append({"at": datetime.now().strftime("%H:%M:%S"), "reason": reason})
            await asyncio.sleep(args.think)

    async def qa_loop() -> None:
        delay = min(max(args.qa_first, 0.0), max(0.0, args.duration / 10.0))
        await asyncio.sleep(delay)
        while time.time() < end_time - 5:
            rec = await qa_ask(client, base, QA_QUESTION, timeout=120.0)
            rec["at_s"] = round(time.time() - t0, 1)
            if rec.get("thread_id"):
                created_threads.add(rec["thread_id"])
            qa_results.append(rec)
            print(
                f"  [qa] t+{rec['at_s']:.0f}s engine={rec.get('engine')} ok={rec.get('ok')} "
                f"ms={rec.get('ms')} chars={rec.get('answer_chars')}",
                flush=True,
            )
            await asyncio.sleep(args.qa_every)

    async def monitor_loop() -> None:
        nonlocal api_pid
        next_t = t0 + args.sample_interval
        while time.time() < end_time:
            sleep_s = max(0.0, min(next_t, end_time) - time.time())
            if sleep_s > 0:
                await asyncio.sleep(sleep_s)
            elapsed = round(time.time() - t0, 1)
            if elapsed >= args.duration:
                break
            # 守护是否发生过重启：api pid 变化检测
            new_pid = find_listener_pid(port)
            if new_pid and api_pid and new_pid != api_pid:
                api_pid = new_pid
                api_pids_seen.add(new_pid)
            h = await probe(client, base + "/health", timeout=5.0, kind="health")
            w = await probe(client, web + "/", timeout=5.0, kind="web")
            health_probes.append({"t": elapsed, **h})
            web_probes.append({"t": elapsed, **w})
            s = build_sample()
            s["health_ok"] = h.get("ok")
            s["health_ms"] = h.get("ms")
            s["health_agent_ready"] = h.get("agent_ready")
            s["web_ok"] = w.get("ok")
            s["web_ms"] = w.get("ms")
            s["api_restarts"] = int((read_supervisor_state().get("services") or [{}])[0].get("restarts", 0) or 0)
            h_ok_str = "OK" if h.get("ok") else "FAIL"
            w_ok_str = "OK" if w.get("ok") else "FAIL"
            s["health_result"] = h_ok_str
            s["web_result"] = w_ok_str
            samples.append(s)
            report["samples"] = samples
            write_json(out, report)
            print(
                f"[sample] t+{s['elapsed_s']:.0f}s ({s['run_min']:.1f}min) cpu={s['sys_cpu_pct']}% "
                f"mem={s['sys_mem_used_pct']}% api_rss={s['api_rss_mb']}MB api_cpu={s['api_cpu_pct']}% "
                f"thr={s['api_threads']} fd={s['api_fd']} my_conn={s['mysql'].get('Threads_connected')} "
                f"health={h_ok_str} web={w_ok_str} req={totals['req']} err={totals['err']} logerr={scanner.total}",
                flush=True,
            )
            next_t += args.sample_interval

    print(
        f"长稳测试开始 | base={base} users={args.users} think={args.think}s duration={args.duration}s "
        f"api_pid={api_pid} web_pid={web_pid} cpu={os.cpu_count()}",
        flush=True,
    )
    tasks: list[asyncio.Task[Any]] = []
    try:
        # 基线采样（T+0）
        h0 = await probe(client, base + "/health", timeout=5.0, kind="health")
        w0 = await probe(client, web + "/", timeout=5.0)
        base_sample = build_sample(label="T+0 基线")
        base_sample.update(
            health_ok=h0.get("ok"), health_ms=h0.get("ms"), health_agent_ready=h0.get("agent_ready"),
            web_ok=w0.get("ok"), web_ms=w0.get("ms"), health_result="OK" if h0.get("ok") else "FAIL",
            web_result="OK" if w0.get("ok") else "FAIL", api_restarts=0,
        )
        samples.append(base_sample)
        report["samples"] = samples
        write_json(out, report)
        print(
            f"[sample] T+0 基线 cpu=0 mem={base_sample['sys_mem_used_pct']}% api_rss={base_sample['api_rss_mb']}MB "
            f"thr={base_sample['api_threads']} fd={base_sample['api_fd']} "
            f"my_conn={base_sample['mysql'].get('Threads_connected')} health={base_sample['health_result']}",
            flush=True,
        )

        tasks = [asyncio.create_task(worker(i)) for i in range(args.users)]
        if args.qa_ask:
            tasks.append(asyncio.create_task(qa_loop()))
        mon_task = asyncio.create_task(monitor_loop())

        # 等待主窗口结束
        while time.time() < end_time:
            await asyncio.sleep(min(1.0, max(0.0, end_time - time.time())))
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await asyncio.wait_for(mon_task, timeout=30.0)
        except Exception:  # noqa: BLE001
            mon_task.cancel()

        # 结束采样（T+实测）
        he = await probe(client, base + "/health", timeout=5.0, kind="health")
        we = await probe(client, web + "/", timeout=5.0, kind="web")
        end_sample = build_sample(label="结束采样")
        end_sample.update(
            health_ok=he.get("ok"), health_ms=he.get("ms"), health_agent_ready=he.get("agent_ready"),
            web_ok=we.get("ok"), web_ms=we.get("ms"), health_result="OK" if he.get("ok") else "FAIL",
            web_result="OK" if we.get("ok") else "FAIL",
        )
        samples.append(end_sample)
        health_probes.append({"t": end_sample["elapsed_s"], **he})
        web_probes.append({"t": end_sample["elapsed_s"], **we})
        report["samples"] = samples
        write_json(out, report)
    finally:
        removed = await delete_threads(client, base, created_threads)
        await client.aclose()

    # 汇总
    all_lats: list[float] = []
    per_ep: dict[str, Any] = {}
    for ep, st in ep_stats.items():
        all_lats.extend(st["latencies"])
        per_ep[ep] = {
            "count": st["count"], "errors": st["errors"], "latency_ms": stat(st["latencies"]),
            "error_samples": st["error_samples"],
        }

    def series(key: str) -> list[float]:
        return [float(s[key]) for s in samples if isinstance(s.get(key), (int, float))]

    def ms(key: str) -> list[float]:
        return [float((s.get("mysql") or {}).get(key, 0) or 0) for s in samples]

    def summarize_series(vals: list[float], hours: list[float]) -> dict[str, Any]:
        if not vals:
            return {}
        n = len(vals)
        base_v = vals[0]
        last_v = vals[-1]
        peak_v = max(vals)
        first_half = statistics.fmean(vals[: max(1, n // 2)])
        second_half = statistics.fmean(vals[n // 2:]) if n > 1 else base_v
        late_n = max(2, n // 2)
        late_slope = linreg_slope(hours[-late_n:], vals[-late_n:])
        return {
            "baseline": round(base_v, 2),
            "avg": round(statistics.fmean(vals), 2),
            "peak": round(peak_v, 2),
            "last": round(last_v, 2),
            "growth": round(last_v - base_v, 2),
            "growth_pct": round(100.0 * (last_v - base_v) / base_v, 2) if base_v else 0.0,
            "first_half_avg": round(first_half, 2),
            "second_half_avg": round(second_half, 2),
            "half_drift": round(second_half - first_half, 2),
            "slope_per_h": round(linreg_slope(hours, vals), 2),
            "late_slope_per_h": round(late_slope, 2),
        }

    elapsed_hours = [s["elapsed_s"] / 3600.0 for s in samples]
    # CPU 类指标取去掉 T+0 基线后的有效采样（首个间隔可能极短）
    cpu_samples = samples[1:] if len(samples) > 1 else samples
    cpu_hours = [s["elapsed_s"] / 3600.0 for s in cpu_samples]
    sys_cpu_vals = [float(s["sys_cpu_pct"]) for s in cpu_samples]
    api_cpu_vals = [float(s["api_cpu_pct"]) for s in cpu_samples]
    web_cpu_vals = [float(s.get("web_cpu_pct", 0.0)) for s in cpu_samples]
    rss_sum = summarize_series(series("api_rss_mb"), elapsed_hours)
    thr_sum = summarize_series(series("api_threads"), elapsed_hours)
    fd_sum = summarize_series(series("api_fd"), elapsed_hours)
    web_rss_sum = summarize_series(series("web_rss_mb"), elapsed_hours)
    conns_sum = summarize_series(ms("Threads_connected"), elapsed_hours)
    slow_vals = ms("Slow_queries")
    slow_delta = int(round(slow_vals[-1] - slow_vals[0])) if slow_vals else 0
    aborted_vals = ms("Aborted_connects")
    aborted_delta = int(round(aborted_vals[-1] - aborted_vals[0])) if aborted_vals else 0

    health_ok = sum(1 for h in health_probes if h.get("ok"))
    health_pct = round(100.0 * health_ok / len(health_probes), 3) if health_probes else 0.0
    web_ok = sum(1 for w in web_probes if w.get("ok"))
    web_pct = round(100.0 * web_ok / len(web_probes), 3) if web_probes else 0.0
    err_rate = round(100.0 * totals["err"] / totals["req"], 4) if totals["req"] else 0.0
    qa_ok = sum(1 for q in qa_results if q.get("ok"))
    qa_fallback = sum(1 for q in qa_results if q.get("fallback"))

    criteria: dict[str, Any] = {
        "health_availability": {
            "value": health_pct, "threshold": ">= 99.9%",
            "ok": health_pct >= 99.9,
        },
        "web_availability": {
            "value": web_pct, "threshold": ">= 99.9%",
            "ok": web_pct >= 99.9,
        },
        "request_error_rate_pct": {
            "value": err_rate, "threshold": "= 0%",
            "ok": err_rate == 0.0,
        },
        "api_rss_growth_mb": {
            "value": rss_sum.get("growth", 0.0),
            "threshold": f"<= max(60 MB, 15% 基线) = {round(max(60.0, 0.15 * rss_sum.get('baseline', 0.0)), 1)} MB",
            "ok": (rss_sum.get("growth", 0.0)) <= max(60.0, 0.15 * rss_sum.get("baseline", 0.0)),
        },
        "api_rss_late_slope_mb_per_h": {
            "value": rss_sum.get("late_slope_per_h", 0.0), "threshold": "<= 10 MB/h",
            "ok": (rss_sum.get("late_slope_per_h", 0.0)) <= 10.0,
        },
        "api_threads_growth": {
            "value": thr_sum.get("growth", 0), "threshold": "<= 8",
            "ok": (thr_sum.get("growth", 0)) <= 8,
        },
        "api_fd_growth": {
            "value": fd_sum.get("growth", 0), "threshold": "<= 30",
            "ok": (fd_sum.get("growth", 0)) <= 30,
        },
        "mysql_conns_growth": {
            "value": conns_sum.get("growth", 0), "threshold": "<= 8",
            "ok": (conns_sum.get("growth", 0)) <= 8,
        },
        "mysql_slow_queries_delta": {
            "value": slow_delta, "threshold": "<= 0（正常负载下无新增慢查询）",
            "ok": slow_delta <= 0,
        },
        "log_error_lines": {
            "value": scanner.total, "threshold": "= 0",
            "ok": scanner.total == 0,
        },
        "qa_requests": {
            "value": f"{qa_ok}/{len(qa_results)} 成功，fallback={qa_fallback}",
            "threshold": "全部成功且引擎为 agent",
            "ok": (len(qa_results) > 0 and qa_ok == len(qa_results) and qa_fallback == 0) if args.qa_ask else True,
        },
        "token_refreshes": {
            "value": token_refreshes["count"],
            "threshold": "= 0（长稳期间会话令牌未被失效/清理）",
            "ok": token_refreshes["count"] == 0 and token_refreshes["failed"] == 0,
        },
    }
    overall = all(bool(c["ok"]) for c in criteria.values())

    # 报告表格用的里程碑行（基线 / 25% / 50% / 75% / 结束）
    milestones: list[dict[str, Any]] = []
    if samples:
        n = len(samples)
        idxs = sorted({0, max(0, n // 4), max(0, n // 2), max(0, (3 * n) // 4), n - 1})
        for i in idxs:
            s = samples[i]
            milestones.append({
                "label": s.get("label") or f"T+{s['run_min']:.0f}min",
                "at": s.get("at"),
                "elapsed_s": s.get("elapsed_s"),
                "run_min": s.get("run_min"),
                "sys_cpu_pct": s.get("sys_cpu_pct"),
                "sys_mem_used_pct": s.get("sys_mem_used_pct"),
                "api_cpu_pct": s.get("api_cpu_pct"),
                "api_rss_mb": s.get("api_rss_mb"),
                "api_threads": s.get("api_threads"),
                "api_fd": s.get("api_fd"),
                "mysql_conns": (s.get("mysql") or {}).get("Threads_connected"),
                "log_error_lines_total": s.get("log_error_lines_total"),
                "interval_errors": s.get("interval_errors"),
                "health_ok": s.get("health_ok"),
                "web_ok": s.get("web_ok"),
            })

    report["finished_at"] = now_iso()
    report["actual_duration_s"] = round(time.time() - t0, 1)
    report["summary"] = {
        "duration_s": report["actual_duration_s"],
        "duration_min": round(report["actual_duration_s"] / 60.0, 2),
        "samples": len(samples),
        "api_pids_seen": sorted(api_pids_seen),
        "token_refreshes": dict(token_refreshes),
        "requests": {
            "total": totals["req"], "errors": totals["err"], "error_rate_pct": err_rate,
            "rps": round(totals["req"] / max(report["actual_duration_s"], 0.001), 2),
            "latency_ms": stat(all_lats),
        },
        "per_endpoint": per_ep,
        "health": {
            "probes": len(health_probes), "ok": health_ok, "availability_pct": health_pct,
            "latency_ms": stat([h.get("ms", 0.0) for h in health_probes if h.get("ok")]),
            "failures": [h for h in health_probes if not h.get("ok")][:10],
        },
        "web": {
            "probes": len(web_probes), "ok": web_ok, "availability_pct": web_pct,
            "latency_ms": stat([w.get("ms", 0.0) for w in web_probes if w.get("ok")]),
            "failures": [w for w in web_probes if not w.get("ok")][:10],
        },
        "qa": {
            "requests": len(qa_results), "ok": qa_ok, "fallback": qa_fallback,
            "latency_ms": stat([q.get("ms", 0.0) for q in qa_results]),
            "items": qa_results,
        },
        "resources": {
            "sys_cpu_pct": {
                "avg": round(statistics.fmean(sys_cpu_vals), 1) if sys_cpu_vals else 0.0,
                "peak": round(max(sys_cpu_vals), 1) if sys_cpu_vals else 0.0,
            },
            "sys_mem_used_pct": {
                "avg": round(statistics.fmean(series("sys_mem_used_pct")), 1),
                "peak": round(max(series("sys_mem_used_pct")), 1),
            },
            "api_cpu_pct": {
                "avg": round(statistics.fmean(api_cpu_vals), 1) if api_cpu_vals else 0.0,
                "peak": round(max(api_cpu_vals), 1) if api_cpu_vals else 0.0,
            },
            "web_cpu_pct": {
                "avg": round(statistics.fmean(web_cpu_vals), 1) if web_cpu_vals else 0.0,
                "peak": round(max(web_cpu_vals), 1) if web_cpu_vals else 0.0,
            },
            "api_rss_mb": rss_sum,
            "api_threads": thr_sum,
            "api_fd": fd_sum,
            "web_rss_mb": web_rss_sum,
            "mysql_threads_connected": conns_sum,
            "mysql_slow_queries_delta": slow_delta,
            "mysql_aborted_connects_delta": aborted_delta,
            "log_error_lines": scanner.total,
            "log_error_samples": scanner.samples,
        },
        "criteria": criteria,
        "verdict": "通过" if overall else "有未达标项",
        "overall_ok": overall,
        "milestones": milestones,
        "cleanup": {"qa_threads_removed": removed, "qa_threads_created": sorted(created_threads)},
    }
    write_json(out, report)
    print(
        f"\n长稳测试结束 | 实测 {report['actual_duration_s']:.0f}s | req={totals['req']} err={totals['err']} "
        f"rps={report['summary']['requests']['rps']} health={health_pct}% web={web_pct}% | "
        f"api_rss growth={rss_sum.get('growth')}MB late_slope={rss_sum.get('late_slope_per_h')}MB/h "
        f"threads={thr_sum.get('growth')} fd={fd_sum.get('growth')} | log_err={scanner.total} | "
        f"QA={qa_ok}/{len(qa_results)} fallback={qa_fallback} | verdict={'通过' if overall else '有未达标项'}",
        flush=True,
    )
    print(f"证据已写入 {out}", flush=True)
    return 0 if overall else 1


# ============================================================
# drills：失效恢复演练
# ============================================================
def resolve_ipv4(host: str) -> list[str]:
    ips: set[str] = set()
    try:
        out = subprocess.check_output(["getent", "ahostsv4", host], text=True, timeout=10)
        for ln in out.splitlines():
            parts = ln.split()
            if parts and re.match(r"^\d+\.\d+\.\d+\.\d+$", parts[0]):
                ips.add(parts[0])
    except Exception:  # noqa: BLE001
        pass
    if not ips:
        try:
            import socket  # noqa: PLC0415

            for item in socket.getaddrinfo(host, 443, socket.AF_INET):
                ips.add(item[4][0])
        except Exception:  # noqa: BLE001
            pass
    return sorted(ips)


def curl_probe(host: str) -> dict[str, Any]:
    t = time.time()
    try:
        p = subprocess.run(
            ["curl", "-sS", "-m", "6", "-o", "/dev/null", "-w", "%{http_code}", f"https://{host}/v1/models"],
            capture_output=True, text=True, timeout=12,
        )
        return {
            "rc": p.returncode,
            "http_code": p.stdout.strip(),
            "err": p.stderr.strip()[:160],
            "s": round(time.time() - t, 2),
            "reachable": p.returncode == 0 and p.stdout.strip() not in ("", "000"),
        }
    except Exception as e:  # noqa: BLE001
        return {"rc": -1, "err": f"{type(e).__name__}: {e}", "s": round(time.time() - t, 2), "reachable": False}


def supervisor_log_lines_since(since_ts: float) -> list[str]:
    log = ROOT / "logs" / f"supervisor-{datetime.now().strftime('%Y%m%d')}.log"
    lines: list[str] = []
    try:
        since = datetime.fromtimestamp(since_ts - 1.0).strftime("%Y-%m-%d %H:%M:%S")
        for ln in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if len(ln) >= 19 and ln[:19] >= since:
                lines.append(ln)
    except Exception:  # noqa: BLE001
        pass
    return lines[-40:]


VOLATILE_KEYS = {"trace_id", "traceId", "query_ms", "queryMs"}


def strip_volatile(obj: Any) -> Any:
    """去掉响应中的易变元字段（trace_id/query_ms），用于快照式数据一致性比对。"""
    if isinstance(obj, dict):
        return {k: strip_volatile(v) for k, v in obj.items() if k not in VOLATILE_KEYS}
    if isinstance(obj, list):
        return [strip_volatile(x) for x in obj]
    return obj


def canonical_sha256(content: bytes) -> str:
    """对响应 JSON 做规范化（去易变字段、键排序）后的 sha256；非 JSON 则退回原文 hash。"""
    try:
        obj = json.loads(content.decode("utf-8"))
        clean = json.dumps(strip_volatile(obj), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(clean.encode("utf-8")).hexdigest()
    except Exception:  # noqa: BLE001
        return hashlib.sha256(content).hexdigest()


async def get_json_brief(client: httpx.AsyncClient, url: str, timeout: float = 20.0) -> dict[str, Any]:
    t = time.perf_counter()
    try:
        r = await client.get(url, timeout=httpx.Timeout(timeout))
        payload: Any = None
        try:
            payload = r.json()
        except Exception:  # noqa: BLE001
            payload = None
        data = payload.get("data") if isinstance(payload, dict) else None
        brief: dict[str, Any] = {
            "status": r.status_code,
            "ms": round((time.perf_counter() - t) * 1000.0, 1),
            "code": payload.get("code") if isinstance(payload, dict) else None,
            "message": payload.get("message") if isinstance(payload, dict) else None,
            "payload_sha256": canonical_sha256(r.content),
        }
        if isinstance(data, dict):
            for k in ("available", "reason", "status", "kb"):
                if k in data:
                    brief[k] = data.get(k)
            if "sources" in data and isinstance(data["sources"], list):
                brief["sources_available"] = [bool(x.get("available")) for x in data["sources"][:12] if isinstance(x, dict)]
                brief["sources_reason"] = [x.get("reason") for x in data["sources"][:12] if isinstance(x, dict) and x.get("reason")][:4]
        elif data is not None:
            brief["data_type"] = type(data).__name__
            if isinstance(data, list):
                brief["data_len"] = len(data)
        return brief
    except Exception as e:  # noqa: BLE001
        return {
            "status": 0, "ms": round((time.perf_counter() - t) * 1000.0, 1),
            "error": f"{type(e).__name__}: {str(e)[:160]}",
        }


async def cmd_drills(args: argparse.Namespace) -> int:
    base = args.base.rstrip("/")
    token = resolve_stab_token(base)
    if not token:
        print(f"无法获取测试令牌（{STAB_USER}）", file=sys.stderr)
        return 2
    port = urllib.parse.urlparse(base).port or 80
    skip = {x.strip() for x in (args.skip or "").split(",") if x.strip()}
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    report: dict[str, Any] = {
        "started_at": now_iso(),
        "base": base,
        "host": {"hostname": os.uname().nodename, "cpu_count": os.cpu_count() or 1, "kernel": os.uname().release},
        "drills": [],
    }
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0), headers=headers) as client:
        async def signature() -> dict[str, Any]:
            parts: dict[str, Any] = {}
            for ep in ("/api/v1/overview/kpi", "/api/v1/alarm/list", "/api/v1/knowledge/package", "/api/v1/qa/suggestions"):
                try:
                    r = await client.get(base + ep, timeout=25.0)
                    parts[ep] = {"status": r.status_code, "sha256": canonical_sha256(r.content)}
                except Exception as e:  # noqa: BLE001
                    parts[ep] = {"status": 0, "error": f"{type(e).__name__}: {str(e)[:100]}"}
            return parts

        def sig_same(a: dict[str, Any], b: dict[str, Any]) -> bool:
            return bool(a) and all(
                a[k].get("status") == 200 and b.get(k, {}).get("status") == 200
                and a[k].get("sha256") == b.get(k, {}).get("sha256")
                for k in a
            )

        # ------------------------------------------------------------
        # ① 进程重启（kill -9 后端 API，守护自动拉起）
        # ------------------------------------------------------------
        if "restart" not in skip:
            d: dict[str, Any] = {"name": "进程重启（kill -9 后端 API，supervise_web.py 守护自动拉起）", "steps": []}
            print(f"\n[drill-1] {d['name']}", flush=True)
            pid_old = args.api_pid or find_listener_pid(port)
            d["pid_before"] = pid_old
            state0 = read_supervisor_state()
            h0 = await probe(client, base + "/health", timeout=5.0, kind="health")
            sig0 = await signature()
            d["before"] = {"health": h0, "signature": sig0, "supervisor_restarts": [s.get("restarts") for s in state0.get("services", [])]}
            d["before"]["supervisor_services"] = [
                {"name": s.get("name"), "pid": s.get("pid"), "restarts": s.get("restarts"), "uptime_s": s.get("uptime_s")}
                for s in state0.get("services", [])
            ]
            if not pid_old:
                d["error"] = "未找到 8012 监听进程"
                d["passed"] = False
                d["conclusion"] = "未执行"
                report["drills"].append(d)
            else:
                t_kill = time.time()
                d["fault_injected_at"] = iso_from_ts(t_kill)
                try:
                    os.kill(pid_old, signal.SIGKILL)
                    d["kill_sent"] = True
                except Exception as e:  # noqa: BLE001
                    d["kill_sent"] = False
                    d["error"] = f"{type(e).__name__}: {e}"
                first_fail_ts: float | None = None
                recovered_ts: float | None = None
                recovered_pid: int | None = None
                last_h: dict[str, Any] = {}
                if d.get("kill_sent"):
                    deadline = t_kill + args.timeout
                    while time.time() < deadline:
                        h = await probe(client, base + "/health", timeout=1.5, kind="health")
                        last_h = h
                        now = time.time()
                        if not h.get("ok"):
                            if first_fail_ts is None:
                                first_fail_ts = now
                        else:
                            newpid = find_listener_pid(port)
                            if h.get("agent_ready") and newpid and newpid != pid_old:
                                recovered_ts = now
                                recovered_pid = newpid
                                break
                        await asyncio.sleep(0.2)
                await asyncio.sleep(0.5)
                # 守护进程每 POLL_SEC(5s) 才写一次 supervisor_state.json，需等到新状态落盘
                # （且 restarts 在稳定运行 STABLE_SEC 后会被归零，必须及时读取）
                state1 = read_supervisor_state()
                new_pid_now = recovered_pid or find_listener_pid(port)
                state_deadline = time.time() + 12
                while time.time() < state_deadline:
                    api_svc = next(
                        (s for s in state1.get("services", []) if s.get("name") == "api"), {}
                    )
                    if new_pid_now and api_svc.get("pid") == new_pid_now and new_pid_now != pid_old:
                        break
                    await asyncio.sleep(0.5)
                    state1 = read_supervisor_state()
                d["supervisor_state_at"] = state1.get("at")
                sig1 = await signature()
                h_deep = await probe(client, base + "/health?deep=1", timeout=15.0, kind="health")
                qa = await qa_ask(client, base, QA_FALLBACK_QUESTION, timeout=120.0)
                if qa.get("thread_id"):
                    await delete_threads(client, base, {qa["thread_id"]})
                d.update({
                    "first_fail_s": round(first_fail_ts - t_kill, 2) if first_fail_ts else None,
                    "recovery_s": round(recovered_ts - t_kill, 2) if recovered_ts else None,
                    "pid_after": recovered_pid or find_listener_pid(port),
                    "timed_out": recovered_ts is None,
                    "health_after": last_h,
                    "health_deep_after": h_deep,
                    "signature_after": sig1,
                    "data_consistent": sig_same(sig0, sig1),
                    "supervisor_after": [
                        {"name": s.get("name"), "pid": s.get("pid"), "restarts": s.get("restarts"), "uptime_s": s.get("uptime_s"), "last_error": s.get("last_error")}
                        for s in state1.get("services", [])
                    ],
                    "supervisor_log": supervisor_log_lines_since(t_kill),
                    "qa_after_restart": qa,
                })
                d["supervisor_restarts_delta"] = None
                try:
                    r0 = next(s for s in state0.get("services", []) if s.get("name") == "api").get("restarts")
                    r1 = next(s for s in state1.get("services", []) if s.get("name") == "api").get("restarts")
                    d["supervisor_restarts_delta"] = int(r1) - int(r0)
                except Exception:  # noqa: BLE001
                    pass
                new_pid_str = str(d.get("pid_after") or "")
                log_restart = any(
                    "[start] api pid=" in ln and new_pid_str and f"pid={new_pid_str}" in ln
                    for ln in (d.get("supervisor_log") or [])
                )
                d["supervisor_log_confirms_restart"] = bool(log_restart)
                d["restart_evidence"] = bool((d.get("supervisor_restarts_delta") or 0) >= 1 or log_restart)
                passed = bool(
                    recovered_ts is not None and sig_same(sig0, sig1) and d["restart_evidence"]
                    and h_deep.get("ok") and qa.get("ok")
                )
                d["passed"] = passed
                d["conclusion"] = "通过" if passed else "未通过（需人工复核）"
                print(
                    f"  kill -9 pid={pid_old} → 新 pid={d.get('pid_after')} 恢复耗时={d.get('recovery_s')}s "
                    f"数据一致={d['data_consistent']} 守护重启次数+{d.get('supervisor_restarts_delta')} "
                    f"重启后QA engine={qa.get('engine')} ok={qa.get('ok')} → {d['conclusion']}",
                    flush=True,
                )
                report["drills"].append(d)
                write_json(out, report)

        # ------------------------------------------------------------
        # ② 数据库不可用（TDengine 容器停机→恢复）
        # ------------------------------------------------------------
        if "db" not in skip:
            cname = args.db_container
            d = {"name": f"数据库不可用（docker stop {cname} 模拟 TDengine 不可用，验证降级与自动恢复）", "steps": []}
            print(f"\n[drill-2] {d['name']}", flush=True)
            running = subprocess.run(
                ["docker", "inspect", "-f", "{{.State.Running}}", cname], capture_output=True, text=True, timeout=15
            )
            d["container_before"] = {"name": cname, "running": running.stdout.strip(), "rc": running.returncode}
            if running.returncode != 0 or running.stdout.strip() != "true":
                d["error"] = f"容器 {cname} 未运行，跳过"
                d["passed"] = False
                d["conclusion"] = "未执行"
                report["drills"].append(d)
                write_json(out, report)
            else:
                # 必须带 refresh=1 绕过 300s TTL 缓存，否则 TDengine 停机期间会拿到缓存结果（available=true）
                ts_ep = base + "/api/v1/ts/sources?refresh=1"
                ts_points_ep = base + "/api/v1/ts/points?live=1&refresh=1"
                kpi_ep = base + "/api/v1/overview/kpi"
                before_ts = await get_json_brief(client, ts_ep)
                before_kpi = await get_json_brief(client, kpi_ep)
                d["before"] = {"ts_sources": before_ts, "kpi": before_kpi, "ts_sources_url": ts_ep}
                t_stop = time.time()
                stop_res = subprocess.run(["docker", "stop", "-t", "2", cname], capture_output=True, text=True, timeout=90)
                t_stop_done = time.time()
                d["docker_stop"] = {
                    "rc": stop_res.returncode, "out": stop_res.stdout.strip(), "err": stop_res.stderr.strip()[:200],
                    "s": round(t_stop_done - t_stop, 2), "at": iso_from_ts(t_stop),
                }
                degrade_ts: float | None = None
                degraded_resp: dict[str, Any] = {}
                while time.time() < t_stop_done + 40:
                    resp = await get_json_brief(client, ts_ep, timeout=10.0)
                    is_degraded = (
                        resp.get("status") != 200 or resp.get("code") not in (0, None)
                        or resp.get("available") is False or (resp.get("sources_available") and False in resp.get("sources_available", []))
                    )
                    if is_degraded:
                        degrade_ts = time.time()
                        degraded_resp = resp
                        break
                    await asyncio.sleep(0.5)
                h_down = await probe(client, base + "/health", timeout=5.0, kind="health")
                kpi_down = await get_json_brief(client, kpi_ep, timeout=10.0)
                ts_points_down = await get_json_brief(client, ts_points_ep, timeout=15.0)
                d["during_outage"] = {
                    "detected_degradation_s": round(degrade_ts - t_stop, 2) if degrade_ts else None,
                    "ts_sources_degraded": degraded_resp,
                    "ts_points_degraded": ts_points_down,
                    "health": h_down,
                    "kpi_unaffected": kpi_down,
                    "health_ok": bool(h_down.get("ok")),
                    "kpi_ok": kpi_down.get("status") == 200 and kpi_down.get("code") == 0,
                    "kpi_same_as_before": kpi_down.get("payload_sha256") == before_kpi.get("payload_sha256"),
                    "ts_points_degraded_ok": ts_points_down.get("status") == 503,
                }
                # 恢复：docker start
                t_start = time.time()
                start_res = subprocess.run(["docker", "start", cname], capture_output=True, text=True, timeout=90)
                recovered_ts2: float | None = None
                after_ts: dict[str, Any] = {}
                while time.time() < t_start + args.timeout:
                    resp = await get_json_brief(client, ts_ep, timeout=10.0)
                    ok = resp.get("status") == 200 and resp.get("code") == 0 and resp.get("available") is True
                    if ok:
                        recovered_ts2 = time.time()
                        after_ts = resp
                        break
                    await asyncio.sleep(0.5)
                after_kpi = await get_json_brief(client, kpi_ep)
                running2 = subprocess.run(
                    ["docker", "inspect", "-f", "{{.State.Running}}", cname], capture_output=True, text=True, timeout=15
                )
                data_consistent = bool(
                    after_ts.get("payload_sha256") and after_ts.get("payload_sha256") == before_ts.get("payload_sha256")
                )
                d.update({
                    "docker_start": {
                        "rc": start_res.returncode, "out": start_res.stdout.strip(), "err": start_res.stderr.strip()[:200],
                        "at": iso_from_ts(t_start),
                    },
                    "ts_sources_after": after_ts,
                    "kpi_after": after_kpi,
                    "container_after": {"running": running2.stdout.strip(), "rc": running2.returncode},
                    "recovery_s": round(recovered_ts2 - t_start, 2) if recovered_ts2 else None,
                    "total_outage_s": round((recovered_ts2 or time.time()) - t_stop, 2),
                    "degraded_gracefully": bool(degrade_ts is not None),
                    "data_consistent": data_consistent,
                })
                passed = bool(
                    degrade_ts is not None and recovered_ts2 is not None
                    and d["during_outage"].get("health_ok") and d["during_outage"].get("kpi_ok")
                    and data_consistent and running2.stdout.strip() == "true"
                )
                d["passed"] = passed
                d["conclusion"] = "通过" if passed else "未通过（需人工复核）"
                print(
                    f"  TDengine 停机：降级发现={d['during_outage']['detected_degradation_s']}s "
                    f"ts/sources HTTP={degraded_resp.get('status')} code={degraded_resp.get('code')} available={degraded_resp.get('available')} "
                    f"/health={h_down.get('ok')} kpi={kpi_down.get('status')} | 恢复耗时={d.get('recovery_s')}s "
                    f"数据一致={data_consistent} → {d['conclusion']}",
                    flush=True,
                )
                report["drills"].append(d)
                write_json(out, report)

        # ------------------------------------------------------------
        # ③ LLM 不可用（iptables 临时封禁 api.deepseek.com:443）
        # ------------------------------------------------------------
        if "llm" not in skip:
            d = {"name": f"LLM 不可用（iptables 临时封禁 {LLM_HOST}:443，验证规则引擎兜底与恢复）", "steps": []}
            print(f"\n[drill-3] {d['name']}", flush=True)
            ips = resolve_ipv4(LLM_HOST)
            d["resolved_ips"] = ips
            blocked: list[str] = []

            def ipt_rule(ip: str, add: bool) -> subprocess.CompletedProcess[str]:
                head = ["iptables", "-I" if add else "-D", "OUTPUT"] + (["1"] if add else [])
                return subprocess.run(
                    head + ["-d", ip, "-p", "tcp", "--dport", "443", "-m", "comment", "--comment", "jac_stability_drill",
                            "-j", "REJECT", "--reject-with", "tcp-reset"],
                    capture_output=True, text=True, timeout=15,
                )

            try:
                for ip in ips:
                    p = ipt_rule(ip, True)
                    if p.returncode == 0:
                        blocked.append(ip)
                    else:
                        d.setdefault("iptables_errors", []).append({"ip": ip, "err": p.stderr.strip()[:200]})
                d["blocked_ips"] = blocked
                curl_blocked = curl_probe(LLM_HOST)
                d["curl_while_blocked"] = curl_blocked
                h_down = await probe(client, base + "/health", timeout=5.0, kind="health")
                t_req = time.time()
                fb = await qa_ask(client, base, QA_FALLBACK_QUESTION, timeout=120.0)
                fb["wall_s"] = round(time.time() - t_req, 2)
                if fb.get("thread_id"):
                    await delete_threads(client, base, {fb["thread_id"]})
                d["during_outage"] = {"health": h_down, "qa_ask": fb}
                d["fallback_detected"] = bool(fb.get("ok") and fb.get("fallback"))
                d["degraded_gracefully"] = bool(h_down.get("ok") and fb.get("ok"))
            finally:
                for ip in blocked:
                    ipt_rule(ip, False)
                    # 兜底：按注释清理可能残留的规则
                try:
                    p = subprocess.run(["iptables", "-S", "OUTPUT"], capture_output=True, text=True, timeout=10)
                    leftovers = [ln for ln in p.stdout.splitlines() if "jac_stability_drill" in ln]
                    for ln in leftovers:
                        spec = ln.replace("-A OUTPUT", "-D OUTPUT", 1).split()
                        if spec:
                            subprocess.run(["iptables"] + spec, capture_output=True, text=True, timeout=10)
                except Exception as e:  # noqa: BLE001
                    d["iptables_cleanup_error"] = f"{type(e).__name__}: {e}"
            curl_after = curl_probe(LLM_HOST)
            d["curl_after_unblock"] = curl_after
            t_req = time.time()
            rec = await qa_ask(client, base, QA_FALLBACK_QUESTION, timeout=120.0)
            rec["wall_s"] = round(time.time() - t_req, 2)
            if rec.get("thread_id"):
                await delete_threads(client, base, {rec["thread_id"]})
            d["after_restore"] = {"health": await probe(client, base + "/health", timeout=5.0, kind="health"), "qa_ask": rec}
            d["recovered"] = bool(rec.get("ok") and not rec.get("fallback"))
            passed = bool(d.get("fallback_detected") and d.get("degraded_gracefully") and curl_after.get("reachable") and d["recovered"])
            d["passed"] = passed
            d["conclusion"] = "通过" if passed else "未通过（需人工复核）"
            print(
                f"  封禁 {blocked} → curl可达={curl_blocked.get('reachable')} | 降级: engine={fb.get('engine')} ok={fb.get('ok')} "
                f"fallback_marker={fb.get('fallback_marker')} wall={fb.get('wall_s')}s /health={h_down.get('ok')} | "
                f"解封后 curl可达={curl_after.get('reachable')} 恢复: engine={rec.get('engine')} ok={rec.get('ok')} wall={rec.get('wall_s')}s → {d['conclusion']}",
                flush=True,
            )
            report["drills"].append(d)
            write_json(out, report)

        # ------------------------------------------------------------
        # ④ 备份完整性 / 可恢复性校验
        # ------------------------------------------------------------
        if "backup" not in skip:
            d = {"name": "备份完整性校验（db_dump/jac_dump_20261209.tar.gz：sha256 + 包内 SHA256SUMS + manifest 逐表核验）"}
            print(f"\n[drill-4] {d['name']}", flush=True)
            t = time.time()
            p = subprocess.run(["sha256sum", "-c", str(BACKUP_SHA)], cwd=str(ROOT), capture_output=True, text=True, timeout=180)
            d["sha256_check"] = {
                "rc": p.returncode, "out": p.stdout.strip(), "err": p.stderr.strip()[:200],
                "s": round(time.time() - t, 2),
                "expected_sha256": (BACKUP_SHA.read_text(encoding="utf-8").strip().split()[0] if BACKUP_SHA.is_file() else ""),
            }
            tmpdir = tempfile.mkdtemp(prefix="jac_dump_verify_")
            passed = p.returncode == 0
            try:
                t = time.time()
                with tarfile.open(BACKUP_TGZ, "r:gz") as tf:
                    members = tf.getmembers()
                    names = [m.name for m in members]
                    try:
                        tf.extractall(tmpdir, filter="data")
                    except TypeError:  # 旧版 Python 无 filter 参数
                        tf.extractall(tmpdir)
                d["tar"] = {"members": len(members), "s": round(time.time() - t, 2), "size_bytes": BACKUP_TGZ.stat().st_size}
                root = Path(tmpdir) / "jac_dump_20261209"
                manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
                psu = subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=str(root), capture_output=True, text=True, timeout=300)
                ok_lines = [ln for ln in psu.stdout.splitlines() if ln.endswith(": OK")]
                bad_lines = [ln for ln in psu.stdout.splitlines() if not ln.endswith(": OK")]
                d["sha256sums"] = {
                    "rc": psu.returncode, "ok_files": len(ok_lines), "bad_files": bad_lines[:10],
                    "err": psu.stderr.strip()[:300],
                }
                tables = manifest.get("tables") or []
                total_rows = 0
                row_mismatch: list[dict[str, Any]] = []
                file_issues: list[dict[str, Any]] = []
                verified_rows = 0
                for tb in tables:
                    rel = tb.get("file") or ""
                    fp = root / rel
                    declared_rows = int(tb.get("rows") or 0)
                    declared_bytes = int(tb.get("bytes") or -1)
                    total_rows += declared_rows
                    if not fp.is_file():
                        file_issues.append({"file": rel, "error": "missing"})
                        continue
                    if declared_bytes >= 0 and fp.stat().st_size != declared_bytes:
                        file_issues.append({"file": rel, "error": "size mismatch", "actual": fp.stat().st_size, "declared": declared_bytes})
                    cnt = 0
                    try:
                        with gzip.open(fp, "rb") as gz:
                            for _ in gz:
                                cnt += 1
                    except Exception as e:  # noqa: BLE001
                        file_issues.append({"file": rel, "error": f"gzip: {type(e).__name__}: {str(e)[:120]}"})
                        continue
                    verified_rows += cnt
                    if cnt != declared_rows:
                        row_mismatch.append({"file": rel, "declared_rows": declared_rows, "actual_rows": cnt})
                d["manifest"] = {
                    "format": manifest.get("format"), "created_at": manifest.get("created_at"),
                    "tables": len(tables), "declared_rows": total_rows, "verified_rows": verified_rows,
                    "row_mismatch": row_mismatch[:10], "file_issues": file_issues[:10],
                    "schemas": sorted({tb.get("schema") for tb in tables if tb.get("schema")}),
                }
                d["sample_files"] = names[:8]
                passed = bool(
                    p.returncode == 0 and psu.returncode == 0 and not file_issues and not row_mismatch
                    and bool(tables)
                )
            except Exception as e:  # noqa: BLE001
                d["error"] = f"{type(e).__name__}: {e}"
                passed = False
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)
            d["passed"] = passed
            d["conclusion"] = "通过" if passed else "未通过"
            print(
                f"  sha256={d.get('sha256_check', {}).get('out')} | tar members={d.get('tar', {}).get('members')} | "
                f"inner SHA256SUMS ok_files={d.get('sha256sums', {}).get('ok_files')} rc={d.get('sha256sums', {}).get('rc')} | "
                f"tables={d.get('manifest', {}).get('tables')} rows={d.get('manifest', {}).get('verified_rows')}/"
                f"{d.get('manifest', {}).get('declared_rows')} mismatch={len(d.get('manifest', {}).get('row_mismatch', []))} → {d['conclusion']}",
                flush=True,
            )
            report["drills"].append(d)
            write_json(out, report)

    report["finished_at"] = now_iso()
    report["all_passed"] = all(bool(d.get("passed")) for d in report["drills"]) if report["drills"] else False
    write_json(out, report)
    print(f"\n失效恢复演练完成 | all_passed={report['all_passed']} | 证据已写入 {out}", flush=True)
    return 0 if report["all_passed"] else 1


# ============================================================
# restore：备份 dump 实际导入恢复校验（MySQL 临时库，用完即删）
# ============================================================
RESTORE_MANIFEST = ROOT / "db_dump" / "jac_dump_20261209" / "manifest.json"
RESTORE_SCHEMAS = {"jac_paint_agent": "jac_restore_agent", "jac_paint_mes": "jac_restore_mes"}


def _restore_conn():
    import pymysql

    os.environ.setdefault("JAC_ENV", "test")
    from core.config_manager import get_db_config

    c = get_db_config()
    return pymysql.connect(
        host=c.host, port=int(c.port), user=c.user, password=c.password,
        charset="utf8mb4", autocommit=True,
    )


def cmd_restore(args: argparse.Namespace) -> int:
    """把 db_dump/jac_dump_20261209 真实导入 MySQL 临时库并逐表核对行数。

    与 drills 的 backup 校验（sha256 + 包内清单 + manifest 声明行数）互补：
    backup 只证明「包是完整的」，本命令证明「dump 真的能导进去、行数对得上」。
    临时库名 jac_restore_agent / jac_restore_mes，结束后一律 DROP，不碰正式库。
    """
    report: dict[str, Any] = {
        "started_at": now_iso(),
        "manifest": str(RESTORE_MANIFEST.relative_to(ROOT)),
        "databases": dict(RESTORE_SCHEMAS),
        "tables": [],
        "passed": False,
    }
    # 清单内路径为仓库根相对路径（db_dump/...），须在 ROOT 下执行 -c
    sha = subprocess.run(
        ["sha256sum", "-c", str(BACKUP_SHA.relative_to(ROOT))], cwd=str(ROOT),
        capture_output=True, text=True,
    )
    report["backup_sha256"] = {"rc": sha.returncode, "out": sha.stdout.strip()[:200], "err": sha.stderr.strip()[:200]}
    if not RESTORE_MANIFEST.exists():
        print(f"manifest 不存在：{RESTORE_MANIFEST}", flush=True)
        return 1
    manifest = json.loads(RESTORE_MANIFEST.read_text(encoding="utf-8"))
    dump_dir = RESTORE_MANIFEST.parent
    conn = _restore_conn()
    cur = conn.cursor()
    t0 = time.time()
    try:
        for dst in RESTORE_SCHEMAS.values():
            cur.execute(f"DROP DATABASE IF EXISTS `{dst}`")
            cur.execute(f"CREATE DATABASE `{dst}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        ddl_errors: list[dict[str, Any]] = []
        for t in manifest["tables"]:
            for stmt in t.get("ddl", []):
                s = stmt.strip()
                if s.upper().startswith("COMMENT ON"):
                    continue  # GaussDB/PG 注释语句，MySQL 不支持；完整性校验不依赖注释
                for src_schema, dst_schema in RESTORE_SCHEMAS.items():
                    s = s.replace(f"`{src_schema}`.", f"`{dst_schema}`.")
                try:
                    cur.execute(s)
                except Exception as exc:  # noqa: BLE001
                    ddl_errors.append({
                        "schema": t["schema"], "table": t["table"],
                        "stmt": s[:120], "error": str(exc)[:200],
                    })
        failed_ddl = {(e["schema"], e["table"]) for e in ddl_errors}
        total_declared = total_loaded = total_count = 0
        mismatches: list[dict[str, Any]] = []
        for t in manifest["tables"]:
            schema = t["schema"]
            dst = RESTORE_SCHEMAS[schema]
            table = t["table"]
            cols = t["columns"]
            types = t.get("types") or [""] * len(cols)
            json_cols = {i for i, ty in enumerate(types) if str(ty).strip().lower() == "json"}
            declared = int(t.get("rows", 0))
            row: dict[str, Any] = {
                "schema": schema, "table": table, "declared_rows": declared,
                "source_file": t["file"],
            }
            ts = time.time()
            try:
                if (schema, table) in failed_ddl:
                    raise RuntimeError("DDL 执行失败")
                ph = ",".join(["%s"] * len(cols))
                col_sql = ",".join(f"`{c}`" for c in cols)
                sql = f"INSERT INTO `{dst}`.`{table}` ({col_sql}) VALUES ({ph})"
                loaded = 0
                batch: list[tuple[Any, ...]] = []
                path = dump_dir / t["file"]
                with gzip.open(path, "rt", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        vals = json.loads(line)
                        if json_cols:
                            vals = list(vals)
                            for i in json_cols:
                                if isinstance(vals[i], (dict, list)):
                                    vals[i] = json.dumps(vals[i], ensure_ascii=False)
                        batch.append(tuple(vals))
                        loaded += 1
                        if len(batch) >= 1000:
                            cur.executemany(sql, batch)
                            batch = []
                if batch:
                    cur.executemany(sql, batch)
                cur.execute(f"SELECT COUNT(*) FROM `{dst}`.`{table}`")
                cnt = int(cur.fetchone()[0])
                row.update({
                    "loaded_rows": loaded, "count_rows": cnt,
                    "file_bytes": path.stat().st_size if path.exists() else 0,
                    "ok": loaded == cnt == declared,
                    "elapsed_s": round(time.time() - ts, 2), "error": None,
                })
                total_declared += declared
                total_loaded += loaded
                total_count += cnt
            except Exception as exc:  # noqa: BLE001
                total_declared += declared
                row.update({
                    "loaded_rows": 0, "count_rows": 0, "ok": False,
                    "elapsed_s": round(time.time() - ts, 2), "error": str(exc)[:300],
                })
            if not row["ok"]:
                mismatches.append({k: row[k] for k in ("schema", "table", "declared_rows", "loaded_rows", "count_rows", "error")})
                print(f"[restore] FAIL {schema}.{table} declared={row['declared_rows']} loaded={row['loaded_rows']} count={row['count_rows']} err={row.get('error')}", flush=True)
            report["tables"].append(row)
        tables_ok = sum(1 for r in report["tables"] if r["ok"])
        report.update({
            "ddl_errors": ddl_errors[:20], "ddl_error_count": len(ddl_errors),
            "tables_total": len(manifest["tables"]), "tables_ok": tables_ok,
            "declared_rows": total_declared, "loaded_rows": total_loaded, "count_rows": total_count,
            "row_mismatch": mismatches, "elapsed_s": round(time.time() - t0, 2),
        })
        report["passed"] = bool(
            tables_ok == len(manifest["tables"]) and not mismatches
            and total_declared == total_loaded == total_count
            and report["backup_sha256"]["rc"] == 0
        )
        report["conclusion"] = "通过" if report["passed"] else "未通过"
    finally:
        dropped: dict[str, Any] = {}
        try:
            for dst in RESTORE_SCHEMAS.values():
                cur.execute(f"DROP DATABASE IF EXISTS `{dst}`")
                cur.execute(f"SHOW DATABASES LIKE '{dst}'")
                dropped[dst] = cur.fetchone() is None
            report["scratch_dropped"] = dropped
        except Exception as exc:  # noqa: BLE001
            report["scratch_dropped_error"] = str(exc)[:200]
        conn.close()
        report["finished_at"] = now_iso()
        out = Path(args.out)
        write_json(out, report)
        print(
            f"\n备份导入恢复校验完成 | {report.get('tables_ok')}/{report.get('tables_total')} 表 | "
            f"行 {report.get('declared_rows')} -> 导入 {report.get('count_rows')} | "
            f"耗时 {report.get('elapsed_s')}s | {report.get('conclusion')} | 证据 {out}",
            flush=True,
        )
    return 0 if report.get("passed") else 1


# ============================================================
# CLI
# ============================================================
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="准入测试 3.3 稳定性测试实测脚本（soak / drills / restore）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("soak", help="正常负载长稳 + 资源采样 + 错误日志审计")
    s.add_argument("--base", default=DEFAULT_BASE)
    s.add_argument("--web", default=DEFAULT_WEB)
    s.add_argument("--duration", type=float, default=1800.0, help="持续时长（秒），默认 1800")
    s.add_argument("--users", type=int, default=6, help="并发虚拟用户数（正常负载），默认 6")
    s.add_argument("--think", type=float, default=0.3, help="每请求后的思考时间（秒），默认 0.3")
    s.add_argument("--sample-interval", type=float, default=10.0, help="资源采样间隔（秒），默认 10")
    s.add_argument("--qa-every", type=float, default=180.0, help="AI 问答探测间隔（秒），默认 180")
    s.add_argument("--qa-first", type=float, default=20.0, help="首次 AI 问答探测延迟（秒），默认 20")
    s.add_argument("--qa-ask", dest="qa_ask", action="store_true", default=True)
    s.add_argument("--no-qa", dest="qa_ask", action="store_false")
    s.add_argument("--pid", type=int, default=None, help="后端 API 进程 pid（默认自动探测监听端口）")
    s.add_argument("--web-pid", type=int, default=None)
    s.add_argument("--out", default="data/log/stability/soak.json")

    d = sub.add_parser("drills", help="失效恢复演练")
    d.add_argument("--base", default=DEFAULT_BASE)
    d.add_argument("--api-pid", type=int, default=None)
    d.add_argument("--db-container", default=TDENGINE_CONTAINER)
    d.add_argument("--timeout", type=float, default=120.0, help="单个恢复等待上限（秒），默认 120")
    d.add_argument("--skip", default="", help="跳过某些演练，逗号分隔：restart,db,llm,backup")
    d.add_argument("--out", default="data/log/stability/recovery.json")

    r = sub.add_parser("restore", help="备份 dump 实际导入临时库校验（逐表行数比对，用完即删）")
    r.add_argument("--out", default="data/log/stability/restore.json")
    return ap


def main() -> int:
    args = build_parser().parse_args()
    if args.cmd == "soak":
        return asyncio.run(cmd_soak(args))
    if args.cmd == "drills":
        return asyncio.run(cmd_drills(args))
    if args.cmd == "restore":
        return cmd_restore(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
