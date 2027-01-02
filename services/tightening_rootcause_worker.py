# -*- coding: utf-8 -*-
"""services.tightening_rootcause_worker —— 拧紧判异根因分析后台生成与结果缓存。

职责
----
* 将待分析的判异（已落库异常或 CPK 判异快照）持久化到
  ``jac_tightening_rootcause_analysis``；
* 后台线程通过租约领取任务，调用现有只读计算单元
  ``services.tightening_rootcause.analyze()``（图谱 + PFMEA + LLM），把完整结果写入
  ``result_json``；
* 请求线程只做快速“读取缓存 / 入队 / 返回状态”，绝不调用大模型；
* LLM 失败时仍落盘确定性兜底结果，并按退避自动重试，达到上限后等待人工
  ``force`` 重新分析。

线程安全
--------
领取任务使用条件 UPDATE 租约（参考 ``services.notify_outbox``），多线程/多进程
同时运行也只会有 1 个 worker 处理同一异常。pytest 进程内默认不启动线程；
``JAC_TIGHTENING_RCA_ENABLED=0`` 可显式关闭；其余环境（包括 test 预览服务）默认开启。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import sys
import threading
import time
import uuid
from datetime import timedelta
from typing import Any

from core.api_errors import bad_param, not_found
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now, parse_time
from services import tightening_ids as tids
from services import tightening_rootcause as rca

logger = logging.getLogger("jac_s800.services.tightening_rootcause_worker")

__all__ = [
    "compute_input_hash",
    "enqueue_anomaly",
    "enqueue_payload",
    "get_or_enqueue",
    "get_analysis",
    "process_pending",
    "backfill_active",
    "queue_stats",
    "start_worker",
    "stop_worker",
]

_COLS = (
    "anomaly_id, dedupe_key, serial, metric, rule_code, input_hash, snapshot_json, "
    "status, result_json, llm_status, llm_error, model, attempts, next_retry_at, "
    "locked_by, locked_at, started_at, generated_at, created_at, updated_at"
)

_DEFAULT_MAX_ATTEMPTS = 3
_RETRY_DELAYS = (60, 300)
_DEFAULT_LEASE_SECONDS = 900.0
_DEFAULT_WORKER_INTERVAL = 3.0
_DEFAULT_WORKERS = 2
_BACKFILL_INTERVAL = 300.0

_worker_threads: list[threading.Thread] = []
_stop_event = threading.Event()
_worker_lock = threading.Lock()


# ============================================================
# 小工具
# ============================================================
def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _clip(value: Any, limit: int) -> str:
    text = _s(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _max_attempts() -> int:
    raw = os.environ.get("JAC_TIGHTENING_RCA_MAX_ATTEMPTS")
    n = _int(raw, _DEFAULT_MAX_ATTEMPTS)
    return max(1, min(n, 10))


def _lease_seconds() -> float:
    try:
        return max(30.0, float(os.environ.get("JAC_TIGHTENING_RCA_LEASE_SECONDS") or _DEFAULT_LEASE_SECONDS))
    except (TypeError, ValueError):
        return _DEFAULT_LEASE_SECONDS


def _worker_interval() -> float:
    try:
        return max(1.0, float(os.environ.get("JAC_TIGHTENING_RCA_WORKER_INTERVAL") or _DEFAULT_WORKER_INTERVAL))
    except (TypeError, ValueError):
        return _DEFAULT_WORKER_INTERVAL


def _worker_count() -> int:
    n = _int(os.environ.get("JAC_TIGHTENING_RCA_WORKERS"), _DEFAULT_WORKERS)
    return max(1, min(n, 4))


def _worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"[:64]


def _rule_key(rule_code: Any) -> str:
    code = _s(rule_code).upper()
    for prefix in ("SUP-SPC-", "SUP-", "SPC-"):
        if code.startswith(prefix):
            return code[len(prefix):]
    return code


def _derive_dedupe_key(anomaly: dict[str, Any]) -> str:
    existing = _s(anomaly.get("dedupeKey"))
    if existing:
        return existing
    start = anomaly.get("startTs") or anomaly.get("windowStart") or anomaly.get("endTs") or now()
    return tids.dedupe_key_for(
        _s(anomaly.get("serial")),
        _s(anomaly.get("metric")),
        _rule_key(anomaly.get("ruleCode") or anomaly.get("ruleName")),
        start,
    )


def _derive_anomaly_id(anomaly: dict[str, Any]) -> str:
    aid = _s(anomaly.get("anomalyId"))
    if aid:
        return aid
    dedupe = _derive_dedupe_key(anomaly)
    return tids.anomaly_id_for(dedupe) if dedupe else ""


def compute_input_hash(anomaly: dict[str, Any]) -> str:
    """只对判异关键字段做指纹；忽略 updated_at/ticket/alarm 变更避免无谓重算。"""
    fields = (
        "serial", "metric", "ruleCode", "ruleName", "level",
        "startTs", "endTs", "windowStart", "windowEnd",
        "peakValue", "threshold", "pointCount", "indices", "jobNos",
    )
    payload = {key: anomaly.get(key) for key in fields}
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()


def _normalize_resolved(anomaly: dict[str, Any]) -> dict[str, Any]:
    out = dict(anomaly or {})
    dedupe = _derive_dedupe_key(out)
    if dedupe and not _s(out.get("dedupeKey")):
        out["dedupeKey"] = dedupe
    aid = _s(out.get("anomalyId")) or _derive_anomaly_id(out)
    if not aid:
        raise bad_param("无法生成判异异常编号", hint="请传 anomalyId / dedupeKey 或完整的判异快照")
    out["anomalyId"] = aid
    return out


# ============================================================
# 行读取与 DTO
# ============================================================
def _load_row(anomaly_id: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        f"SELECT {_COLS} FROM jac_tightening_rootcause_analysis WHERE anomaly_id=%s",
        [_s(anomaly_id)],
    )


def _parse_result(raw: Any) -> dict[str, Any] | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _row_view(row: dict[str, Any]) -> dict[str, Any]:
    aid = _s(row.get("anomaly_id"))
    status = _s(row.get("status")) or "pending"
    result = _parse_result(row.get("result_json"))
    return {
        "anomalyId": aid,
        "status": status,
        "hasResult": result is not None,
        "result": result,
        "llmStatus": _s(row.get("llm_status")) or None,
        "error": _s(row.get("llm_error")) or None,
        "attempts": int(row.get("attempts") or 0),
        "queuedAt": fmt_time(row.get("created_at")) if row.get("created_at") else None,
        "startedAt": fmt_time(row.get("started_at")) if row.get("started_at") else None,
        "generatedAt": fmt_time(row.get("generated_at")) if row.get("generated_at") else None,
        "updatedAt": fmt_time(row.get("updated_at")) if row.get("updated_at") else None,
        "nextRetryAt": fmt_time(row.get("next_retry_at")) if row.get("next_retry_at") else None,
    }


def _snapshot_json(anomaly: dict[str, Any]) -> str:
    return json.dumps(anomaly, ensure_ascii=False, default=str)


# ============================================================
# 入队 / 查询
# ============================================================
def _enqueue_resolved(anomaly: dict[str, Any], *, force: bool = False) -> tuple[dict[str, Any], str]:
    item = _normalize_resolved(anomaly)
    aid = item["anomalyId"]
    h = compute_input_hash(item)
    dedupe = _clip(_s(item.get("dedupeKey")), 160)
    serial = _clip(_s(item.get("serial")), 64)
    metric = _clip(_s(item.get("metric")), 32)
    rule_code = _clip(_s(item.get("ruleCode")), 32)
    snap = _snapshot_json(item)
    at = now()

    existing = _load_row(aid)
    if existing and not force and _s(existing.get("input_hash")) == h:
        # 同指纹：已有结果直接复用；还没处理完的保持队列状态
        return _row_view(existing), "skipped"

    if existing:
        dao_base.execute(
            "UPDATE jac_tightening_rootcause_analysis SET "
            "dedupe_key=%s, serial=%s, metric=%s, rule_code=%s, input_hash=%s, snapshot_json=%s, "
            "status='pending', llm_status='', llm_error=NULL, attempts=0, next_retry_at=NULL, "
            "locked_by='', locked_at=NULL, started_at=NULL, updated_at=%s "
            "WHERE anomaly_id=%s",
            [dedupe, serial, metric, rule_code, h, snap, at, aid],
        )
    else:
        try:
            dao_base.execute(
                "INSERT INTO jac_tightening_rootcause_analysis "
                "(anomaly_id, dedupe_key, serial, metric, rule_code, input_hash, snapshot_json, "
                " status, attempts, created_at, updated_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,'pending',0,%s,%s)",
                [aid, dedupe, serial, metric, rule_code, h, snap, at, at],
            )
        except Exception:  # noqa: BLE001 - 并发插入时退回更新
            existing = _load_row(aid)
            if not existing:
                raise
            if _s(existing.get("input_hash")) == h and not force:
                return _row_view(existing), "skipped"
            dao_base.execute(
                "UPDATE jac_tightening_rootcause_analysis SET "
                "dedupe_key=%s, serial=%s, metric=%s, rule_code=%s, input_hash=%s, snapshot_json=%s, "
                "status='pending', llm_status='', llm_error=NULL, attempts=0, next_retry_at=NULL, "
                "locked_by='', locked_at=NULL, started_at=NULL, updated_at=%s "
                "WHERE anomaly_id=%s",
                [dedupe, serial, metric, rule_code, h, snap, at, aid],
            )
    row = _load_row(aid)
    return (_row_view(row) if row else {
        "anomalyId": aid, "status": "pending", "hasResult": False, "result": None,
        "llmStatus": None, "error": None, "attempts": 0,
        "queuedAt": fmt_time(at), "startedAt": None, "generatedAt": None,
        "updatedAt": fmt_time(at), "nextRetryAt": None,
    }), "queued"


def enqueue_anomaly(
    anomaly_id: str,
    *,
    snapshot: dict[str, Any] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """把一条已落库异常（或带快照的判异）加入后台队列（幂等）。"""
    aid = _s(anomaly_id)
    if not aid:
        raise bad_param("缺少 anomalyId")
    raw = dict(snapshot or {})
    raw["anomalyId"] = aid
    anomaly = rca.resolve_anomaly(raw)
    anomaly["anomalyId"] = aid
    view, _ = _enqueue_resolved(anomaly, force=force)
    return view


def enqueue_payload(payload: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
    """按请求快照入队（不调用 LLM）。"""
    anomaly = rca.resolve_anomaly(payload if isinstance(payload, dict) else {})
    view, _ = _enqueue_resolved(anomaly, force=force)
    return view


def get_analysis(anomaly_id: str) -> dict[str, Any] | None:
    """读取已缓存状态/结论；不存在返回 None。"""
    aid = _s(anomaly_id)
    if not aid:
        raise bad_param("缺少 anomalyId")
    row = _load_row(aid)
    return _row_view(row) if row else None


def get_or_enqueue(payload: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
    """快速入口：有同指纹结果直接返回；否则仅入队并返回 pending（不调用 LLM）。"""
    anomaly = rca.resolve_anomaly(payload if isinstance(payload, dict) else {})
    anomaly = _normalize_resolved(anomaly)
    aid = anomaly["anomalyId"]
    h = compute_input_hash(anomaly)
    existing = _load_row(aid)
    if existing and not force and _s(existing.get("input_hash")) == h:
        # 用户点击触发的查询：若该任务已在 pending 队列里，刷新 updated_at，
        # 让 worker 优先处理这个交互任务（历史上大量回填任务可能排在前面）。
        if _s(existing.get("status")) == "pending":
            try:
                dao_base.execute(
                    "UPDATE jac_tightening_rootcause_analysis SET updated_at=%s "
                    "WHERE anomaly_id=%s AND status='pending'",
                    [now(), aid],
                )
                existing = _load_row(aid) or existing
            except Exception:  # noqa: BLE001 - 刷新优先级失败不影响返回缓存状态
                logger.debug("刷新根因任务优先级失败 | anomaly_id=%s", aid, exc_info=True)
        view = _row_view(existing)
        # 结果损坏（status=ready 但没有可解析结果）时重新入队
        if view.get("status") == "ready" and not view.get("hasResult"):
            view, _ = _enqueue_resolved(anomaly, force=True)
        return view
    view, _ = _enqueue_resolved(anomaly, force=force)
    return view


# ============================================================
# 后台执行
# ============================================================
def _claim(anomaly_id: str, worker: str, at, lease_cutoff, max_attempts: int) -> bool:
    affected = dao_base.execute(
        "UPDATE jac_tightening_rootcause_analysis SET "
        "status='running', locked_by=%s, locked_at=%s, started_at=%s, "
        "attempts=attempts+1, updated_at=%s "
        "WHERE anomaly_id=%s AND ("
        " status='pending'"
        " OR (status='failed' AND attempts < %s AND (next_retry_at IS NULL OR next_retry_at <= %s))"
        " OR (status='running' AND (locked_at IS NULL OR locked_at < %s))"
        ")",
        [worker, at, at, at, anomaly_id, max_attempts, at, lease_cutoff],
    )
    return int(affected or 0) == 1


def _mark_ready(
    anomaly_id: str,
    worker: str,
    result: dict[str, Any],
    at,
) -> None:
    result_json = json.dumps(result, ensure_ascii=False, default=str)
    gen_at = parse_time(result.get("generatedAt")) or at
    dao_base.execute(
        "UPDATE jac_tightening_rootcause_analysis SET "
        "status='ready', result_json=%s, llm_status='ok', llm_error=NULL, model=%s, "
        "next_retry_at=NULL, locked_by='', locked_at=NULL, generated_at=%s, updated_at=%s "
        "WHERE anomaly_id=%s AND locked_by=%s",
        [
            result_json,
            _clip(_s(result.get("model")), 64),
            gen_at,
            at,
            anomaly_id,
            worker,
        ],
    )


def _mark_failed(
    anomaly_id: str,
    worker: str,
    result: dict[str, Any] | None,
    attempts: int,
    error: str,
    at,
) -> str:
    max_attempts = _max_attempts()
    if attempts < max_attempts:
        delay = _RETRY_DELAYS[min(max(attempts - 1, 0), len(_RETRY_DELAYS) - 1)]
        next_at = at + timedelta(seconds=delay)
    else:
        next_at = None
    result_json = json.dumps(result, ensure_ascii=False, default=str) if isinstance(result, dict) else None
    model = _clip(_s((result or {}).get("model")), 64) if isinstance(result, dict) else ""
    gen_raw = (result or {}).get("generatedAt") if isinstance(result, dict) else None
    gen_at = parse_time(gen_raw) if gen_raw else None
    llm_error = _clip(error, 512) or None
    dao_base.execute(
        "UPDATE jac_tightening_rootcause_analysis SET "
        "status='failed', result_json=COALESCE(%s, result_json), llm_status=%s, "
        "llm_error=%s, model=%s, next_retry_at=%s, locked_by='', locked_at=NULL, "
        "generated_at=COALESCE(%s, generated_at), updated_at=%s "
        "WHERE anomaly_id=%s AND locked_by=%s",
        [
            result_json,
            "fallback" if isinstance(result, dict) else "",
            llm_error,
            model,
            next_at,
            gen_at,
            at,
            anomaly_id,
            worker,
        ],
    )
    return str(next_at) if next_at else ""


def _execute_row(row: dict[str, Any], *, llm: Any = None) -> dict[str, Any]:
    aid = _s(row.get("anomaly_id"))
    snapshot = dao_base.payload_of(row.get("snapshot_json"), {})
    if not isinstance(snapshot, dict):
        snapshot = {}
    payload = dict(snapshot)
    payload["anomalyId"] = aid
    return rca.analyze(payload, llm=llm)


def process_pending(
    *,
    limit: int = 1,
    llm: Any = None,
    now_at=None,
) -> dict[str, Any]:
    """领取并处理至多 ``limit`` 条队列任务（供 worker/测试/预热脚本直接调用）。"""
    at = now_at or now()
    lease_cutoff = at - timedelta(seconds=_lease_seconds())
    max_attempts = _max_attempts()
    lim = max(1, min(int(limit or 1), 200))
    candidates = dao_base.query(
        f"SELECT {_COLS} FROM jac_tightening_rootcause_analysis WHERE ("
        " status='pending'"
        " OR (status='failed' AND attempts < %s AND (next_retry_at IS NULL OR next_retry_at <= %s))"
        " OR (status='running' AND (locked_at IS NULL OR locked_at < %s))"
        ") ORDER BY CASE WHEN status='pending' THEN 0 ELSE 1 END, "
        "CASE WHEN status='pending' THEN updated_at END DESC, "
        "updated_at ASC, anomaly_id ASC",
        [max_attempts, at, lease_cutoff],
        limit=lim,
    )
    worker = _worker_id()
    ready = failed = processed = 0
    details: list[dict[str, Any]] = []
    for row in candidates:
        aid = _s(row.get("anomaly_id"))
        if not aid or not _claim(aid, worker, at, lease_cutoff, max_attempts):
            continue
        attempts = _int(row.get("attempts"), 0) + 1
        processed += 1
        try:
            result = _execute_row(row, llm=llm)
            if isinstance(result, dict) and result.get("llmStatus") == "ok":
                _mark_ready(aid, worker, result, at)
                ready += 1
                details.append({"anomalyId": aid, "status": "ready", "attempts": attempts})
            else:
                err = ""
                if isinstance(result, dict):
                    err = _s(result.get("llmError")) or "大模型生成失败，已保存兜底结论"
                _mark_failed(aid, worker, result if isinstance(result, dict) else None, attempts, err, at)
                failed += 1
                details.append({"anomalyId": aid, "status": "failed", "attempts": attempts})
        except Exception as exc:  # noqa: BLE001 - 不能把 worker 打崩
            err = f"{type(exc).__name__}: {exc}"
            logger.warning("根因分析后台任务异常 | anomaly_id=%s attempts=%d err=%s", aid, attempts, err)
            try:
                _mark_failed(aid, worker, None, attempts, err, at)
            except Exception:  # noqa: BLE001
                logger.exception("根因分析失败状态回写失败 | anomaly_id=%s", aid)
            failed += 1
            details.append({"anomalyId": aid, "status": "failed", "attempts": attempts, "error": _clip(err, 200)})
    return {
        "scanned": len(candidates),
        "processed": processed,
        "ready": ready,
        "failed": failed,
        "details": details,
    }


def backfill_active(*, limit: int = 200) -> dict[str, Any]:
    """把 active 拧紧异常中缺少/过期分析的自动加入队列（幂等）。"""
    lim = max(1, min(int(limit or 200), 1000))
    rows = dao_base.query(
        "SELECT anomaly_id FROM jac_tightening_anomaly WHERE status='active' "
        "ORDER BY updated_at DESC, anomaly_id ASC",
        limit=lim,
    )
    queued = skipped = failed = 0
    for row in rows:
        aid = _s(row.get("anomaly_id"))
        if not aid:
            continue
        try:
            anomaly = rca.resolve_anomaly({"anomalyId": aid})
            _, action = _enqueue_resolved(anomaly, force=False)
            if action == "queued":
                queued += 1
            else:
                skipped += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            logger.warning("根因分析回填入队失败 | anomaly_id=%s err=%s", aid, exc)
    return {"total": len(rows), "queued": queued, "skipped": skipped, "failed": failed}


def queue_stats() -> dict[str, Any]:
    """队列状态汇总 + 未完成任务列表（供后台脚本/运维检查）。"""
    counts = {"pending": 0, "running": 0, "ready": 0, "failed": 0}
    try:
        rows = dao_base.query(
            "SELECT status, COUNT(*) AS n FROM jac_tightening_rootcause_analysis GROUP BY status"
        )
        for row in rows:
            key = _s(row.get("status"))
            if key in counts:
                counts[key] = _int(row.get("n"), 0)
        pending = dao_base.query(
            "SELECT anomaly_id, serial, metric, rule_code, status, attempts, updated_at, "
            "next_retry_at, llm_error FROM jac_tightening_rootcause_analysis "
            "WHERE status IN ('pending','running','failed') "
            "ORDER BY updated_at DESC, anomaly_id ASC",
            limit=100,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": _clip(exc, 300), "counts": counts, "pending": []}
    return {
        "ok": True,
        "counts": counts,
        "total": sum(counts.values()),
        "pending": [
            {
                "anomalyId": _s(r.get("anomaly_id")),
                "serial": _s(r.get("serial")),
                "metric": _s(r.get("metric")),
                "ruleCode": _s(r.get("rule_code")),
                "status": _s(r.get("status")),
                "attempts": _int(r.get("attempts"), 0),
                "updatedAt": fmt_time(r.get("updated_at")),
                "nextRetryAt": fmt_time(r.get("next_retry_at")) if r.get("next_retry_at") else None,
                "error": _s(r.get("llm_error")) or None,
            }
            for r in pending
        ],
    }


# ============================================================
# 后台线程
# ============================================================
def _worker_enabled() -> bool:
    if "pytest" in sys.modules:
        return False
    raw = os.environ.get("JAC_TIGHTENING_RCA_ENABLED")
    if raw is not None:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    # 预览/测试环境也默认开启：根因结果需要预先落库，点击才能秒开
    return True


def _worker_loop(index: int) -> None:
    interval = _worker_interval()
    logger.info("拧紧根因分析后台线程启动 | index=%d interval=%.1fs", index, interval)
    last_backfill = 0.0
    while not _stop_event.is_set():
        processed = 0
        try:
            mono = time.monotonic()
            if index == 0 and (not last_backfill or mono - last_backfill >= _BACKFILL_INTERVAL):
                try:
                    bf = backfill_active(limit=200)
                    last_backfill = mono
                    if bf.get("total"):
                        logger.info(
                            "拧紧根因分析回填 | total=%s queued=%s skipped=%s failed=%s",
                            bf.get("total"), bf.get("queued"), bf.get("skipped"), bf.get("failed"),
                        )
                except Exception:  # noqa: BLE001
                    logger.warning("拧紧根因分析回填失败（不影响消费）", exc_info=False)
            summary = process_pending(limit=1)
            processed = int(summary.get("processed") or 0)
            if processed:
                logger.info(
                    "拧紧根因分析后台处理 | processed=%s ready=%s failed=%s details=%s",
                    processed, summary.get("ready"), summary.get("failed"), summary.get("details"),
                )
        except Exception:  # noqa: BLE001
            logger.warning("拧紧根因分析后台轮询异常（忽略）", exc_info=False)
        if not processed:
            _stop_event.wait(interval)
        else:
            time.sleep(0.1)


def start_worker() -> dict[str, Any]:
    """启动后台生成线程（幂等；pytest 下默认关闭）。"""
    global _worker_threads
    if not _worker_enabled():
        return {"started": False, "reason": "disabled"}
    with _worker_lock:
        alive = [t for t in _worker_threads if t is not None and t.is_alive()]
        if alive:
            _worker_threads = alive
            return {"started": False, "reason": "already_running", "workers": len(alive)}
        _stop_event.clear()
        count = _worker_count()
        threads: list[threading.Thread] = []
        for idx in range(count):
            t = threading.Thread(
                target=_worker_loop,
                args=(idx,),
                name=f"tightening-rca-{idx + 1}",
                daemon=True,
            )
            t.start()
            threads.append(t)
        _worker_threads = threads
        return {"started": True, "workers": count, "interval": _worker_interval()}


def stop_worker() -> None:
    global _worker_threads
    _stop_event.set()
    with _worker_lock:
        threads = list(_worker_threads)
        _worker_threads = []
    for thread in threads:
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
