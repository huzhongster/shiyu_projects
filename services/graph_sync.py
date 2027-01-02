# -*- coding: utf-8 -*-
"""services.graph_sync —— PFMEA 事实表 → Neo4j ``TighteningFailureMode`` 的 outbox 同步。

写入只使用**参数化 Cypher + 固定标签/关系白名单**，不接受外部 Cypher 文本：

* upsert: ``MERGE (n:TighteningFailureMode {id: $id})``，更新 ``mode / dim / rpn / origin``；
  按 ``equipment_id`` 匹配 ``TighteningTool``（``uid`` 或 ``name``），重建
  ``AFFECTS`` 关系；
* delete: ``MATCH (n:TighteningFailureMode {id: $id}) DETACH DELETE n``。

outbox 表 ``jac_fmea_graph_sync`` 每条 ``fm_id`` 一行，由 ``services.fmea`` 在
事务内写入；本模块失败时记录 ``attempts/last_error`` 并留给后台重试，不阻断
PFMEA 主流程。Neo4j 不可用时只标记失败，知识图谱接口仍可正常工作。
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from typing import Any

from core.api_errors import store_unavailable
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now
from skills._shared import jac_graph

logger = logging.getLogger("jac_s800.graph_sync")

__all__ = ["sync_one", "sync_now", "process_pending", "outbox_stats", "start_worker", "stop_worker"]

_MAX_ATTEMPTS = 5
_WORKER_INTERVAL = 15.0
_worker_thread: threading.Thread | None = None
_stop_event = threading.Event()
_worker_lock = threading.Lock()

_OUTBOX_COLS = "fm_id, desired_op, status, attempts, last_error, created_at, updated_at, synced_at"


def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _now_s() -> str:
    return fmt_time(now())


def _upsert_failure_mode(fm_id: str, rec: dict[str, Any]) -> None:
    """参数化 upsert 失效模式节点并重建设备 AFFECTS 关系。"""
    cy = (
        "MERGE (n:TighteningFailureMode {id: $id}) "
        "SET n.mode = $mode, n.dim = $dim, n.rpn = $rpn, n.origin = $origin, "
        "    n.process = $process, n.updated_at = $updated_at "
        "RETURN n.id AS id"
    )
    params = {
        "id": fm_id,
        "mode": _s(rec.get("failure_mode") or rec.get("mode")),
        "dim": _s(rec.get("dim_category") or rec.get("dim")),
        "rpn": int(rec.get("rpn") or 0),
        "origin": _s(rec.get("origin")) or "manual",
        "process": _s(rec.get("process_name") or rec.get("process")),
        "updated_at": _now_s(),
    }
    equipment = _s(rec.get("equipment_id") or rec.get("equipment"))
    with jac_graph.session() as s:
        s.run(cy, **params).consume()
        # 重建关系前先清掉旧 AFFECTS，避免设备变更后残留悬挂关系
        s.run(
            "MATCH (n:TighteningFailureMode {id: $id})-[r:AFFECTS]->(:TighteningTool) "
            "DELETE r",
            id=fm_id,
        ).consume()
        if equipment:
            eq_cy = (
                "MATCH (n:TighteningFailureMode {id: $id}) "
                "MATCH (e:TighteningTool) WHERE e.serial = $eq OR e.uid = $eq OR e.name = $eq "
                "WITH n, e LIMIT 1 "
                "MERGE (n)-[:AFFECTS]->(e)"
            )
            s.run(eq_cy, id=fm_id, eq=equipment).consume()


def _delete_failure_mode(fm_id: str) -> None:
    with jac_graph.session() as s:
        s.run(
            "MATCH (n:TighteningFailureMode {id: $id}) DETACH DELETE n",
            id=fm_id,
        ).consume()


def sync_one(fm_id: str) -> dict[str, Any]:
    """处理单条 outbox（无记录或已 done 时直接返回）。"""
    fm_id = _s(fm_id)
    row = dao_base.query_one(
        f"SELECT {_OUTBOX_COLS} FROM jac_fmea_graph_sync WHERE fm_id = %s",
        (fm_id,),
    )
    if not row:
        return {"fmId": fm_id, "skipped": True, "reason": "no_outbox"}
    if _s(row.get("status")) == "done":
        return {"fmId": fm_id, "skipped": True, "reason": "done",
                "status": "done", "syncedAt": fmt_time(row.get("synced_at"))}
    op = _s(row.get("desired_op")) or "upsert"
    attempts = int(row.get("attempts") or 0) + 1
    ts = _now_s()
    dao_base.execute(
        "UPDATE jac_fmea_graph_sync SET status = 'running', attempts = %s, "
        "updated_at = %s WHERE fm_id = %s",
        (attempts, ts, fm_id),
    )
    try:
        if op == "delete":
            _delete_failure_mode(fm_id)
        else:
            from services import fmea

            rec = fmea.get_record(fm_id, include_deleted=True)
            if rec.get("isDeleted"):
                # 记录已删除但 outbox 仍是 upsert：按删除处理
                _delete_failure_mode(fm_id)
            else:
                _upsert_failure_mode(fm_id, rec)
    except Exception as exc:  # noqa: BLE001
        err = str(exc)[:500]
        dao_base.execute(
            "UPDATE jac_fmea_graph_sync SET status = 'failed', last_error = %s, "
            "updated_at = %s WHERE fm_id = %s",
            (err, _now_s(), fm_id),
        )
        logger.warning("图谱同步失败 | fm_id=%s op=%s attempts=%d error=%s",
                       fm_id, op, attempts, err)
        return {"fmId": fm_id, "ok": False, "op": op, "attempts": attempts, "error": err}
    dao_base.execute(
        "UPDATE jac_fmea_graph_sync SET status = 'done', last_error = NULL, "
        "updated_at = %s, synced_at = %s WHERE fm_id = %s",
        (_now_s(), _now_s(), fm_id),
    )
    logger.info("图谱同步完成 | fm_id=%s op=%s attempts=%d", fm_id, op, attempts)
    return {"fmId": fm_id, "ok": True, "op": op, "attempts": attempts}


def sync_now(fm_id: str) -> dict[str, Any]:
    """手动立即同步（API/运维用）；DB 不可用时返回错误包络。"""
    try:
        return sync_one(fm_id)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("同步图谱失败", detail=str(exc)) from exc


def process_pending(*, limit: int = 20, include_failed: bool = True) -> dict[str, Any]:
    """扫描 outbox 并逐条同步；返回汇总。"""
    lim = max(1, min(int(limit or 20), 200))
    statuses = ("pending", "running", "failed") if include_failed else ("pending", "running")
    marks = ",".join(["%s"] * len(statuses))
    sql = (
        f"SELECT {_OUTBOX_COLS} FROM jac_fmea_graph_sync "
        f"WHERE status IN ({marks}) AND attempts < %s "
        "ORDER BY updated_at ASC, id ASC"
    )
    try:
        rows = dao_base.query(sql, list(statuses) + [_MAX_ATTEMPTS], limit=lim)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取图同步 outbox 失败：%s", exc)
        return {"ok": False, "error": str(exc)[:300], "total": 0, "succeeded": 0, "failed": 0}
    succeeded = 0
    failed = 0
    results: list[dict[str, Any]] = []
    for row in rows:
        try:
            res = sync_one(_s(row.get("fm_id")))
        except Exception as exc:  # noqa: BLE001
            res = {"fmId": _s(row.get("fm_id")), "ok": False, "error": str(exc)[:300]}
        results.append(res)
        if res.get("ok"):
            succeeded += 1
        elif not res.get("skipped"):
            failed += 1
    return {"ok": failed == 0, "total": len(rows), "succeeded": succeeded,
            "failed": failed, "results": results}


def outbox_stats() -> dict[str, int]:
    out: dict[str, int] = {"pending": 0, "running": 0, "done": 0, "failed": 0}
    try:
        rows = dao_base.query(
            "SELECT status, COUNT(*) AS c FROM jac_fmea_graph_sync GROUP BY status",
            limit=20,
        )
    except Exception:
        return out
    for row in rows:
        key = _s(row.get("status"))
        if key in out:
            out[key] = int(row.get("c") or 0)
    return out


# ============================================================
# 后台重试线程
# ============================================================
def _worker_enabled() -> bool:
    if "pytest" in sys.modules:
        return False
    raw = os.environ.get("JAC_GRAPH_SYNC_ENABLED")
    if raw is not None:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    if (os.environ.get("JAC_ENV") or "").strip().lower() == "test":
        return False
    return True


def _worker_loop() -> None:
    logger.info("PFMEA 图同步后台线程已启动 | interval=%.0fs", _WORKER_INTERVAL)
    while not _stop_event.is_set():
        try:
            summary = process_pending(limit=20)
            if summary.get("total"):
                logger.info(
                    "PFMEA 图同步轮询 | total=%s ok=%s failed=%s",
                    summary.get("total"), summary.get("succeeded"), summary.get("failed"),
                )
        except Exception:  # noqa: BLE001
            logger.debug("PFMEA 图同步轮询异常（忽略）", exc_info=True)
        _stop_event.wait(_WORKER_INTERVAL)


def start_worker() -> dict[str, Any]:
    """启动 daemon 重试线程（幂等；pytest/test 环境默认关闭）。"""
    global _worker_thread
    if not _worker_enabled():
        return {"started": False, "reason": "disabled"}
    with _worker_lock:
        if _worker_thread is not None and _worker_thread.is_alive():
            return {"started": False, "reason": "already_running"}
        _stop_event.clear()
        _worker_thread = threading.Thread(
            target=_worker_loop, name="fmea-graph-sync", daemon=True,
        )
        _worker_thread.start()
        return {"started": True, "interval": _WORKER_INTERVAL}


def stop_worker() -> None:
    global _worker_thread
    _stop_event.set()
    if _worker_thread is not None:
        _worker_thread.join(timeout=2.0)
        _worker_thread = None
