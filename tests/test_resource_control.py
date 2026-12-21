# -*- coding: utf-8 -*-
"""资源控制：闲置会话、全局/单账号并发会话、账号资源配额与中间件限制。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core import audit_log
from dao import base as db
from services import auth as auth_service
from services import auth_settings, resource_control
from tests.auth_helpers import (
    SignedTestClient, cleanup_user, login_and_activate, username,
)
from tests.conftest import assert_envelope


@pytest.fixture(scope="module")
def mysql_ready():
    try:
        db.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"MySQL 不可达：{type(exc).__name__}: {exc}")


@pytest.fixture
def app(server_module, mysql_ready):
    resource_control.reset_runtime_state()
    auth_settings.clear_config_cache()
    try:
        db.execute("DELETE FROM jac_auth_throttle")
    except Exception:  # noqa: BLE001
        pass
    yield server_module.app
    resource_control.reset_runtime_state()
    auth_settings.clear_config_cache()


def _ok(resp):
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert_envelope(payload, ok=True)
    return payload["data"]


def _user_row(name: str) -> dict:
    row = db.query_one(
        "SELECT id, user_uid FROM jac_user WHERE username_norm=%s", (name.lower(),))
    assert row, name
    return row


def _cleanup_extra(name: str) -> None:
    row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
    if row:
        uid = int(row["id"])
        db.execute("DELETE FROM jac_resource_quota WHERE user_id=%s", (uid,))
        db.execute("DELETE FROM jac_resource_usage WHERE user_id=%s", (uid,))
    cleanup_user(name)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _audit_has(event: str) -> bool:
    for path in Path(audit_log.audit_dir()).glob("audit-*.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                if json.loads(line).get("event") == event:
                    return True
            except ValueError:
                continue
    return False


def test_session_policy_idle_header_and_expiry(app):
    c = SignedTestClient(app)
    name = username("idle")
    try:
        resp = login_and_activate(c, name)
        assert resp.status_code == 200, resp.text
        data = _ok(c.get("/api/v1/auth/me"))
        policy = data.get("sessionPolicy") or {}
        assert policy["idleTtlSeconds"] == 1800
        assert "warningSeconds" in policy and "activityWindowSeconds" in policy
        uid = int(_user_row(name)["id"])

        near = _fmt(_now() + timedelta(seconds=120))
        db.execute(
            "UPDATE jac_auth_session SET idle_expires_at=%s WHERE user_id=%s AND revoked_at IS NULL",
            (near, uid),
        )
        _ok(c.get("/api/v1/auth/me", headers={"X-JAC-User-Active": "0"}))
        idle_after_passive = db.scalar(
            "SELECT idle_expires_at FROM jac_auth_session "
            "WHERE user_id=%s AND revoked_at IS NULL ORDER BY id DESC LIMIT 1", (uid,))
        assert str(idle_after_passive).startswith(near)

        _ok(c.get("/api/v1/auth/me", headers={"X-JAC-User-Active": "1"}))
        idle_after_active = db.scalar(
            "SELECT idle_expires_at FROM jac_auth_session "
            "WHERE user_id=%s AND revoked_at IS NULL ORDER BY id DESC LIMIT 1", (uid,))
        assert str(idle_after_active) > str(idle_after_passive)

        past = _fmt(_now() - timedelta(seconds=5))
        db.execute(
            "UPDATE jac_auth_session SET idle_expires_at=%s WHERE user_id=%s AND revoked_at IS NULL",
            (past, uid),
        )
        expired = c.get("/api/v1/auth/me")
        assert expired.status_code == 401
        assert expired.json()["error"]["detail"]["reason"] == "session_expired"
        reason = db.scalar(
            "SELECT revoke_reason FROM jac_auth_session WHERE user_id=%s ORDER BY id DESC LIMIT 1",
            (uid,))
        assert reason == "idle_timeout"
    finally:
        c.close()
        _cleanup_extra(name)


def test_sweeper_revokes_expired_sessions(app):
    c = SignedTestClient(app)
    name = username("sweep")
    try:
        assert login_and_activate(c, name).status_code == 200
        uid = int(_user_row(name)["id"])
        past = _fmt(_now() - timedelta(seconds=10))
        db.execute(
            "UPDATE jac_auth_session SET idle_expires_at=%s WHERE user_id=%s AND revoked_at IS NULL",
            (past, uid),
        )
        result = auth_service.sweep_expired_sessions()
        assert result["idle"] >= 1
        row = db.query_one(
            "SELECT revoked_at, revoke_reason FROM jac_auth_session "
            "WHERE user_id=%s ORDER BY id DESC LIMIT 1", (uid,))
        assert row["revoked_at"] is not None
        assert row["revoke_reason"] == "idle_timeout"
        assert c.get("/api/v1/auth/me").status_code == 401
    finally:
        c.close()
        _cleanup_extra(name)


def test_per_account_concurrent_session_limit_is_configurable(app, monkeypatch):
    monkeypatch.setenv("JAC_AUTH_MAX_SESSIONS_PER_ACCOUNT", "2")
    auth_settings.clear_config_cache()
    resource_control.reset_runtime_state()
    name = username("multi")
    clients = [SignedTestClient(app) for _ in range(3)]
    try:
        for c in clients[:2]:
            resp = login_and_activate(c, name)
            assert resp.status_code == 200, resp.text
        assert clients[0].get("/api/v1/auth/me").status_code == 200
        assert clients[1].get("/api/v1/auth/me").status_code == 200
        uid = int(_user_row(name)["id"])
        assert db.scalar(
            "SELECT COUNT(*) FROM jac_auth_session WHERE user_id=%s AND revoked_at IS NULL",
            (uid,)) == 2

        assert login_and_activate(clients[2], name).status_code == 200
        assert clients[1].get("/api/v1/auth/me").status_code == 200
        assert clients[2].get("/api/v1/auth/me").status_code == 200
        assert db.scalar(
            "SELECT COUNT(*) FROM jac_auth_session WHERE user_id=%s AND revoked_at IS NULL",
            (uid,)) == 2
        old = clients[0].get("/api/v1/auth/me")
        assert old.status_code == 401
        assert old.json()["error"]["detail"]["reason"] == "session_replaced"
    finally:
        for c in clients:
            c.close()
        _cleanup_extra(name)


def test_global_concurrent_session_limit(app, monkeypatch):
    live = int(db.scalar(
        "SELECT COUNT(*) FROM jac_auth_session "
        "WHERE revoked_at IS NULL AND idle_expires_at > %s AND absolute_expires_at > %s",
        (_fmt(_now()), _fmt(_now())),
    ) or 0)
    monkeypatch.setenv("JAC_AUTH_MAX_TOTAL_SESSIONS", str(live + 1))
    auth_settings.clear_config_cache()
    resource_control.reset_runtime_state()
    n1, n2 = username("global1"), username("global2")
    c1, c2, c1b = SignedTestClient(app), SignedTestClient(app), SignedTestClient(app)
    try:
        assert login_and_activate(c1, n1).status_code == 200
        blocked = login_and_activate(c2, n2)
        assert blocked.status_code == 429, blocked.text
        body = blocked.json()
        assert body["code"] == 42901
        assert body["error"]["detail"]["reason"] == "global_session_limit"
        assert _audit_has("auth.session_limit_rejected")
        uid2 = int(_user_row(n2)["id"])
        assert db.scalar(
            "SELECT COUNT(*) FROM jac_auth_session WHERE user_id=%s AND revoked_at IS NULL",
            (uid2,)) == 0

        # 同一账号重新登录会先释放自己的旧会话，因此在全局满载时仍允许替换。
        assert login_and_activate(c1b, n1).status_code == 200
        assert c1b.get("/api/v1/auth/me").status_code == 200
        assert c1.get("/api/v1/auth/me").status_code == 401
    finally:
        for c in (c1, c2, c1b):
            c.close()
        _cleanup_extra(n1)
        _cleanup_extra(n2)


def test_admin_quota_api_validation_and_permissions(app):
    admin_c = SignedTestClient(app)
    ops_c = SignedTestClient(app)
    target_c = SignedTestClient(app)
    admin_name, ops_name, target_name = username("rqadmin"), username("rqops"), username("rquser")
    try:
        assert login_and_activate(admin_c, admin_name, role="sysadmin").status_code == 200
        assert login_and_activate(ops_c, ops_name, role="ops").status_code == 200
        assert login_and_activate(target_c, target_name, role="quality").status_code == 200
        target_uid = str(_user_row(target_name)["user_uid"])

        assert ops_c.get("/api/v1/admin/resource-quotas").status_code == 403
        assert target_c.get("/api/v1/admin/resource-status").status_code == 403
        assert ops_c.put("/api/v1/admin/resource-quotas/" + target_uid,
                         json={"maxConcurrentRequests": 2}).status_code == 403

        bad = admin_c.put(
            "/api/v1/admin/resource-quotas/" + target_uid,
            json={"minConcurrentRequests": 3, "maxConcurrentRequests": 2},
        )
        assert bad.status_code == 400

        good = admin_c.put(
            "/api/v1/admin/resource-quotas/" + target_uid,
            json={
                "minConcurrentRequests": 1, "maxConcurrentRequests": 2,
                "minRequestsPerMinute": 1, "maxRequestsPerMinute": 2,
                "minUploadBytesPerDay": 0, "maxUploadBytesPerDay": 1000,
                "maxSessions": 1, "maxRequestBodyBytes": 4096,
            },
        )
        assert good.status_code == 200, good.text
        data = _ok(good)
        assert data["quota"]["maxConcurrentRequests"] == 2
        status = _ok(admin_c.get("/api/v1/admin/resource-status"))
        assert status["maxTotalSessions"] >= 1
        assert "inflightRequests" in status
    finally:
        for c in (admin_c, ops_c, target_c):
            c.close()
        _cleanup_extra(admin_name)
        _cleanup_extra(ops_name)
        _cleanup_extra(target_name)


def test_resource_middleware_rate_body_and_upload_quota(app):
    admin_c = SignedTestClient(app)
    target_c = SignedTestClient(app)
    admin_name, target_name = username("mwadmin"), username("mwuser")
    try:
        assert login_and_activate(admin_c, admin_name, role="sysadmin").status_code == 200
        assert login_and_activate(target_c, target_name, role="quality").status_code == 200
        uid = int(_user_row(target_name)["id"])
        uid_text = str(_user_row(target_name)["user_uid"])

        def put_quota(**overrides):
            payload = {
                "minConcurrentRequests": 1, "maxConcurrentRequests": 4,
                "minRequestsPerMinute": 1, "maxRequestsPerMinute": 2,
                "minUploadBytesPerDay": 0, "maxUploadBytesPerDay": 100000,
                "maxSessions": 1, "maxRequestBodyBytes": 4096,
            }
            payload.update(overrides)
            resp = admin_c.put(f"/api/v1/admin/resource-quotas/{uid_text}", json=payload)
            assert resp.status_code == 200, resp.text
            resource_control.reset_runtime_state()

        put_quota()
        assert target_c.get("/api/v1/auth/me").status_code == 200
        assert target_c.get("/api/v1/auth/me").status_code == 200
        limited = target_c.get("/api/v1/auth/me")
        assert limited.status_code == 429, limited.text
        assert limited.json()["error"]["detail"]["reason"] == "account_rate_limit"
        assert int(limited.headers.get("Retry-After", "0")) >= 1
        assert _audit_has("resource.limit_rejected")

        put_quota(maxRequestsPerMinute=120)
        big = target_c.post(
            "/api/v1/auth/password/change",
            json={"currentPassword": "x" * 5000, "newPassword": "y" * 100},
        )
        assert big.status_code == 413, big.text
        assert big.json()["code"] == 41301
        assert big.json()["error"]["detail"]["reason"] == "request_body_limit"

        put_quota(maxRequestsPerMinute=120, maxUploadBytesPerDay=10)
        small = target_c.post(
            "/api/v1/auth/password/change",
            json={"currentPassword": "x" * 30, "newPassword": "y" * 10},
        )
        assert small.status_code == 429, small.text
        assert small.json()["error"]["detail"]["reason"] == "upload_quota_exceeded"

        # 进程内并发控制（直接调用准入器，避免同步测试客户端无法并发）
        put_quota(maxRequestsPerMinute=120, maxConcurrentRequests=1)
        lease1 = resource_control.admit(uid, method="GET")
        with pytest.raises(resource_control.QuotaExceeded) as exc:
            resource_control.admit(uid, method="GET")
        assert exc.value.reason == "account_concurrency_limit"
        resource_control.release(lease1)
        lease2 = resource_control.admit(uid, method="GET")
        resource_control.release(lease2)

        resource_control.reset_runtime_state()
        resource_control.release(lease1)
        lease3 = resource_control.admit(uid, method="GET")
        resource_control.release(lease3)
    finally:
        for c in (admin_c, target_c):
            c.close()
        _cleanup_extra(admin_name)
        _cleanup_extra(target_name)


def test_global_inflight_limit_admission(app, monkeypatch):
    monkeypatch.setenv("JAC_RESOURCE_GLOBAL_MAX_INFLIGHT", "1")
    resource_control.reset_runtime_state()
    lease = resource_control.admit(None, method="GET")
    try:
        with pytest.raises(resource_control.QuotaExceeded) as exc:
            resource_control.admit(None, method="GET")
        assert exc.value.reason == "global_inflight_limit"
    finally:
        resource_control.release(lease)
        resource_control.reset_runtime_state()
