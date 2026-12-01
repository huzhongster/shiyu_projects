"""权限与鉴权：未登录、越权、角色权限目录。"""

from __future__ import annotations

from tests.conftest import STAFF_PASSWORD, auth_headers, db_id, login, make_client, run


def test_unauthenticated_is_rejected() -> None:
    async def _case() -> None:
        async with make_client() as client:
            resp = await client.get("/api/v1/work-orders")
            body = resp.json()
            assert resp.status_code == 401
            assert body["code"] != 0
            assert body["traceId"]

    run(_case())


def test_invalid_token_is_rejected() -> None:
    async def _case() -> None:
        async with make_client() as client:
            resp = await client.get("/api/v1/work-orders",
                                    headers={"Authorization": "Bearer not-a-token"})
            assert resp.status_code == 401
            assert resp.json()["code"] != 0

    run(_case())


def test_worker_cannot_create_work_order() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client, "worker", STAFF_PASSWORD)
            resp = await client.post(
                "/api/v1/work-orders", headers=headers,
                json={"productId": db_id("product", "P001"), "planQty": 5},
            )
            body = resp.json()
            assert resp.status_code in (403, 400)
            assert body["code"] != 0

            # 但可以查看自己的任务
            resp = await client.get("/api/v1/tasks/mine", headers=headers)
            assert resp.json()["code"] == 0

    run(_case())


def test_admin_sees_permission_catalog() -> None:
    async def _case() -> None:
        async with make_client() as client:
            headers = await auth_headers(client)
            resp = await client.get("/api/v1/roles/permission-catalog",
                                    headers=headers)
            body = resp.json()
            assert body["code"] == 0
            catalog = body["data"]
            assert catalog, "权限目录不应为空"

            me = (await client.get("/api/v1/auth/me", headers=headers)).json()["data"]
            assert me["account"] == "admin"
            assert me["permissions"], "管理员应拥有权限集合"

    run(_case())


def test_login_with_wrong_password_is_rejected() -> None:
    async def _case() -> None:
        async with make_client() as client:
            resp = await client.post("/api/v1/auth/login",
                                     json={"account": "admin", "password": "bad-pwd"})
            body = resp.json()
            assert body["code"] != 0
            assert resp.status_code in (400, 401)

    run(_case())


def test_refresh_token_roundtrip() -> None:
    async def _case() -> None:
        async with make_client() as client:
            data = await login(client, "admin")
            resp = await client.post("/api/v1/auth/refresh",
                                     json={"refreshToken": data["refreshToken"]})
            body = resp.json()
            assert body["code"] == 0, body
            assert body["data"]["accessToken"]

    run(_case())
