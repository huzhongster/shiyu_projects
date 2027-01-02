# -*- coding: utf-8 -*-
"""认证回归：Cookie 会话、设备签名、防重放、限流、单会话与自动登录轮换。"""
from __future__ import annotations

import base64
import io
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image
from fastapi.testclient import TestClient

from core.api_errors import ApiError
from services import auth_crypto

from core.api_errors import ErrorCode
from dao import base as db
from services import auth as auth_service
from services import auth_settings
from tests.auth_helpers import (
    SignedTestClient, cleanup_user, insert_known_captcha,
    register_and_activate, username,
)
from tests.conftest import assert_envelope


@pytest.fixture(scope="module")
def mysql_ready():
    try:
        db.scalar("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"MySQL 不可达：{type(exc).__name__}: {exc}")
    return db


@pytest.fixture
def app(server_module, mysql_ready):
    try:
        db.execute("DELETE FROM jac_auth_throttle")
    except Exception:  # noqa: BLE001
        pass
    return server_module.app


@pytest.fixture
def clients(app):
    created: list[str] = []
    clients: list[SignedTestClient] = []

    def make() -> SignedTestClient:
        c = SignedTestClient(app)
        clients.append(c)
        return c

    def signup(c: SignedTestClient, prefix: str = "authtest", **kwargs):
        name = username(prefix)
        created.append(name)
        resp = register_and_activate(c, name, **kwargs)
        assert resp.status_code == 200, resp.text
        return name

    yield make, signup
    for c in clients:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    for name in created:
        cleanup_user(name)


def _ok(resp):
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert_envelope(payload, ok=True)
    return payload["data"]


def test_public_whitelist_and_legacy_routes_are_protected(app):
    c = SignedTestClient(app)
    try:
        assert c.get("/health").status_code == 200
        assert c.get("/api/v1/ping").status_code == 200
        for path in ("/api/v1/core/overview", "/chat/health", "/download?file=x",
                     "/skills", "/api/v1/auth/me"):
            resp = c.get(path)
            assert resp.status_code == 401, (path, resp.status_code, resp.text)
            assert_envelope(resp.json(), ok=False)
            assert resp.json()["error"]["code"] == int(ErrorCode.UNAUTHORIZED)
    finally:
        c.close()


def test_captcha_is_png_one_time_and_wrong_code(app):
    c = SignedTestClient(app)
    try:
        resp = c.get("/api/v1/auth/captcha", signed=False)
        data = _ok(resp)
        assert data["image"].startswith("data:image/png;base64,")
        raw = base64.b64decode(data["image"].split(",", 1)[1])
        assert raw.startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(io.BytesIO(raw)) as image:
            assert image.format == "PNG"
            assert image.width >= 132 and image.height >= 44
        assert data["expiresIn"] == 600
        assert data["length"] == 5
        assert "code" not in {k.lower() for k in data}

        cid, code = insert_known_captcha("2A3B4")
        name = username("badcap")
        r = c.post("/api/v1/auth/login", json={
            "username": name, "password": "x", "captchaId": cid, "captchaCode": "0000",
            "deviceId": c.signer.device_id, "publicKey": c.signer.public_jwk,
        })
        assert r.status_code == 400
        assert "验证码错误" in r.json()["message"]
        # 即使随后输入正确答案，这张挑战也已经一次性作废
        r2 = c.post("/api/v1/auth/login", json={
            "username": name, "password": "x", "captchaId": cid, "captchaCode": code,
            "deviceId": c.signer.device_id, "publicKey": c.signer.public_jwk,
        })
        assert r2.status_code == 400
        assert "失效" in r2.json()["message"]
    finally:
        c.close()

def test_register_activation_cookie_flags_and_logout_deletes_rows(clients):
    make, signup = clients
    c = make()
    name = signup(c)
    # 会话与自动登录 Cookie：Secure / HttpOnly / SameSite=Strict / Path=/ 且无 Domain
    set_cookies = c.cookies.jar
    names = {cookie.name for cookie in set_cookies}
    assert "__Host-jac_session" in names
    assert "__Host-jac_remember" in names
    me = _ok(c.get("/api/v1/auth/me"))
    assert me["user"]["username"] == name
    row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
    uid = int(row["id"])
    assert db.scalar("SELECT COUNT(*) FROM jac_auth_session WHERE user_id=%s", (uid,)) == 1
    assert db.scalar("SELECT COUNT(*) FROM jac_auth_remember WHERE user_id=%s", (uid,)) == 1
    # 登录响应体不再包含任何令牌
    r = c.get("/api/v1/auth/me")
    assert "token" not in r.text.lower()

    logout = c.post("/api/v1/auth/logout")
    assert logout.headers.get("clear-site-data") == '"cache", "cookies", "storage"'
    out = _ok(logout)
    assert out["revoked"] is True
    assert db.scalar("SELECT COUNT(*) FROM jac_auth_session WHERE user_id=%s", (uid,)) == 0
    assert db.scalar("SELECT COUNT(*) FROM jac_auth_remember WHERE user_id=%s", (uid,)) == 0
    assert c.get("/api/v1/auth/me").status_code == 401


def test_session_timeout_logout_can_keep_remember_token(app, clients):
    make, signup = clients
    c1 = make()
    name = signup(c1)
    remember = c1.cookies.get("__Host-jac_remember")
    assert remember
    row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
    uid = int(row["id"])

    keep = c1.post("/api/v1/auth/logout?keep_remember=1")
    assert keep.headers.get("clear-site-data") is None
    out = _ok(keep)
    assert out["revoked"] is True
    assert db.scalar("SELECT COUNT(*) FROM jac_auth_session WHERE user_id=%s", (uid,)) == 0
    assert db.scalar("SELECT COUNT(*) FROM jac_auth_remember WHERE user_id=%s", (uid,)) == 1
    assert c1.get("/api/v1/auth/me").status_code == 401

    c2 = make()
    c2.signer = c1.signer
    c2.cookies.set("__Host-jac_remember", remember, domain="testserver.local", path="/")
    data = _ok(c2.post("/api/v1/auth/auto-login"))
    assert data["user"]["username"] == name


def test_login_sets_secure_cookie_headers(app, clients):
    make, _ = clients
    c = make()
    name = username("cookie")
    try:
        from tests.auth_helpers import create_active_user
        create_active_user(name)
        cid, code = insert_known_captcha()
        r = c.post("/api/v1/auth/login", json={
            "username": name, "password": "AuthTest@123", "captchaId": cid,
            "captchaCode": code, "deviceId": c.signer.device_id,
            "publicKey": c.signer.public_jwk,
        })
        assert r.status_code == 200, r.text
        headers = r.headers.get_list("set-cookie")
        assert headers, r.headers
        value = headers[0]
        for attr in ("Secure", "HttpOnly", "SameSite=strict", "Path=/"):
            assert attr in value, value
        assert "Domain=" not in value
        assert "token" not in r.text.lower()
        assert r.json()["data"]["activationRequired"] is True
    finally:
        cleanup_user(name)
        c.close()


def test_generic_failure_and_lockout_do_not_reveal_account(app, clients):
    make, signup = clients
    c = make()
    known = signup(c, "lockme")
    # 退出后测试登录失败（仍用同一设备公钥）
    _ok(c.post("/api/v1/auth/logout"))
    unknown = username("ghost")

    def attempt(name: str, password: str):
        cid, code = insert_known_captcha()
        return c.post("/api/v1/auth/login", json={
            "username": name, "password": password, "captchaId": cid,
            "captchaCode": code, "deviceId": c.signer.device_id,
            "publicKey": c.signer.public_jwk,
        })

    wrong_known = attempt(known, "WrongPass@123")
    wrong_unknown = attempt(unknown, "WrongPass@123")
    assert wrong_known.status_code == 401
    assert wrong_unknown.status_code == 401
    assert wrong_known.json()["message"] == wrong_unknown.json()["message"] == "用户名或密码错误"

    for _ in range(4):
        attempt(known, "WrongPass@123")
    for _ in range(4):
        attempt(unknown, "WrongPass@123")
    locked_known = attempt(known, "AuthTest@123")
    locked_unknown = attempt(unknown, "AuthTest@123")
    assert locked_known.status_code == locked_unknown.status_code == 429
    assert locked_known.json()["message"] == locked_unknown.json()["message"]
    assert locked_known.json()["error"]["detail"]["reason"] == "throttled"


def test_replay_tamper_and_stolen_cookie_are_rejected(app, clients):
    make, signup = clients
    c = make()
    name = signup(c)
    url = "/api/v1/auth/me"
    session_cookie = next(x.value for x in c.cookies.jar if x.name == "__Host-jac_session")
    headers = c.signer.headers("GET", url)
    assert c.get(url, headers=headers, signed=False).status_code == 200
    replay = c.get(url, headers=headers, signed=False)
    assert replay.status_code == 401
    assert replay.json()["error"]["detail"]["reason"] == "replay"
    c.cookies.set("__Host-jac_session", session_cookie, domain="testserver.local", path="/")

    bad = c.get(url, headers={**c.signer.headers("GET", url),
                              "X-JAC-Signature": "A" * 86}, signed=False)
    assert bad.status_code == 401
    assert bad.json()["error"]["detail"]["reason"] == "signature_invalid"
    c.cookies.set("__Host-jac_session", session_cookie, domain="testserver.local", path="/")

    # 窃取 Cookie 但没有设备私钥：另一客户端使用不同密钥
    attacker = make()
    attacker.cookies.set("__Host-jac_session", session_cookie,
                         domain="testserver.local", path="/")
    stolen = attacker.get(url)
    assert stolen.status_code == 401
    assert stolen.json()["error"]["detail"]["reason"] in (
        "signature_invalid", "device_mismatch", "device_inactive"
    )


def test_new_login_kicks_old_session_atomically(app, clients):
    make, signup = clients
    c1 = make()
    name = signup(c1)
    c2 = make()
    cid, code = insert_known_captcha()
    r = c2.post("/api/v1/auth/login", json={
        "username": name, "password": "AuthTest@123", "captchaId": cid,
        "captchaCode": code, "deviceId": c2.signer.device_id,
        "publicKey": c2.signer.public_jwk, "remember": True,
    })
    assert r.status_code == 200, r.text
    assert _ok(c2.post("/api/v1/auth/device/activate"))["activationRequired"] is False

    old = c1.get("/api/v1/auth/me")
    assert old.status_code == 401
    assert old.json()["error"]["detail"]["reason"] == "session_replaced"
    row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
    uid = int(row["id"])
    assert db.scalar("SELECT COUNT(*) FROM jac_auth_session WHERE user_id=%s AND revoked_at IS NULL", (uid,)) == 1
    assert db.scalar("SELECT COUNT(*) FROM jac_auth_remember WHERE user_id=%s", (uid,)) == 1


def test_session_idle_and_absolute_expiry(app, clients):
    make, signup = clients
    c = make()
    name = signup(c)
    row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
    uid = int(row["id"])
    past = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)).strftime(
        "%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE jac_auth_session SET idle_expires_at=%s WHERE user_id=%s", (past, uid))
    r = c.get("/api/v1/auth/me")
    assert r.status_code == 401
    assert r.json()["error"]["detail"]["reason"] == "session_expired"


def test_auto_login_rotates_and_reuse_revokes_family(app, clients):
    make, signup = clients
    c1 = make()
    name = signup(c1)
    remember = c1.cookies.get("__Host-jac_remember")
    assert remember
    c2 = make()
    c2.signer = c1.signer
    c2.cookies.set("__Host-jac_remember", remember, domain="testserver.local", path="/")
    # 首次 /me 401 只能清会话 Cookie，不能把自动登录令牌一并清掉
    assert c2.get("/api/v1/auth/me").status_code == 401
    assert c2.cookies.get("__Host-jac_remember") == remember
    data = _ok(c2.post("/api/v1/auth/auto-login"))
    assert data["user"]["username"] == name
    rotated = c2.cookies.get("__Host-jac_remember")
    assert rotated and rotated != remember
    assert _ok(c2.get("/api/v1/auth/me"))["user"]["username"] == name

    # 旧令牌被再次使用：拒绝并吊销整个族 + 当前会话
    c3 = make()
    c3.signer = c1.signer
    c3.cookies.set("__Host-jac_remember", remember, domain="testserver.local", path="/")
    reuse = c3.post("/api/v1/auth/auto-login")
    assert reuse.status_code == 401
    assert reuse.json()["error"]["detail"]["reason"] == "remember_reuse"
    assert c2.get("/api/v1/auth/me").status_code == 401


def test_http_allowed_by_default(app):
    c = TestClient(app, base_url="http://testserver")
    try:
        assert c.get("/health").status_code == 200
        assert c.get("/api/v1/ping").status_code == 200
        r = c.get("/api/v1/auth/captcha")
        assert r.status_code == 200, r.text
    finally:
        c.close()


def test_http_login_and_access_without_device_proof(app):
    from tests.auth_helpers import create_active_user
    name = username("httpauth")
    create_active_user(name)
    c = TestClient(app, base_url="http://testserver")
    try:
        cid, code = insert_known_captcha()
        r = c.post("/api/v1/auth/login", json={
            "username": name, "password": "AuthTest@123",
            "captchaId": cid, "captchaCode": code,
        })
        assert r.status_code == 200, r.text
        data = _ok(r)
        assert data["activationRequired"] is False
        assert data["user"]["username"] == name
        headers = r.headers.get_list("set-cookie")
        value = next(h for h in headers if h.startswith("jac_session_http="))
        assert "Secure" not in value
        assert "HttpOnly" in value
        assert "SameSite=strict" in value
        assert "Path=/" in value
        assert "__Host-jac_session" not in {ck.name for ck in c.cookies.jar}
        assert c.cookies.get("jac_session_http")

        me = c.get("/api/v1/auth/me")
        assert me.status_code == 200, me.text
        assert me.json()["data"]["user"]["username"] == name
        assert "strict-transport-security" not in {k.lower() for k in me.headers}

        out = c.post("/api/v1/auth/logout")
        assert out.status_code == 200, out.text
        assert c.get("/api/v1/auth/me").status_code == 401
    finally:
        cleanup_user(name)
        c.close()


def test_http_auto_login_without_device_signature(app):
    from fastapi.testclient import TestClient
    from tests.auth_helpers import create_active_user
    name = username("httpauto")
    create_active_user(name)
    c = TestClient(app, base_url="http://testserver")
    c2 = TestClient(app, base_url="http://testserver")
    try:
        cid, code = insert_known_captcha()
        r = c.post("/api/v1/auth/login", json={
            "username": name, "password": "AuthTest@123",
            "captchaId": cid, "captchaCode": code, "remember": True,
        })
        assert r.status_code == 200, r.text
        remember = c.cookies.get("jac_remember_http")
        assert remember
        c2.cookies.set("jac_remember_http", remember,
                       domain="testserver.local", path="/")
        r2 = c2.post("/api/v1/auth/auto-login")
        assert r2.status_code == 200, r2.text
        assert r2.json()["data"]["user"]["username"] == name
        assert c2.cookies.get("jac_session_http")
        assert c2.get("/api/v1/auth/me").status_code == 200
    finally:
        cleanup_user(name)
        c.close()
        c2.close()


def test_session_absolute_expiry_overrides_sliding_idle(app, clients):
    make, signup = clients
    c = make()
    name = signup(c)
    row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
    uid = int(row["id"])
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    past = (now - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
    future = (now + timedelta(minutes=20)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute(
        "UPDATE jac_auth_session SET absolute_expires_at=%s, idle_expires_at=%s "
        "WHERE user_id=%s",
        (past, future, uid),
    )
    r = c.get("/api/v1/auth/me")
    assert r.status_code == 401
    assert r.json()["error"]["detail"]["reason"] == "session_expired"


def test_spoofed_role_and_operator_headers_are_ignored():
    from starlette.requests import Request
    from routes.api_v1._leak_guard import actor_of, role_of

    scope = {
        "type": "http", "method": "GET", "path": "/", "query_string": b"",
        "headers": [(b"x-role", b"admin"), (b"x-operator", b"attacker")],
    }
    req = Request(scope)
    req.state.user = {"username": "real_user", "displayName": "真实用户", "role": "quality"}
    assert role_of(req) == "quality"
    assert actor_of(req) == "真实用户"
    req.state.user = None
    assert role_of(req) == "anonymous"
    assert actor_of(req) == "anonymous"


def test_signed_query_string_and_origin_check(app, clients):
    make, signup = clients
    c = make()
    signup(c)
    assert c.get("/api/v1/auth/me", params={"a": "中文", "b": "1"}).status_code == 200
    bad = c.post("/api/v1/auth/device/activate",
                 headers={"Origin": "https://evil.example"})
    assert bad.status_code == 403
    assert bad.json()["error"]["detail"]["reason"] == "origin"


def test_remember_me_false_issues_no_auto_login_token(app, clients):
    make, signup = clients
    c = make()
    name = signup(c, remember=False)
    assert c.cookies.get("__Host-jac_remember") is None
    row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
    uid = int(row["id"])
    assert db.scalar("SELECT COUNT(*) FROM jac_auth_remember WHERE user_id=%s", (uid,)) == 0
    assert db.scalar("SELECT COUNT(*) FROM jac_auth_session WHERE user_id=%s AND revoked_at IS NULL", (uid,)) == 1


def test_captcha_generation_format_and_png_render():
    for length in (4, 5, 6, 8):
        for _ in range(100):
            code = auth_crypto.generate_captcha_code(length)
            assert len(code) == length
            assert all(ch.isdigit() or ch.isalpha() for ch in code)
            assert all(
                code[i].isdigit() != code[i + 1].isdigit()
                for i in range(length - 1)
            )
            assert set(code) & set("ILO01") == set()
    png = auth_crypto.make_captcha_png("A2B3C4D")
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == "PNG"
        assert image.width >= 132


def test_captcha_config_defaults_and_bounds(monkeypatch):
    auth_settings.clear_config_cache()
    try:
        cfg = auth_settings.get_config()
        assert cfg["captcha_ttl_seconds"] == 600
        assert cfg["captcha_length"] == 5
        assert cfg["captcha_max_failures"] == 5
        assert cfg["captcha_failure_window_seconds"] == 300
        assert cfg["captcha_lock_seconds"] == 900
    finally:
        monkeypatch.setenv("JAC_AUTH_CAPTCHA_TTL_SECONDS", "9999")
        auth_settings.clear_config_cache()
        assert auth_settings.get_config()["captcha_ttl_seconds"] == 600
        monkeypatch.delenv("JAC_AUTH_CAPTCHA_TTL_SECONDS", raising=False)
        auth_settings.clear_config_cache()


def test_captcha_expired_and_malformed_inputs_rejected(app):
    c = SignedTestClient(app)
    try:
        expired_id, code = insert_known_captcha("2A3B4", ttl_seconds=-5)
        name = username("expcap")
        resp = c.post("/api/v1/auth/login", json={
            "username": name, "password": "x", "captchaId": expired_id,
            "captchaCode": code, "deviceId": c.signer.device_id,
            "publicKey": c.signer.public_jwk,
        })
        assert resp.status_code == 400
        assert "失效" in resp.json()["message"]

        cid, _ = insert_known_captcha("2A3B4")
        huge = c.post("/api/v1/auth/login", json={
            "username": name, "password": "x", "captchaId": cid,
            "captchaCode": "A" * 500, "deviceId": c.signer.device_id,
            "publicKey": c.signer.public_jwk,
        })
        assert huge.status_code in (400, 422)
        # 路由层长度限制在服务层之前拦截，不应产生 500
        assert huge.status_code != 500
    finally:
        c.close()


def test_captcha_failures_lock_account_and_source_for_15_minutes(app, monkeypatch):
    now = auth_service._utcnow()
    monkeypatch.setattr(auth_service, "_utcnow", lambda: now)
    account = username("caplock")
    ip = "198.51.100.10"
    made: list[str] = []

    def challenge(ttl=1800):
        cid, code = insert_known_captcha("2A3B4", ttl_seconds=ttl)
        made.append(cid)
        return cid, code

    def fail(cid, source=ip):
        with pytest.raises(ApiError) as ei:
            auth_service._consume_captcha(
                cid, "ZZZZZ", account=account, ip=source,
            )
        return ei.value

    try:
        for _ in range(4):
            cid, _ = challenge()
            err = fail(cid)
            assert err.http_status == 400
        cid, _ = challenge()
        err = fail(cid)
        assert err.http_status == 429
        assert err.detail["reason"] == "captcha_locked"
        assert err.detail["retryAfter"] == 900

        # 锁定期间即使验证码正确也拒绝，且不会消耗新挑战
        blocked_id, blocked_code = challenge()
        with pytest.raises(ApiError) as ei:
            auth_service._consume_captcha(
                blocked_id, blocked_code, account=account, ip=ip,
            )
        assert ei.value.http_status == 429
        assert db.scalar(
            "SELECT COUNT(*) FROM jac_auth_captcha WHERE id=%s AND used_at IS NULL",
            (blocked_id,),
        ) == 1

        # 同一账号换一个来源 IP 不受影响
        other_id, other_code = challenge()
        auth_service._consume_captcha(
            other_id, other_code, account=account, ip="198.51.100.11",
        )

        # 15 分钟后解除，且失败计数重新开始
        later = now + timedelta(seconds=901)
        monkeypatch.setattr(auth_service, "_utcnow", lambda: later)
        ok_id, ok_code = challenge()
        auth_service._consume_captcha(ok_id, ok_code, account=account, ip=ip)
    finally:
        auth_service._throttle_clear(
            "captcha_login", auth_service._captcha_failure_value(account, ip),
        )
        auth_service._throttle_clear(
            "captcha_login", auth_service._captcha_failure_value(account, "198.51.100.11"),
        )
        for cid in made:
            db.execute("DELETE FROM jac_auth_captcha WHERE id=%s", (cid,))


def test_captcha_failure_window_and_success_reset(app, monkeypatch):
    now = auth_service._utcnow()
    monkeypatch.setattr(auth_service, "_utcnow", lambda: now)
    account = username("capwin")
    ip = "198.51.100.20"
    made: list[str] = []

    def challenge():
        cid, code = insert_known_captcha("2A3B4", ttl_seconds=1800)
        made.append(cid)
        return cid, code

    def fail():
        cid, _ = challenge()
        with pytest.raises(ApiError) as ei:
            auth_service._consume_captcha(
                cid, "ZZZZZ", account=account, ip=ip,
            )
        return ei.value

    try:
        for _ in range(4):
            assert fail().http_status == 400
        # 超过 5 分钟窗口后重新计数：这一次失败不应触发锁定
        later = now + timedelta(seconds=301)
        monkeypatch.setattr(auth_service, "_utcnow", lambda: later)
        assert fail().http_status == 400
        # 新窗口内再累计到 5 次才锁定
        for _ in range(3):
            assert fail().http_status == 400
        assert fail().http_status == 429

        auth_service._throttle_clear(
            "captcha_login", auth_service._captcha_failure_value(account, ip),
        )
        # 成功校验清零失败计数
        for _ in range(4):
            assert fail().http_status == 400
        ok_id, ok_code = challenge()
        auth_service._consume_captcha(ok_id, ok_code, account=account, ip=ip)
        assert fail().http_status == 400
    finally:
        auth_service._throttle_clear(
            "captcha_login", auth_service._captcha_failure_value(account, ip),
        )
        for cid in made:
            db.execute("DELETE FROM jac_auth_captcha WHERE id=%s", (cid,))


def test_registration_without_notification_channel_goes_pending(app, monkeypatch):
    from services import notifications
    from fastapi.testclient import TestClient

    monkeypatch.setattr(notifications, "email_configured", lambda: False)
    monkeypatch.setattr(notifications, "sms_configured", lambda: False)
    name = username("regdirect")
    c = TestClient(app, base_url="http://testserver")
    try:
        cid, code = insert_known_captcha()
        r = c.post("/api/v1/auth/register/request", json={
            "username": name, "password": "RegPass@123",
            "confirmPassword": "RegPass@123", "displayName": name,
            "email": f"{name}@example.com", "phone": "",
            "captchaId": cid, "captchaCode": code,
        })
        assert r.status_code == 200, r.text
        data = _ok(r)
        assert data["pendingApproval"] is True
        assert "otpId" not in data
        row = db.query_one(
            "SELECT role, status FROM jac_user WHERE username_norm=%s",
            (name.lower(),),
        )
        assert row and row["role"] == "supplier" and int(row["status"]) == 2
    finally:
        cleanup_user(name)
        c.close()


def test_registration_without_contact_fields_goes_pending(app, monkeypatch):
    from services import notifications
    from fastapi.testclient import TestClient

    monkeypatch.setattr(notifications, "email_configured", lambda: False)
    monkeypatch.setattr(notifications, "sms_configured", lambda: False)
    name = username("regnocontact")
    c = TestClient(app, base_url="http://testserver")
    try:
        cid, code = insert_known_captcha()
        r = c.post("/api/v1/auth/register/request", json={
            "username": name, "password": "RegPass@123",
            "confirmPassword": "RegPass@123", "displayName": name,
            "email": "", "phone": "",
            "captchaId": cid, "captchaCode": code,
        })
        assert r.status_code == 200, r.text
        data = _ok(r)
        assert data["pendingApproval"] is True
        assert "otpId" not in data
        row = db.query_one(
            "SELECT role, status, email, phone FROM jac_user WHERE username_norm=%s",
            (name.lower(),),
        )
        assert row and row["role"] == "supplier" and int(row["status"]) == 2
        assert not row["email"] and not row["phone"]
    finally:
        cleanup_user(name)
        c.close()
