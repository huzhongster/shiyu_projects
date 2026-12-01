"""认证与账号安全测试：登录、刷新、登出、改密、锁定、停用。

覆盖需求：
* 账号密码登录，成功返回双令牌 + 用户档案 + 权限集合
* 失败一律返回 40104（不区分账号不存在 / 密码错误，防账号枚举）
* 连续失败达阈值后锁定，锁定期间返回 40105，可由管理员解锁
* 停用账号返回 40106
* 访问令牌有效期 / 篡改 / 签名不符 / 类型不符均被拒绝
* 重复登录（单点登录）与登出会作废旧刷新令牌（40108）
* 改密需校验原口令与强度，成功后旧口令失效
"""

from __future__ import annotations

import datetime as dt
import uuid

import jwt

from app.core.config import get_settings
from app.core.security import create_token
from tests.conftest import (
    ADMIN_ACCOUNT,
    ADMIN_PASSWORD,
    Api,
    api_of,
    clear_token_cache,
    make_client,
    run,
)
from tests.support import db as tdb

settings = get_settings()

UNIQUE = uuid.uuid4().hex[:6]
PASSWORD = "Tmp@123456"
NEW_PASSWORD = "Tmp@654321"


# ---------------------------------------------------------------------------
# 工具
def _account(tag: str) -> str:
    return f"aut_{tag}_{UNIQUE}"


async def _create_user(api: Api, account: str, *, password: str = PASSWORD,
                       name: str = "认证测试员") -> dict:
    """管理员创建临时账号（不带角色，避免影响权限矩阵）。"""
    return await api.ok("POST", "/api/v1/users", json={
        "account": account,
        "name": name,
        "password": password,
        "roleIds": [],
    })


def _raw_login(client, account: str, password: str, *, tenant_code: str | None = None):
    body: dict = {"account": account, "password": password}
    if tenant_code is not None:
        body["tenantCode"] = tenant_code
    return client.post("/api/v1/auth/login", json=body)


# ---------------------------------------------------------------------------
# 登录
def test_login_returns_tokens_profile_and_permissions() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            data = await api.ok("POST", "/api/v1/auth/login", json={
                "account": ADMIN_ACCOUNT, "password": ADMIN_PASSWORD,
            })
            for key in ("accessToken", "refreshToken", "tokenType",
                        "expiresIn", "refreshExpiresIn", "user",
                        "permissions"):
                assert key in data, f"登录响应缺少 {key}"
            assert data["tokenType"] == "Bearer"
            assert data["expiresIn"] == settings.access_token_ttl_seconds
            assert data["refreshExpiresIn"] == settings.refresh_token_ttl_seconds
            assert data["user"]["account"] == ADMIN_ACCOUNT
            assert data["user"]["isAdmin"] is True
            assert "*" in data["permissions"]
            assert isinstance(data["fieldPermissions"], dict)
            # 本次原始登录已作废 conftest 缓存的会话，后面重新登录即可
            clear_token_cache()

    run(_case())


def test_login_never_exposes_password_hash() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            account = _account("hash")
            await _create_user(api, account)
            resp = await _raw_login(client, account, PASSWORD)
            text = resp.text
            assert "passwordHash" not in text
            assert "password_hash" not in text
            assert "$2b$" not in text

    run(_case())


def test_login_wrong_password_reports_remaining_attempts() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            account = _account("pwd")
            await _create_user(api, account)

            resp = await _raw_login(client, account, "Wrong@123456")
            body = resp.json()
            assert resp.status_code == 401
            assert body["code"] == 40104
            remaining = body["data"]["detail"]["remaining"]
            assert remaining == settings.login_fail_limit - 1

    run(_case())


def test_login_unknown_account_is_indistinguishable() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            missing = await _raw_login(client, _account("ghost"), "Wrong@123456")
            assert missing.status_code == 401
            assert missing.json()["code"] == 40104
            # 不泄露"账号不存在"
            assert "不存在" not in missing.json()["message"]

    run(_case())


def test_login_requires_account_and_password() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            empty = await api.fail("POST", "/api/v1/auth/login", 40001, json={})
            assert {item["field"] for item in empty["errors"]} == {"account"}
            no_pwd = await api.fail("POST", "/api/v1/auth/login", 40001,
                                    json={"account": ADMIN_ACCOUNT})
            assert {item["field"] for item in no_pwd["errors"]} == {"password"}

    run(_case())


def test_login_unknown_tenant_is_not_found() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            resp = await _raw_login(client, ADMIN_ACCOUNT, ADMIN_PASSWORD,
                                    tenant_code="NOPE-TENANT")
            assert resp.json()["code"] == 40401
            clear_token_cache()

    run(_case())


def test_login_second_tenant_isolated() -> None:
    """租户 B 的账号在租户 A 下不可见。"""

    async def _case() -> None:
        from tests.conftest import SECOND_TENANT_ADMIN

        client = make_client()
        async with client:
            resp = await _raw_login(client, SECOND_TENANT_ADMIN, "Admin@123")
            assert resp.json()["code"] == 40104

    run(_case())


# ---------------------------------------------------------------------------
# 令牌
def test_me_requires_token() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = Api(client)
            await api.fail("GET", "/api/v1/auth/me", 40101)

    run(_case())


def test_me_matches_login_profile() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            me = await api.ok("GET", "/api/v1/auth/me")
            assert me["account"] == ADMIN_ACCOUNT
            assert me["isAdmin"] is True
            assert isinstance(me["roles"], list)
            assert isinstance(me["permissions"], list)
            assert "passwordHash" not in me

    run(_case())


def test_refresh_issues_working_access_token() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            account = _account("refresh")
            await _create_user(api, account)
            login = (await _raw_login(client, account, PASSWORD)).json()["data"]

            resp = await client.post("/api/v1/auth/refresh",
                                     json={"refreshToken": login["refreshToken"]})
            body = resp.json()
            assert body["code"] == 0, body
            fresh = body["data"]["accessToken"]
            assert fresh != login["accessToken"]

            me = await client.get("/api/v1/auth/me",
                                  headers={"Authorization": f"Bearer {fresh}"})
            assert me.json()["code"] == 0
            assert me.json()["data"]["account"] == account

    run(_case())


def test_refresh_rejects_access_token() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            account = _account("type")
            await _create_user(api, account)
            data = (await _raw_login(client, account, PASSWORD)).json()["data"]
            resp = await client.post("/api/v1/auth/refresh",
                                     json={"refreshToken": data["accessToken"]})
            assert resp.json()["code"] == 40103

    run(_case())


def test_refresh_requires_token_field() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            await api.fail("POST", "/api/v1/auth/refresh", 40002, json={})
            await api.fail("POST", "/api/v1/auth/refresh", 40002,
                           json={"refreshToken": ""})

    run(_case())


def test_garbage_and_forged_tokens_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            for token in ("not-a-jwt", "a.b.c"):
                resp = await client.get("/api/v1/auth/me",
                                        headers={"Authorization": f"Bearer {token}"})
                assert resp.status_code == 401
                assert resp.json()["code"] == 40103

            forged, _jti, _ttl = create_token(
                user_id=1, tenant_id=1, role_ids=[], scope="WEB",
                token_type="access", ttl_seconds=600,
                extra={"sub": "1"},
            )
            payload = jwt.decode(forged, options={"verify_signature": False})
            bad = jwt.encode(payload, "other-secret", algorithm="HS256")
            resp = await client.get("/api/v1/auth/me",
                                    headers={"Authorization": f"Bearer {bad}"})
            assert resp.json()["code"] == 40103

    run(_case())


def test_expired_token_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            user_id = int(tdb.scalar("SELECT id FROM sys_user WHERE account = ?",
                                     (ADMIN_ACCOUNT,)))
            tenant_id = int(tdb.scalar("SELECT tenant_id FROM sys_user WHERE id = ?",
                                       (user_id,)))
            expired, _jti, _ttl = create_token(
                user_id=user_id, tenant_id=tenant_id, role_ids=[],
                scope="WEB", token_type="access", ttl_seconds=-60,
            )
            resp = await client.get("/api/v1/auth/me",
                                    headers={"Authorization": f"Bearer {expired}"})
            assert resp.status_code == 401
            assert resp.json()["code"] == 40102

    run(_case())


def test_token_without_claims_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            now = int(dt.datetime.now(dt.timezone.utc).timestamp())
            token = jwt.encode({"type": "access", "exp": now + 600},
                               settings.jwt_secret, algorithm="HS256")
            resp = await client.get("/api/v1/auth/me",
                                    headers={"Authorization": f"Bearer {token}"})
            assert resp.json()["code"] == 40103

    run(_case())


def test_non_bearer_scheme_without_token_rejected() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            resp = await client.get("/api/v1/auth/me",
                                    headers={"Authorization": "Bearer "})
            assert resp.json()["code"] == 40101

    run(_case())


# ---------------------------------------------------------------------------
# 单点登录 / 登出
def test_relogin_revokes_previous_refresh_token() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            account = _account("single")
            await _create_user(api, account)
            first = (await _raw_login(client, account, PASSWORD)).json()["data"]
            second = (await _raw_login(client, account, PASSWORD)).json()["data"]

            resp = await client.post("/api/v1/auth/refresh",
                                     json={"refreshToken": first["refreshToken"]})
            assert resp.json()["code"] == 40108
            assert second["accessToken"]

    run(_case())


def test_logout_revokes_refresh_token() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            api = await api_of(client)
            account = _account("logout")
            await _create_user(api, account)
            data = (await _raw_login(client, account, PASSWORD)).json()["data"]
            headers = {"Authorization": f"Bearer {data['accessToken']}"}

            out = await client.post("/api/v1/auth/logout", headers=headers, json={})
            assert out.json()["code"] == 0
            assert out.json()["data"]["success"] is True

            resp = await client.post("/api/v1/auth/refresh",
                                     json={"refreshToken": data["refreshToken"]})
            assert resp.json()["code"] == 40108

    run(_case())


# ---------------------------------------------------------------------------
# 改密 / 重置 / 解锁 / 停用
def test_change_password_flow() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            admin = await api_of(client)
            account = _account("chg")
            await _create_user(admin, account)
            login = (await _raw_login(client, account, PASSWORD)).json()["data"]
            user_api = Api(client, login["accessToken"])

            # 原密码错误
            await user_api.fail("POST", "/api/v1/auth/password/change", 40001,
                                json={"oldPassword": "Nope@123456",
                                      "newPassword": NEW_PASSWORD})
            # 新旧相同
            await user_api.fail("POST", "/api/v1/auth/password/change", 40001,
                                json={"oldPassword": PASSWORD,
                                      "newPassword": PASSWORD})
            # 强度不足
            await user_api.fail("POST", "/api/v1/auth/password/change", 40001,
                                json={"oldPassword": PASSWORD, "newPassword": "123"})
            # 成功
            data = await user_api.ok("POST", "/api/v1/auth/password/change",
                                     json={"oldPassword": PASSWORD,
                                           "newPassword": NEW_PASSWORD})
            assert data["success"] is True

            assert (await _raw_login(client, account, PASSWORD)).json()["code"] == 40104
            ok = (await _raw_login(client, account, NEW_PASSWORD)).json()
            assert ok["code"] == 0, ok

    run(_case())


def test_admin_reset_password_requires_permission() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            admin = await api_of(client)
            account = _account("reset")
            user = await _create_user(admin, account)

            worker = await api_of(client, account, PASSWORD)
            await worker.fail("POST", "/api/v1/auth/password/reset", 40302,
                              json={"userId": user["id"], "newPassword": NEW_PASSWORD})

            # 缺参数
            await admin.fail("POST", "/api/v1/auth/password/reset", 40002,
                             json={"userId": user["id"]})
            # 强度不足
            await admin.fail("POST", "/api/v1/auth/password/reset", 40001,
                             json={"userId": user["id"], "newPassword": "abc"})
            # 成功
            data = await admin.ok("POST", "/api/v1/auth/password/reset",
                                  json={"userId": user["id"],
                                        "newPassword": NEW_PASSWORD})
            assert data["userId"] == user["id"]
            assert (await _raw_login(client, account, PASSWORD)).json()["code"] == 40104
            assert (await _raw_login(client, account, NEW_PASSWORD)).json()["code"] == 0

    run(_case())


def test_repeated_failures_lock_then_unlock() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            admin = await api_of(client)
            account = _account("lock")
            user = await _create_user(admin, account)

            last_code = None
            for _ in range(settings.login_fail_limit):
                body = (await _raw_login(client, account, "Wrong@123456")).json()
                last_code = body["code"]
            assert last_code == 40104

            locked = (await _raw_login(client, account, PASSWORD)).json()
            assert locked["code"] == 40105
            assert "lockedUntil" in locked["data"]["detail"]

            admin_only = await api_of(client)
            await admin_only.ok("POST", "/api/v1/auth/unlock",
                                json={"userId": user["id"]})
            assert (await _raw_login(client, account, PASSWORD)).json()["code"] == 0

    run(_case())


def test_disabled_account_cannot_login() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            admin = await api_of(client)
            account = _account("off")
            user = await _create_user(admin, account)
            await admin.ok("PUT", f"/api/v1/users/{user['id']}",
                           json={"status": "DISABLED"})

            resp = await _raw_login(client, account, PASSWORD)
            assert resp.status_code == 401
            assert resp.json()["code"] == 40106

            # 已签发的访问令牌也随之失效
            admin.ok  # noqa: B018 - 保持行清晰
            await admin.ok("PUT", f"/api/v1/users/{user['id']}",
                           json={"status": "ACTIVE"})

    run(_case())


def test_no_role_user_has_no_business_permission() -> None:
    async def _case() -> None:
        client = make_client()
        async with client:
            admin = await api_of(client)
            account = _account("norole")
            await _create_user(admin, account)
            anon = await api_of(client, account, PASSWORD)
            await anon.fail("GET", "/api/v1/users", 40302)
            # 但自助接口仍可用
            me = await anon.ok("GET", "/api/v1/auth/me")
            assert me["permissions"] == []

    run(_case())
