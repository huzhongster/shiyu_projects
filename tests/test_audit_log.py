# -*- coding: utf-8 -*-
"""防篡改安全审计日志、脱敏、保留期与权限测试。"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from core import audit_log
from dao import base as db
from tests.auth_helpers import (
    SignedTestClient, cleanup_user, create_active_user, login_and_activate, username,
)


@pytest.fixture(scope="module", autouse=True)
def _db_ready():
    try:
        db.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"MySQL 不可达：{exc}")


def _setup(monkeypatch, tmp_path):
    stream = "t-" + uuid_hex()
    monkeypatch.setenv("JAC_AUDIT_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("JAC_LOG_HMAC_KEY", "unit-test-audit-key")
    monkeypatch.setenv("JAC_AUDIT_STREAM", stream)
    monkeypatch.setenv("JAC_AUDIT_ANCHOR_INTERVAL", "0")
    monkeypatch.setenv("JAC_AUDIT_RETENTION_DAYS", "190")
    return stream


def uuid_hex():
    import secrets

    return secrets.token_hex(6)


def _cleanup_anchors(stream):
    db.execute("DELETE FROM jac_audit_anchor WHERE stream_id=%s", (stream,))


def test_hash_chain_valid_tamper_and_redaction(monkeypatch, tmp_path):
    stream = _setup(monkeypatch, tmp_path)
    try:
        assert audit_log.emit("auth.login", "success", actor="usr_abc123",
                              request_id="trace123", route="POST /api/v1/auth/login",
                              details={"method": "POST", "password": "secret-value",
                                       "email": "a@b.com", "status": 200})
        assert audit_log.emit("auth.login", "failure", actor="a@b.com",
                              route="GET /x?token=topsecret&q=1",
                              reason="user a@b.com bad", details={"status": 401})
        assert audit_log.verify()["valid"] is True
        recs = [r for r in audit_log.query(event="auth.login")["items"]]
        assert len(recs) == 2
        # 只保留白名单详情；联系方式、口令、查询值不在日志里
        raw = "".join(p.read_text(encoding="utf-8") for p in tmp_path.glob("audit-*.jsonl"))
        for secret in ("secret-value", "a@b.com", "topsecret", "q=1"):
            assert secret not in raw
        assert all(r["ts"].endswith("Z") for r in recs)
        # 修改一条记录应被发现
        files = sorted(tmp_path.glob("audit-*.jsonl"))
        lines = files[-1].read_text(encoding="utf-8").splitlines()
        obj = json.loads(lines[0])
        obj["outcome"] = "failure"
        lines[0] = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        files[-1].write_text("\n".join(lines) + "\n", encoding="utf-8")
        assert audit_log.verify()["valid"] is False
    finally:
        _cleanup_anchors(stream)


def test_anchor_detects_truncation(monkeypatch, tmp_path):
    stream = _setup(monkeypatch, tmp_path)
    monkeypatch.setenv("JAC_AUDIT_ANCHOR_INTERVAL", "2")
    try:
        for i in range(4):
            audit_log.emit("state_change", "success", actor="usr_x", details={"count": i})
        assert audit_log.verify()["valid"] is True
        files = sorted(tmp_path.glob("audit-*.jsonl"))
        lines = files[-1].read_text(encoding="utf-8").splitlines()
        files[-1].write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")
        result = audit_log.verify()
        assert result["valid"] is False
        assert any("truncated" in e or "anchor" in e or "gap" in e for e in result["errors"])
    finally:
        _cleanup_anchors(stream)


def test_concurrent_appends_keep_sequence(monkeypatch, tmp_path):
    stream = _setup(monkeypatch, tmp_path)
    try:
        threads = [threading.Thread(target=lambda i=i: [audit_log.emit(
            "access.test", "success", details={"count": i}) for _ in range(5)])
            for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        result = audit_log.verify()
        assert result["valid"] is True
        assert result["records"] == 30
        assert result["firstSeq"] == 1 and result["lastSeq"] == 30
    finally:
        _cleanup_anchors(stream)


def test_retention_minimum_six_months(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    today = datetime(2026, 7, 1, tzinfo=timezone.utc)
    old = tmp_path / f"audit-{(today - timedelta(days=191)).strftime('%Y%m%d')}.jsonl"
    boundary = tmp_path / f"audit-{(today - timedelta(days=189)).strftime('%Y%m%d')}.jsonl"
    old.write_text("{}\n", encoding="utf-8")
    boundary.write_text("{}\n", encoding="utf-8")
    removed = audit_log.purge_old_audit_logs(today)
    assert old.name in removed and not old.exists()
    assert boundary.exists()


def test_auditor_can_read_logs_but_others_cannot(server_module, monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    app = server_module.app
    aud_name = username("aud")
    sys_name = username("sys")
    ops_name = username("ops")
    clients = []
    try:
        auditor = SignedTestClient(app); clients.append(auditor)
        assert login_and_activate(auditor, aud_name, role="auditor").status_code == 200
        logs = auditor.get("/api/v1/audit/logs")
        assert logs.status_code == 200, logs.text
        assert logs.json()["data"]["total"] >= 1
        verify = auditor.get("/api/v1/audit/verify")
        assert verify.status_code == 200, verify.text

        for name, role in ((sys_name, "sysadmin"), (ops_name, "ops")):
            c = SignedTestClient(app); clients.append(c)
            assert login_and_activate(c, name, role=role).status_code == 200
            assert c.get("/api/v1/audit/logs").status_code == 403
            assert c.get("/api/v1/audit/verify").status_code == 403
            if role == "ops":
                assert c.post("/api/v1/admin/users", json={}).status_code == 403
    finally:
        for c in clients:
            c.close()
        for n in (aud_name, sys_name, ops_name):
            cleanup_user(n)


def test_auth_validation_and_permission_events_are_audited(server_module, monkeypatch, tmp_path):
    stream = _setup(monkeypatch, tmp_path)
    app = server_module.app
    name = username("auditcov")
    c = SignedTestClient(app)
    try:
        create_active_user(name, "AuthTest@123", role="quality")
        cid, code = None, None
        from tests.auth_helpers import insert_known_captcha
        cid, code = insert_known_captcha()
        bad = c.post("/api/v1/auth/login", json={
            "username": name, "password": "WrongPass@123", "captchaId": cid,
            "captchaCode": code, "deviceId": c.signer.device_id,
            "publicKey": c.signer.public_jwk,
        })
        assert bad.status_code == 401
        # 构造权限不足：用 quality 账号访问账号管理
        cid, code = insert_known_captcha()
        ok = c.post("/api/v1/auth/login", json={
            "username": name, "password": "AuthTest@123", "captchaId": cid,
            "captchaCode": code, "deviceId": c.signer.device_id,
            "publicKey": c.signer.public_jwk,
        })
        assert ok.status_code == 200
        assert c.post("/api/v1/auth/device/activate").status_code == 200
        denied = c.post("/api/v1/admin/users", json={})
        assert denied.status_code == 403
        invalid = c.get("/api/v1/spc/package", params={"days": "not-an-int"})
        assert invalid.status_code in (400, 422)
        items = audit_log.query(page_size=500)["items"]
        events = {(e["event"], e["outcome"]) for e in items}
        assert ("auth.login_failed", "failure") in events
        assert ("authz.denied", "blocked") in events
        assert ("validation", "failure") in events
        assert any(e == "validation" and r == "failure" for e, r in events)
    finally:
        c.close()
        cleanup_user(name)
        cleanup_user(name)
        _cleanup_anchors(stream)
