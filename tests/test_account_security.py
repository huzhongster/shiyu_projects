# -*- coding: utf-8 -*-
"""账号生命周期、密码策略、权限与密码找回回归。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from dao import base as db
from services import accounts, auth as auth_service, notifications, password_policy
from tests.auth_helpers import (
    SignedTestClient, cleanup_user, create_active_user, insert_known_captcha,
    login_and_activate, username,
)


@pytest.fixture(scope="module", autouse=True)
def _db_ready():
    try:
        db.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"MySQL 不可达：{exc}")


@pytest.fixture
def sent(monkeypatch):
    out: list[dict] = []

    def fake_code(channel, destination, code, purpose):
        out.append({"kind": "code", "channel": channel, "dest": destination,
                    "code": code, "purpose": purpose})

    def fake_temp(channel, destination, temp_password, *, role, expires_in_hours):
        out.append({"kind": "temp", "channel": channel, "dest": destination,
                    "password": temp_password, "role": role})

    monkeypatch.setattr(notifications, "email_configured", lambda: True)
    monkeypatch.setattr(notifications, "sms_configured", lambda: False)
    monkeypatch.setattr(notifications, "send_code", fake_code)
    monkeypatch.setattr(notifications, "send_temp_password", fake_temp)
    return out


def _client(app):
    return SignedTestClient(app)


def _sign_in(app, name, password="AuthTest@123", role="quality"):
    c = _client(app)
    resp = login_and_activate(c, name, password, role=role)
    assert resp.status_code == 200, resp.text
    return c


def _post_login(app, name, password):
    c = _client(app)
    cid, code = insert_known_captcha()
    r = c.post("/api/v1/auth/login", json={
        "username": name, "password": password, "captchaId": cid, "captchaCode": code,
        "deviceId": c.signer.device_id, "publicKey": c.signer.public_jwk,
    })
    return c, r


def test_password_policy_roles_personal_and_history():
    base = {"username": "zhangsan", "display_name": "张三", "email": "qauser@example.com",
            "phone": "13812345678", "birthday": "1990-05-06"}
    password_policy.validate_password("Abcd1234", base, "quality")
    with pytest.raises(Exception):
        password_policy.validate_password("Abcd123", base, "quality")
    with pytest.raises(Exception):
        password_policy.validate_password("Abcd1234567", base, "ops")  # 11 位特权不足
    password_policy.validate_password("Abcd12345678", base, "ops")
    with pytest.raises(Exception):
        password_policy.validate_password("abcdefgh", base, "quality")  # 仅一类
    for bad in ("zhangsan1", "张三123456", "qauser123", "13812345678", "19900506a"):
        with pytest.raises(Exception):
            password_policy.validate_password(bad, base, "quality")


def test_admin_create_requires_expiry_unique_uid_and_forced_change(server_module, sent):
    app = server_module.app
    admin_name = username("sys")
    admin = _sign_in(app, admin_name, role="sysadmin")
    name = username("created")
    try:
        body = {"username": name, "displayName": "新员工", "role": "quality",
                "accountExpiresAt": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
                "email": f"{name}@example.com", "phone": ""}
        bad = admin.post("/api/v1/admin/users", json={**body, "accountExpiresAt": "2020-01-01T00:00:00"})
        assert bad.status_code in (400, 422)
        res = admin.post("/api/v1/admin/users", json=body)
        assert res.status_code == 200, res.text
        data = res.json()["data"]
        assert data["user"]["id"].startswith("usr_")
        assert data["user"]["permissions"] and data["user"]["accountExpiresAt"]
        temp_msg = [x for x in sent if x["kind"] == "temp"]
        assert temp_msg
        temp_password = temp_msg[-1]["password"]
        assert len(temp_password) >= 8
        dup = admin.post("/api/v1/admin/users", json=body)
        assert dup.status_code in (409, 400)

        # 首次登录：允许进入受限会话，只能改密
        user_client, login = _post_login(app, name, temp_password)
        assert login.status_code == 200, login.text
        act = user_client.post("/api/v1/auth/device/activate")
        assert act.status_code == 200, act.text
        assert act.json()["data"]["user"]["passwordChangeRequired"] is True
        blocked = user_client.get("/api/v1/overview/kpi")
        assert blocked.status_code == 403
        assert blocked.json()["error"]["detail"]["reason"] in (
            "must_change_password", "password_change_required"
        )
        changed = user_client.post("/api/v1/auth/password/change", json={
            "currentPassword": temp_password, "newPassword": "NewPass@12345",
            "confirmPassword": "NewPass@12345",
        })
        assert changed.status_code == 200, changed.text
        # 旧会话已吊销
        assert user_client.get("/api/v1/auth/me").status_code == 401
        # 新密码可登录
        c2, relogin = _post_login(app, name, "NewPass@12345")
        assert relogin.status_code == 200
        assert c2.post("/api/v1/auth/device/activate").status_code == 200
    finally:
        cleanup_user(name)
        cleanup_user(admin_name)
        admin.close()


def test_ops_cannot_manage_accounts_or_export(server_module):
    app = server_module.app
    ops_name = username("ops")
    ops = _sign_in(app, ops_name, role="ops")
    try:
        r = ops.post("/api/v1/admin/users", json={
            "username": username("x"), "role": "quality",
            "accountExpiresAt": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        })
        assert r.status_code == 403
        for path in ("/api/v1/reports/1/download", "/api/v1/files/nope",
                     "/api/v1/attachments/x/content"):
            assert ops.get(path).status_code == 403, path
        assert ops.post("/api/v1/admin/users/any/reset-password", json={
            "adminPassword": "x", "reason": "x",
        }).status_code == 403
    finally:
        cleanup_user(ops_name)
        ops.close()


def test_account_expiry_and_password_history(server_module, monkeypatch):
    app = server_module.app
    name = username("exp")
    c = _sign_in(app, name)
    try:
        row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
        uid = int(row["id"])
        past = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        db.execute("UPDATE jac_user SET account_expires_at=%s WHERE id=%s", (past, uid))
        c2, login = _post_login(app, name, "AuthTest@123")
        assert login.status_code == 401
        assert login.json()["error"]["detail"]["reason"] == "account_expired"
        c2.close()

        # 恢复有效期后验证密码历史
        future = (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
        db.execute("UPDATE jac_user SET account_expires_at=%s, must_change_password=0 WHERE id=%s", (future, uid))
        c3 = _sign_in(app, name)
        r1 = c3.post("/api/v1/auth/password/change", json={
            "currentPassword": "AuthTest@123", "newPassword": "Second@1234",
            "confirmPassword": "Second@1234",
        })
        assert r1.status_code == 200, r1.text
        c4, login2 = _post_login(app, name, "Second@1234")
        assert login2.status_code == 200
        assert c4.post("/api/v1/auth/device/activate").status_code == 200
        same = c4.post("/api/v1/auth/password/change", json={
            "currentPassword": "Second@1234", "newPassword": "AuthTest@123",
            "confirmPassword": "AuthTest@123",
        })
        assert same.status_code == 400
        assert "相同" in same.json()["message"]
        c4.close()
    finally:
        cleanup_user(name)
        c.close()


def test_self_service_reset_with_email_code(server_module, sent):
    app = server_module.app
    name = username("forgot")
    create_active_user(name, "AuthTest@123", role="quality")
    try:
        c = _client(app)
        r = c.post("/api/v1/auth/password/forgot", json={"username": name})
        assert r.status_code == 200, r.text
        otp_id = r.json()["data"]["otpId"]
        codes = [x for x in sent if x["kind"] == "code"]
        assert codes
        code = codes[-1]["code"]
        wrong = c.post("/api/v1/auth/password/verify", json={"otpId": otp_id, "code": "000000" if code != "000000" else "111111"})
        assert wrong.status_code == 400
        ver = c.post("/api/v1/auth/password/verify", json={"otpId": otp_id, "code": code})
        # 错误尝试已计数但验证码未失效前仍可正确验证；若实现耗尽则放宽
        assert ver.status_code in (200, 400)
        if ver.status_code == 400:
            r = c.post("/api/v1/auth/password/forgot", json={"username": name})
            otp_id = r.json()["data"]["otpId"]
            code = [x for x in sent if x["kind"] == "code"][-1]["code"]
            ver = c.post("/api/v1/auth/password/verify", json={"otpId": otp_id, "code": code})
        token = ver.json()["data"]["resetToken"]
        reset = c.post("/api/v1/auth/password/reset", json={
            "resetToken": token, "newPassword": "Reset@12345", "confirmPassword": "Reset@12345",
        })
        assert reset.status_code == 200, reset.text
        _, old_login = _post_login(app, name, "AuthTest@123")
        assert old_login.status_code == 401
        _, new_login = _post_login(app, name, "Reset@12345")
        assert new_login.status_code == 200
    finally:
        cleanup_user(name)


def test_admin_reset_requires_reauth_and_sends_temp_password(server_module, sent):
    app = server_module.app
    admin_name = username("sysreset")
    admin = _sign_in(app, admin_name, role="sysadmin")
    target = username("target")
    create_active_user(target, "AuthTest@123", role="quality")
    try:
        uid = db.scalar("SELECT user_uid FROM jac_user WHERE username_norm=%s", (target.lower(),))
        bad = admin.post(f"/api/v1/admin/users/{uid}/reset-password", json={
            "adminPassword": "wrong", "reason": "工单-1",
        })
        assert bad.status_code == 400
        res = admin.post(f"/api/v1/admin/users/{uid}/reset-password", json={
            "adminPassword": "AuthTest@123", "reason": "工单-1",
        })
        assert res.status_code == 200, res.text
        data = res.json()["data"]
        assert data["sent"] is True and "password" not in data
        temp = [x for x in sent if x["kind"] == "temp"][-1]["password"]
        assert temp
        row = db.query_one("SELECT must_change_password FROM jac_user WHERE user_uid=%s", (uid,))
        assert int(row["must_change_password"]) == 1
        _, login = _post_login(app, target, temp)
        assert login.status_code == 200
    finally:
        cleanup_user(target)
        cleanup_user(admin_name)
        admin.close()


def test_self_registration_requires_verification_and_approval(server_module, sent):
    app = server_module.app
    name = username("reg")
    admin_name = username("sysreg")
    admin = _sign_in(app, admin_name, role="sysadmin")
    try:
        c = _client(app)
        cid, code = insert_known_captcha()
        req = c.post("/api/v1/auth/register/request", json={
            "username": name, "password": "RegPass@123", "confirmPassword": "RegPass@123",
            "displayName": name, "email": f"{name}@example.com", "phone": "",
            "captchaId": cid, "captchaCode": code,
        })
        assert req.status_code == 200, req.text
        otp_id = req.json()["data"]["otpId"]
        otp_code = [x for x in sent if x["kind"] == "code"][-1]["code"]
        ver = c.post("/api/v1/auth/register/verify", json={"otpId": otp_id, "code": otp_code})
        assert ver.status_code == 200, ver.text
        assert ver.json()["data"]["pendingApproval"] is True
        _, pending_login = _post_login(app, name, "RegPass@123")
        assert pending_login.status_code == 401
        assert pending_login.json()["error"]["detail"]["reason"] == "pending_approval"
        uid = db.scalar("SELECT user_uid FROM jac_user WHERE username_norm=%s", (name.lower(),))
        appr = admin.post(f"/api/v1/admin/users/{uid}/approve", json={
            "role": "quality",
            "accountExpiresAt": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
        })
        assert appr.status_code == 200, appr.text
        _, ok_login = _post_login(app, name, "RegPass@123")
        assert ok_login.status_code == 200
    finally:
        cleanup_user(name)
        cleanup_user(admin_name)
        admin.close()


def test_password_expiry_restricts_to_change_and_account_expiry_blocks_sessions(server_module):
    app = server_module.app
    name = username("expire")
    c = _sign_in(app, name)
    try:
        row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
        uid = int(row["id"])
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        past = (now - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")
        db.execute("UPDATE jac_user SET password_expires_at=%s WHERE id=%s", (past, uid))
        me = c.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["data"]["user"]["passwordChangeRequired"] is True
        blocked = c.get("/api/v1/overview/kpi")
        assert blocked.status_code == 403
        # 账号到期后现有会话也必须失效
        db.execute("UPDATE jac_user SET account_expires_at=%s WHERE id=%s", (past, uid))
        expired = c.get("/api/v1/auth/me")
        assert expired.status_code == 401
        assert expired.json()["error"]["detail"]["reason"] == "account_expired"
    finally:
        cleanup_user(name)
        c.close()


def test_admin_direct_set_password_and_force_change(server_module):
    app = server_module.app
    admin_name = username("syspw")
    admin = _sign_in(app, admin_name, role="sysadmin")
    target = username("setpw")
    create_active_user(target, "AuthTest@123", role="quality")
    c2 = None
    try:
        uid = db.scalar("SELECT user_uid FROM jac_user WHERE username_norm=%s", (target.lower(),))
        target_client, login = _post_login(app, target, "AuthTest@123")
        assert login.status_code == 200
        assert target_client.post("/api/v1/auth/device/activate").status_code == 200

        bad = admin.post(f"/api/v1/admin/users/{uid}/set-password", json={
            "newPassword": "DirectSet@1234", "confirmPassword": "DirectSet@1234",
            "adminPassword": "wrong", "reason": "工单-2",
        })
        assert bad.status_code == 400
        mismatch = admin.post(f"/api/v1/admin/users/{uid}/set-password", json={
            "newPassword": "DirectSet@1234", "confirmPassword": "Other@12345",
            "adminPassword": "AuthTest@123", "reason": "工单-2",
        })
        assert mismatch.status_code == 400
        weak = admin.post(f"/api/v1/admin/users/{uid}/set-password", json={
            "newPassword": "12345678", "confirmPassword": "12345678",
            "adminPassword": "AuthTest@123", "reason": "工单-2",
        })
        assert weak.status_code == 400

        res = admin.post(f"/api/v1/admin/users/{uid}/set-password", json={
            "newPassword": "DirectSet@1234", "confirmPassword": "DirectSet@1234",
            "adminPassword": "AuthTest@123", "reason": "工单-2",
        })
        assert res.status_code == 200, res.text
        data = res.json()["data"]
        assert data["ok"] is True and data["reloginRequired"] is True
        assert data["mustChangePassword"] is False
        assert target_client.get("/api/v1/auth/me").status_code == 401
        c2, login2 = _post_login(app, target, "DirectSet@1234")
        assert login2.status_code == 200, login2.text
        assert login2.json()["data"]["user"]["passwordChangeRequired"] is False
        assert c2.post("/api/v1/auth/device/activate").status_code == 200

        reuse = admin.post(f"/api/v1/admin/users/{uid}/set-password", json={
            "newPassword": "AuthTest@123", "confirmPassword": "AuthTest@123",
            "adminPassword": "AuthTest@123", "reason": "工单-3", "forceChange": True,
        })
        assert reuse.status_code == 400
        res2 = admin.post(f"/api/v1/admin/users/{uid}/set-password", json={
            "newPassword": "DirectSet@5678", "confirmPassword": "DirectSet@5678",
            "adminPassword": "AuthTest@123", "reason": "工单-4", "forceChange": True,
        })
        assert res2.status_code == 200, res2.text
        assert res2.json()["data"]["mustChangePassword"] is True
    finally:
        if c2 is not None:
            c2.close()
        cleanup_user(target)
        cleanup_user(admin_name)
        admin.close()


def test_account_renew_timezone_keeps_sessions_and_password_expiry(server_module):
    app = server_module.app
    admin_name = username("sysrenew")
    admin = _sign_in(app, admin_name, role="sysadmin")
    target = username("renew")
    target_id = create_active_user(target, "AuthTest@123", role="quality")
    target_client = _sign_in(app, target)
    try:
        uid = db.scalar("SELECT user_uid FROM jac_user WHERE id=%s", (int(target_id),))
        pwd_exp = (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")
        db.execute("UPDATE jac_user SET password_expires_at=%s WHERE id=%s", (pwd_exp, int(target_id)))

        res = admin.patch(f"/api/v1/admin/users/{uid}", json={
            "accountExpiresAt": "2027-06-30T23:59:59+08:00",
        })
        assert res.status_code == 200, res.text
        row = db.query_one(
            "SELECT account_expires_at, password_expires_at FROM jac_user WHERE id=%s",
            (int(target_id),),
        )
        assert str(row["account_expires_at"]) == "2027-06-30 15:59:59"
        assert str(row["password_expires_at"]) == pwd_exp
        assert res.json()["data"]["accountExpiresAt"] == "2027-06-30 15:59:59"
        # 纯续期不吊销当前会话
        assert target_client.get("/api/v1/auth/me").status_code == 200

        past = admin.patch(f"/api/v1/admin/users/{uid}", json={"accountExpiresAt": "2020-01-01T00:00:00Z"})
        assert past.status_code == 400
        invalid = admin.patch(f"/api/v1/admin/users/{uid}", json={"accountExpiresAt": "not-a-date"})
        assert invalid.status_code == 400
    finally:
        target_client.close()
        cleanup_user(target)
        cleanup_user(admin_name)
        admin.close()


def test_disable_blocks_session_with_real_reason_and_self_guard(server_module):
    app = server_module.app
    admin_name = username("sysdis")
    admin = _sign_in(app, admin_name, role="sysadmin")
    target = username("dis")
    target_id = create_active_user(target, "AuthTest@123", role="quality")
    target_client = _sign_in(app, target)
    try:
        uid = db.scalar("SELECT user_uid FROM jac_user WHERE id=%s", (int(target_id),))
        admin_uid = db.scalar("SELECT user_uid FROM jac_user WHERE username_norm=%s", (admin_name.lower(),))
        self_res = admin.patch(f"/api/v1/admin/users/{admin_uid}", json={"status": 0})
        assert self_res.status_code == 400

        res = admin.patch(f"/api/v1/admin/users/{uid}", json={"status": 0})
        assert res.status_code == 200, res.text
        assert res.json()["data"]["status"] == 0
        denied = target_client.get("/api/v1/auth/me")
        assert denied.status_code == 401
        assert denied.json()["error"]["detail"]["reason"] == "user_disabled"

        past = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        db.execute("UPDATE jac_user SET account_expires_at=%s WHERE id=%s", (past, int(target_id)))
        bad = admin.patch(f"/api/v1/admin/users/{uid}", json={"status": 1})
        assert bad.status_code == 400
        ok = admin.patch(f"/api/v1/admin/users/{uid}", json={
            "status": 1, "accountExpiresAt": "2030-01-01T00:00:00Z",
        })
        assert ok.status_code == 200, ok.text
        assert ok.json()["data"]["status"] == 1
    finally:
        target_client.close()
        cleanup_user(target)
        cleanup_user(admin_name)
        admin.close()


def test_unlock_clears_user_ip_and_captcha_throttle(server_module):
    from services import auth_crypto as crypto

    app = server_module.app
    admin_name = username("sysunlock")
    admin = _sign_in(app, admin_name, role="sysadmin")
    target = username("locked")
    target_id = create_active_user(target, "AuthTest@123", role="quality")
    try:
        uid = db.scalar("SELECT user_uid FROM jac_user WHERE id=%s", (int(target_id),))
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        now_s = now.strftime("%Y-%m-%d %H:%M:%S")
        future = (now + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
        uname = target.lower()
        keys = [
            crypto.throttle_key("user", uname),
            crypto.throttle_key("ip", "10.9.8.7"),
            crypto.throttle_key("captcha_login", f"{uname}\x0010.9.8.7"),
        ]
        for key in keys:
            db.execute(
                "INSERT INTO jac_auth_throttle (key_hash, scope, failures, lock_count, "
                "first_failed_at, locked_until, updated_at) VALUES (%s,%s,5,1,%s,%s,%s)",
                (key, "user", now_s, future, now_s),
            )
        db.execute("UPDATE jac_user SET failed_attempts=5, locked_until=%s WHERE id=%s",
                   (future, int(target_id)))
        db.execute(
            "INSERT INTO jac_auth_audit (user_id, username, event, ip, detail, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (int(target_id), target, "login_failed", "10.9.8.7", "throttled", now_s),
        )
        listing = admin.get("/api/v1/admin/users", params={"keyword": target})
        assert listing.status_code == 200
        item = [x for x in listing.json()["data"]["items"] if x["username"] == target][0]
        assert item["isLocked"] is True and item["failedAttempts"] == 5

        res = admin.post(f"/api/v1/admin/users/{uid}/unlock")
        assert res.status_code == 200, res.text
        row = db.query_one("SELECT failed_attempts, locked_until FROM jac_user WHERE id=%s",
                           (int(target_id),))
        assert int(row["failed_attempts"]) == 0 and row["locked_until"] is None
        for key in keys:
            assert db.query_one("SELECT key_hash FROM jac_auth_throttle WHERE key_hash=%s", (key,)) is None
        _, login = _post_login(app, target, "AuthTest@123")
        assert login.status_code == 200, login.text
    finally:
        cleanup_user(target)
        cleanup_user(admin_name)
        admin.close()


def test_delete_account_cleans_up_and_guards(server_module):
    app = server_module.app
    admin_name = username("sysdel")
    admin = _sign_in(app, admin_name, role="sysadmin")
    target = username("del")
    target_id = create_active_user(target, "AuthTest@123", role="quality")
    target_client = _sign_in(app, target)
    try:
        uid = db.scalar("SELECT user_uid FROM jac_user WHERE id=%s", (int(target_id),))
        admin_uid = db.scalar("SELECT user_uid FROM jac_user WHERE username_norm=%s",
                              (admin_name.lower(),))
        self_del = admin.delete(f"/api/v1/admin/users/{admin_uid}", json={
            "adminPassword": "AuthTest@123", "reason": "自删",
        })
        assert self_del.status_code == 400
        bad = admin.delete(f"/api/v1/admin/users/{uid}", json={
            "adminPassword": "wrong", "reason": "x",
        })
        assert bad.status_code == 400
        bad_role = admin.patch(f"/api/v1/admin/users/{uid}", json={"role": "superuser"})
        assert bad_role.status_code == 400

        now_s = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
        db.execute(
            "INSERT INTO jac_user_password_history (user_id, password_hash, changed_at) "
            "VALUES (%s,%s,%s)", (int(target_id), "old-hash", now_s),
        )
        db.execute(
            "INSERT INTO jac_resource_quota (user_id, min_concurrent_requests, "
            "max_concurrent_requests, min_requests_per_minute, max_requests_per_minute, "
            "min_upload_bytes_per_day, max_upload_bytes_per_day, max_sessions, "
            "max_request_body_bytes, updated_by, updated_at) "
            "VALUES (%s,1,4,10,120,1,100,1,1024,'test',%s)",
            (int(target_id), now_s),
        )
        res = admin.delete(f"/api/v1/admin/users/{uid}", json={
            "adminPassword": "AuthTest@123", "reason": "离职删除",
        })
        assert res.status_code == 200, res.text
        assert res.json()["data"]["deleted"] is True
        for table in ("jac_user", "jac_auth_session", "jac_auth_device",
                      "jac_user_password_history", "jac_resource_quota"):
            col = "id" if table == "jac_user" else "user_id"
            assert db.query_one(f"SELECT 1 AS x FROM {table} WHERE {col}=%s", (int(target_id),)) is None, table
        assert target_client.get("/api/v1/auth/me").status_code == 401
        _, login = _post_login(app, target, "AuthTest@123")
        assert login.status_code == 401
    finally:
        target_client.close()
        cleanup_user(target)
        cleanup_user(admin_name)
        admin.close()


def test_last_enabled_sysadmin_guard(monkeypatch):
    row = {"id": 123, "status": 1, "role": "sysadmin"}
    monkeypatch.setattr(accounts.db, "scalar", lambda *a, **k: 0)
    assert accounts._last_enabled_sysadmin_blocked(row, new_status=0) is True
    assert accounts._last_enabled_sysadmin_blocked(row, new_status=1, new_role="quality") is True
    assert accounts._last_enabled_sysadmin_blocked(row, new_status=1, new_role="sysadmin") is False
