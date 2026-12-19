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
            "phone": "138CHANGE_ME78", "birthday": "1990-05-06"}
    password_policy.validate_password("Abcd1234", base, "quality")
    with pytest.raises(Exception):
        password_policy.validate_password("Abcd123", base, "quality")
    with pytest.raises(Exception):
        password_policy.validate_password("AbcdCHANGE_ME7", base, "ops")  # 11 位特权不足
    password_policy.validate_password("AbcdCHANGE_ME78", base, "ops")
    with pytest.raises(Exception):
        password_policy.validate_password("abcdefgh", base, "quality")  # 仅一类
    for bad in ("zhangsan1", "张三CHANGE_ME", "qauser123", "138CHANGE_ME78", "19900506a"):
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
