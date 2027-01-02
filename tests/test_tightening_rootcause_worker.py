# -*- coding: utf-8 -*-
"""拧紧根因分析异步队列/后台 worker/快速接口测试（假 LLM + 归档库）。"""
from __future__ import annotations

import json
import uuid

import pytest

from core.api_errors import ApiError
from dao import base as dao_base
from services import tightening_rootcause_worker as worker
from tests.test_tightening_rootcause import (
    FakeLLM,
    _fake_fmea,
    _fake_graph,
    _valid_llm_reply,
)


def _payload(anomaly_id: str, serial: str) -> dict:
    return {
        "anomalyId": anomaly_id,
        "serial": serial,
        "metric": "torque",
        "ruleCode": "SUP-SPEC-LOW",
        "ruleName": "低于规格下限",
        "level": "判异",
        "startTs": "2026-12-10 09:00:00",
        "endTs": "2026-12-10 09:20:00",
        "windowStart": "2026-12-09 09:00:00",
        "windowEnd": "2026-12-10 09:00:00",
        "peakValue": 9.5,
        "threshold": 20.0,
        "pointCount": 2,
        "jobNos": ["JOB-12"],
        "tool": {"serial": serial, "ip": "172.22.119.66", "unitName": "DR_21R"},
    }


@pytest.fixture(scope="module", autouse=True)
def _schema():
    try:
        dao_base.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"归档库不可达：{type(exc).__name__}: {exc}")
    try:
        from core import config_manager
        import db_schema

        conn = config_manager.get_connection("archive_mysql")
        try:
            db_schema.init_all_tables(conn)
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"jac_tightening_rootcause_analysis 建表失败：{type(exc).__name__}: {exc}")


@pytest.fixture
def fake_sources(monkeypatch):
    monkeypatch.setattr(worker.rca.knowledge_service, "package", lambda **_: _fake_graph())
    monkeypatch.setattr(worker.rca.fmea_service, "list_records", lambda *a, **k: _fake_fmea())
    monkeypatch.setattr(worker.rca.corr_service, "links_for_anomaly", lambda *a, **k: [])
    yield


def _cleanup(anomaly_ids: list[str], serials: list[str] | None = None):
    for aid in anomaly_ids:
        for sql, arg in (
            ("DELETE FROM jac_tightening_rootcause_analysis WHERE anomaly_id=%s", aid),
            ("DELETE FROM jac_tightening_correlation WHERE anomaly_id=%s", aid),
        ):
            try:
                dao_base.execute(sql, [arg])
            except Exception:  # noqa: BLE001
                pass
    for serial in serials or []:
        try:
            dao_base.execute("DELETE FROM jac_tightening_anomaly WHERE serial=%s", [serial])
        except Exception:  # noqa: BLE001
            pass


def test_enqueue_is_idempotent_and_ready_result_is_returned_immediately(fake_sources):
    serial = f"UT-RCA-{uuid.uuid4().hex[:8]}"
    aid = f"ANM-TS-UT{uuid.uuid4().hex[:10].upper()}"
    payload = _payload(aid, serial)
    try:
        first = worker.get_or_enqueue(payload)
        assert first["status"] == "pending"
        assert first["hasResult"] is False

        # 同指纹重复入队不新增任务
        second = worker.get_or_enqueue(payload)
        assert second["status"] == "pending"
        row = dao_base.query_one(
            "SELECT status, attempts FROM jac_tightening_rootcause_analysis WHERE anomaly_id=%s",
            [aid],
        )
        assert row and row["status"] == "pending"

        fake = FakeLLM([_valid_llm_reply(summary="后台生成的根因")])
        summary = worker.process_pending(limit=1, llm=fake)
        assert summary["processed"] == 1 and summary["ready"] == 1
        assert len(fake.calls) == 1

        ready = worker.get_analysis(aid)
        assert ready and ready["status"] == "ready" and ready["hasResult"] is True
        assert ready["result"]["analysis"]["summary"] == "后台生成的根因"
        assert ready["result"]["trigger"]["device"]["serial"] == serial
        assert ready["llmStatus"] == "ok"

        # 已 ready 后再点：直接拿缓存，不再调用模型
        again = worker.get_or_enqueue(payload)
        assert again["status"] == "ready"
        assert again["result"]["analysis"]["summary"] == "后台生成的根因"
        assert len(fake.calls) == 1
    finally:
        _cleanup([aid], [serial])


def test_fallback_result_is_stored_and_force_requeues_background(fake_sources):
    serial = f"UT-RCA-{uuid.uuid4().hex[:8]}"
    aid = f"ANM-TS-UT{uuid.uuid4().hex[:10].upper()}"
    payload = _payload(aid, serial)
    try:
        worker.get_or_enqueue(payload)
        bad = FakeLLM(["不是 JSON", "仍然不是 JSON"])
        result = worker.process_pending(limit=1, llm=bad)
        assert result["processed"] == 1 and result["failed"] == 1

        failed = worker.get_analysis(aid)
        assert failed and failed["status"] == "failed"
        assert failed["hasResult"] is True
        assert failed["result"]["llmStatus"] == "fallback"
        assert failed["llmStatus"] == "fallback"
        assert failed["nextRetryAt"] is not None  # attempts 未达上限，等待自动重试

        # 失败同指纹再次点击直接返回已存兜底结论，不立刻重算
        cached = worker.get_or_enqueue(payload)
        assert cached["status"] == "failed"
        assert cached["hasResult"] is True
        assert cached["result"]["analysis"]["source"] == "fallback"

        # 手动重新分析：快速入队，保留旧结果供展示
        requeued = worker.get_or_enqueue(payload, force=True)
        assert requeued["status"] == "pending"
        assert requeued["hasResult"] is True

        good = FakeLLM([_valid_llm_reply(summary="重新分析成功")])
        proc = worker.process_pending(limit=1, llm=good)
        assert proc["ready"] == 1
        ready = worker.get_analysis(aid)
        assert ready and ready["status"] == "ready"
        assert ready["result"]["analysis"]["summary"] == "重新分析成功"
    finally:
        _cleanup([aid], [serial])


def test_lease_prevents_duplicate_processing_and_recovers_stale_running(fake_sources):
    serial = f"UT-RCA-{uuid.uuid4().hex[:8]}"
    aid = f"ANM-TS-UT{uuid.uuid4().hex[:10].upper()}"
    payload = _payload(aid, serial)
    try:
        worker.get_or_enqueue(payload)
        # 模拟另一个 worker 正在持有有效租约
        dao_base.execute(
            "UPDATE jac_tightening_rootcause_analysis SET status='running', "
            "locked_by='other-worker', locked_at=%s, attempts=1 WHERE anomaly_id=%s",
            [worker.now(), aid],
        )
        assert worker.process_pending(limit=1, llm=FakeLLM([_valid_llm_reply()]))["processed"] == 0
        assert dao_base.query_one(
            "SELECT locked_by FROM jac_tightening_rootcause_analysis WHERE anomaly_id=%s",
            [aid],
        )["locked_by"] == "other-worker"

        # 租约过期后允许回收重跑
        old = worker.now() - worker.timedelta(seconds=worker._lease_seconds() + 5)
        dao_base.execute(
            "UPDATE jac_tightening_rootcause_analysis SET locked_at=%s WHERE anomaly_id=%s",
            [old, aid],
        )
        proc = worker.process_pending(limit=1, llm=FakeLLM([_valid_llm_reply(summary="租约回收后完成")]))
        assert proc["processed"] == 1 and proc["ready"] == 1
        assert worker.get_analysis(aid)["status"] == "ready"
    finally:
        _cleanup([aid], [serial])


def test_backfill_active_enqueues_missing_anomaly(fake_sources, monkeypatch):
    serial = f"UT-RCA-{uuid.uuid4().hex[:8]}"
    aid = f"ANM-TS-UT{uuid.uuid4().hex[:10].upper()}"
    payload = _payload(aid, serial)
    try:
        real_query = worker.dao_base.query

        def fake_query(sql, params=None, *, limit=None):
            if "FROM jac_tightening_anomaly WHERE status='active'" in sql:
                return [{"anomaly_id": aid}]
            return real_query(sql, params, limit=limit)

        monkeypatch.setattr(worker.dao_base, "query", fake_query)
        monkeypatch.setattr(worker.rca, "resolve_anomaly", lambda p: dict(payload, anomalyId=aid))
        out = worker.backfill_active(limit=10)
        assert out["queued"] == 1
        row = dao_base.query_one(
            "SELECT status, serial FROM jac_tightening_rootcause_analysis WHERE anomaly_id=%s",
            [aid],
        )
        assert row and row["status"] == "pending" and row["serial"] == serial
    finally:
        _cleanup([aid], [serial])


def test_worker_never_runs_under_pytest():
    assert worker._worker_enabled() is False


def test_fast_route_returns_cached_or_pending(monkeypatch):
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    from routes.api_v1 import register_error_handlers
    from routes.api_v1.tightening_routes import router as tightening_router

    app = FastAPI()

    @app.middleware("http")
    async def fake_auth(request: Request, call_next):
        request.state.user = {"role": "quality", "userUid": "ut-rca"}
        return await call_next(request)

    app.include_router(tightening_router, prefix="/api/v1")
    register_error_handlers(app)

    pending_view = {
        "anomalyId": "ANM-TS-UT", "status": "pending", "hasResult": False,
        "result": None, "llmStatus": None, "error": None, "attempts": 0,
    }
    ready_view = {**pending_view, "status": "ready", "hasResult": True,
                  "result": {"analysis": {"summary": "缓存命中"}, "llmStatus": "ok"},
                  "llmStatus": "ok"}
    calls = {}

    def fake_get_or_enqueue(payload, *, force=False):
        calls["force"] = force
        calls["payload"] = payload
        return ready_view

    monkeypatch.setattr(worker, "get_or_enqueue", fake_get_or_enqueue)
    monkeypatch.setattr(worker, "get_analysis", lambda aid: ready_view if aid == "ANM-TS-UT" else None)

    client = TestClient(app)
    r1 = client.post("/api/v1/tightening/rootcause/analyze", json={"anomalyId": "ANM-TS-UT"})
    assert r1.status_code == 200
    body = r1.json()
    assert body["code"] == 0 and body["data"]["status"] == "ready"
    assert calls["force"] is False

    r2 = client.get("/api/v1/tightening/rootcause/analysis", params={"anomalyId": "ANM-TS-UT"})
    assert r2.status_code == 200
    assert r2.json()["data"]["result"]["analysis"]["summary"] == "缓存命中"

    r3 = client.get("/api/v1/tightening/rootcause/analysis", params={"anomalyId": "ANM-MISSING"})
    assert r3.status_code == 404
    assert r3.json()["data"] is None


def test_interactive_pending_task_is_prioritized_over_old_queue(fake_sources):
    """点击触发的新 pending 任务应优先于历史回填队列被 worker 领取。"""
    serial = f"UT-RCA-{uuid.uuid4().hex[:8]}"
    aid_old = f"ANM-TS-UT{uuid.uuid4().hex[:10].upper()}"
    aid_new = f"ANM-TS-UT{uuid.uuid4().hex[:10].upper()}"
    try:
        worker.get_or_enqueue(_payload(aid_old, serial))
        dao_base.execute(
            "UPDATE jac_tightening_rootcause_analysis SET updated_at=%s WHERE anomaly_id=%s",
            [worker.now() - worker.timedelta(days=2), aid_old],
        )
        worker.get_or_enqueue(_payload(aid_new, serial))

        proc = worker.process_pending(
            limit=1, llm=FakeLLM([_valid_llm_reply(summary="新任务优先")])
        )
        assert proc["processed"] == 1 and proc["ready"] == 1
        assert proc["details"][0]["anomalyId"] == aid_new
        assert worker.get_analysis(aid_new)["status"] == "ready"
        assert worker.get_analysis(aid_old)["status"] == "pending"
    finally:
        _cleanup([aid_old, aid_new], [serial])
