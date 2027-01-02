# -*- coding: utf-8 -*-
"""services.tightening_gateway —— ToolsNet 只读查询的统一保护层。

所有对 ToolsNet 的实时查询必须经过这里，解决 TS-04：

* 进程内并发信号量 + 令牌桶，限制同时/每秒查询数；
* 全局分钟预算表（``jac_toolsnet_budget``），多 worker 共享上限；
* 相同查询的 single-flight 合并，避免并发缓存击穿；
* 连续失败熔断，熔断期间由上层降级到本地快照；
* 查询审计（``jac_tightening_query_audit``），不记录敏感参数值。

不修改 ``skills._shared.toolsnet_db`` 的只读守卫与连接策略，只在其外层加保护。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Sequence

from dao import base as dao_base
from routes.api_v1.envelope import now
from skills._shared import toolsnet_db as tn

logger = logging.getLogger("jac_s800.tightening_gateway")

POLICY_FILE = Path(__file__).resolve().parents[1] / "conf" / "tightening_read_policy.json"

__all__ = [
    "ToolsNetGatewayError",
    "ToolsNetBudgetExceeded",
    "ToolsNetCircuitOpen",
    "ToolsNetLiveDisabled",
    "policy",
    "query",
    "query_all",
    "query_one",
    "reset_runtime",
    "audit_stats",
]


class ToolsNetGatewayError(tn.ToolsNetError):
    """网关拒绝/保护性错误（不是 SQL 语法错误）。"""


class ToolsNetBudgetExceeded(ToolsNetGatewayError):
    pass


class ToolsNetCircuitOpen(ToolsNetGatewayError):
    pass


class ToolsNetLiveDisabled(ToolsNetGatewayError):
    pass


@lru_cache(maxsize=1)
def _load_policy_cached(mtime: float) -> dict[str, Any]:
    try:
        with POLICY_FILE.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def policy() -> dict[str, Any]:
    try:
        mtime = POLICY_FILE.stat().st_mtime
    except OSError:
        mtime = 0
    data = dict(_load_policy_cached(mtime))
    defaults = {
        "maxConcurrent": 2,
        "maxQps": 2,
        "queryTimeoutSeconds": 10,
        "maxRows": 20000,
        "maxWindowHours": 8784,
        "singleFlightTtlSeconds": 15,
        "circuitFailureThreshold": 5,
        "circuitOpenSeconds": 120,
        "audit": True,
        "globalBudgetTable": True,
    }
    for key, value in defaults.items():
        data.setdefault(key, value)
    return data


class _TokenBucket:
    def __init__(self, rate: float):
        self.rate = max(0.1, float(rate))
        self.capacity = max(1.0, self.rate)
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self.lock = threading.Lock()

    def acquire(self, timeout: float = 1.5) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            with self.lock:
                now_m = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now_m - self.updated) * self.rate)
                self.updated = now_m
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)


class _State:
    def __init__(self):
        self.lock = threading.Lock()
        self.sem: threading.BoundedSemaphore | None = None
        self.sem_size = 0
        self.bucket: _TokenBucket | None = None
        self.failures = 0
        self.open_until = 0.0
        self.singleflight: dict[str, dict[str, Any]] = {}

    def semaphore(self, size: int) -> threading.BoundedSemaphore:
        with self.lock:
            if self.sem is None or self.sem_size != size:
                self.sem = threading.BoundedSemaphore(size)
                self.sem_size = size
            return self.sem

    def bucket_for(self, qps: float) -> _TokenBucket:
        with self.lock:
            if self.bucket is None or abs(self.bucket.rate - qps) > 1e-6:
                self.bucket = _TokenBucket(qps)
            return self.bucket


_state = _State()


def reset_runtime() -> None:
    """测试用：清空单飞/熔断状态。"""
    global _state
    _state = _State()


def _live_allowed() -> bool:
    raw = (os.environ.get("JAC_TOOLSNET_LIVE") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _check_circuit() -> None:
    if _state.open_until and time.monotonic() < _state.open_until:
        raise ToolsNetCircuitOpen("ToolsNet 读取熔断中，页面已切换到本地快照")
    if _state.open_until and time.monotonic() >= _state.open_until:
        _state.open_until = 0.0
        _state.failures = 0


def _record_failure() -> None:
    pol = policy()
    with _state.lock:
        _state.failures += 1
        if _state.failures >= int(pol.get("circuitFailureThreshold") or 5):
            _state.open_until = time.monotonic() + int(pol.get("circuitOpenSeconds") or 120)
            logger.warning("ToolsNet 熔断打开 | failures=%d open_seconds=%s",
                           _state.failures, pol.get("circuitOpenSeconds"))


def _record_success() -> None:
    with _state.lock:
        _state.failures = 0
        _state.open_until = 0.0


def _minute_budget_acquire() -> None:
    pol = policy()
    if not pol.get("globalBudgetTable", True):
        return
    limit = max(1, int(float(pol.get("maxQps") or 2) * 60))
    minute_key = now().strftime("%Y-%m-%d %H:%M")
    try:
        with dao_base.transaction() as cur:
            cur.execute(
                "SELECT used FROM jac_toolsnet_budget WHERE minute_key=%s FOR UPDATE",
                (minute_key,),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    "INSERT INTO jac_toolsnet_budget (minute_key, used, updated_at) "
                    "VALUES (%s, 1, %s)",
                    (minute_key, now()),
                )
                return
            used = int(row.get("used") or 0)
            if used >= limit:
                raise ToolsNetBudgetExceeded(
                    f"ToolsNet 本分钟查询预算已用尽（{used}/{limit}），请稍后再试或使用快照"
                )
            cur.execute(
                "UPDATE jac_toolsnet_budget SET used=used+1, updated_at=%s WHERE minute_key=%s",
                (now(), minute_key),
            )
    except ToolsNetBudgetExceeded:
        raise
    except Exception:  # noqa: BLE001 - 预算表故障不能阻断业务，退化为进程内限流
        logger.warning("ToolsNet 全局预算表不可用，退化为进程内限流", exc_info=False)


def _audit(*, caller: str, template: str, serial: str, start: Any, end: Any,
           rows: int, elapsed_ms: float, outcome: str, detail: str = "") -> None:
    if not policy().get("audit", True):
        return
    try:
        dao_base.execute(
            "INSERT INTO jac_tightening_query_audit "
            "(at, caller, template, serial, window_start, window_end, rows_returned, "
            " elapsed_ms, outcome, source, detail) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'live', %s)",
            [
                now(), (caller or "")[:64], (template or "")[:64], (serial or "")[:64],
                _dt_or_none(start), _dt_or_none(end), int(rows or 0), int(elapsed_ms or 0),
                outcome[:16], (detail or "")[:255],
            ],
        )
    except Exception:  # noqa: BLE001
        logger.debug("写入 ToolsNet 查询审计失败", exc_info=False)


def _dt_or_none(value: Any):
    if value is None or value == "":
        return None
    if hasattr(value, "hour"):
        return value
    try:
        from routes.api_v1.envelope import parse_time

        return parse_time(value)
    except Exception:  # noqa: BLE001
        return None


def _query_key(sql: str, params: Sequence[Any] | None, limit: int | None) -> str:
    raw = sql + "\x1f" + repr(list(params or ())) + "\x1f" + str(limit)
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()


def _single_flight(key: str, fn: Callable[[], Any], ttl: float) -> Any:
    now_m = time.monotonic()
    with _state.lock:
        entry = _state.singleflight.get(key)
        if entry is None or (entry.get("exp") and entry["exp"] <= now_m and entry["event"].is_set()):
            ev = threading.Event()
            entry = {"event": ev, "exp": 0.0, "result": None, "error": None}
            _state.singleflight[key] = entry
            owner = True
        else:
            owner = False
    if owner:
        try:
            result = fn()
        except BaseException as exc:  # noqa: BLE001
            entry["result"] = None
            entry["error"] = exc
            entry["event"].set()
            with _state.lock:
                if _state.singleflight.get(key) is entry:
                    _state.singleflight.pop(key, None)
            raise
        entry["result"] = result
        entry["event"].set()
        with _state.lock:
            if _state.singleflight.get(key) is entry:
                _state.singleflight.pop(key, None)
        return result
    if not entry["event"].wait(timeout=max(2.0, float(policy().get("queryTimeoutSeconds") or 10) + 2)):
        raise ToolsNetGatewayError("等待同类 ToolsNet 查询超时")
    if entry.get("error") is not None:
        raise entry["error"]
    return entry.get("result")

def _run(
    sql: str,
    params: Sequence[Any] | None,
    *,
    limit: int | None,
    fetch: str,
    caller: str = "",
    template: str = "",
    serial: str = "",
    start: Any = None,
    end: Any = None,
    allow_live: bool = True,
) -> Any:
    if not allow_live or not _live_allowed():
        raise ToolsNetLiveDisabled("实时回源已关闭，仅使用本地快照")
    pol = policy()
    _check_circuit()
    started = time.perf_counter()
    try:
        _minute_budget_acquire()
        sem = _state.semaphore(max(1, int(pol.get("maxConcurrent") or 2)))
        bucket = _state.bucket_for(float(pol.get("maxQps") or 2))
        if not bucket.acquire(timeout=1.5):
            raise ToolsNetBudgetExceeded("ToolsNet 查询过于频繁，请稍后再试")
        if not sem.acquire(timeout=1.5):
            raise ToolsNetBudgetExceeded("ToolsNet 并发查询已达上限，请稍后再试")
        try:
            max_rows = int(pol.get("maxRows") or 20000)
            if fetch == "all":
                result = tn.query_all(sql, params)
            elif fetch == "one":
                result = tn.query_one(sql, params)
            else:
                result = tn.query(sql, params, limit=limit if limit is not None else max_rows)
        finally:
            sem.release()
        _record_success()
        rows = len(result) if isinstance(result, list) else (1 if result else 0)
        _audit(caller=caller, template=template, serial=serial, start=start, end=end,
               rows=rows, elapsed_ms=(time.perf_counter() - started) * 1000,
               outcome="ok", detail=f"limit={limit}")
        return result
    except (ToolsNetBudgetExceeded, ToolsNetCircuitOpen, ToolsNetLiveDisabled) as exc:
        _audit(caller=caller, template=template, serial=serial, start=start, end=end,
               rows=0, elapsed_ms=(time.perf_counter() - started) * 1000,
               outcome="budget" if isinstance(exc, ToolsNetBudgetExceeded) else "circuit",
               detail=str(exc))
        raise
    except Exception as exc:  # noqa: BLE001
        _record_failure()
        _audit(caller=caller, template=template, serial=serial, start=start, end=end,
               rows=0, elapsed_ms=(time.perf_counter() - started) * 1000,
               outcome="error", detail=f"{type(exc).__name__}")
        raise


def query(sql: str, params: Sequence[Any] | None = None, *, limit: int | None = None, **meta: Any):
    key = _query_key(sql, params, limit)
    return _single_flight(
        key,
        lambda: _run(sql, params, limit=limit, fetch="query", **meta),
        float(policy().get("singleFlightTtlSeconds") or 15),
    )


def query_all(sql: str, params: Sequence[Any] | None = None, **meta: Any):
    key = _query_key(sql, params, None)
    return _single_flight(
        key,
        lambda: _run(sql, params, limit=None, fetch="all", **meta),
        float(policy().get("singleFlightTtlSeconds") or 15),
    )


def query_one(sql: str, params: Sequence[Any] | None = None, **meta: Any):
    key = _query_key(sql, params, 1)
    return _single_flight(
        key,
        lambda: _run(sql, params, limit=1, fetch="one", **meta),
        float(policy().get("singleFlightTtlSeconds") or 15),
    )


def audit_stats(days: int = 7) -> dict[str, Any]:
    """近 N 天查询审计汇总（评估读取频率用）。"""
    from datetime import timedelta

    since = now() - timedelta(days=max(1, int(days or 7)))
    row = dao_base.query_one(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN outcome='ok' THEN 1 ELSE 0 END) AS ok, "
        "SUM(CASE WHEN outcome='error' THEN 1 ELSE 0 END) AS errors, "
        "SUM(CASE WHEN outcome IN ('budget','circuit') THEN 1 ELSE 0 END) AS blocked, "
        "AVG(elapsed_ms) AS avg_ms, MAX(rows_returned) AS max_rows "
        "FROM jac_tightening_query_audit WHERE at>=%s",
        [since],
    ) or {}
    return {
        "days": int(days),
        "since": since.strftime("%Y-%m-%d %H:%M:%S"),
        "total": int(row.get("total") or 0),
        "ok": int(row.get("ok") or 0),
        "errors": int(row.get("errors") or 0),
        "blocked": int(row.get("blocked") or 0),
        "avgMs": round(float(row.get("avg_ms") or 0), 2),
        "maxRows": int(row.get("max_rows") or 0),
    }
