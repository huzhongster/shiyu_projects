"""F-PLT-4xx 账号有效期（``sys_user.expire_at``）。

覆盖三条主线：

1. **日期语义**：纯日期入参归一化为当日 23:59:59，``null`` = 永久有效；
2. **登录与鉴权闸门**：到期后登录被拒（或受限登录），存量令牌下一次请求即失效；
3. **管理员写入面**：设置 / 顺延 / 批量 三个接口的边界与权限。

用例自建临时账号并在结束时删除，避免污染其它用例。
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from tests.conftest import STAFF_PASSWORD, api_of, make_client, run

ACCOUNT_EXPIRED = 40201
VALIDATION = 40001
MISSING_PARAM = 40002
UNAUTHENTICATED = 40101


def _account(prefix: str = "exp") -> str:
    return f"{prefix}{uuid.uuid4().hex[:8]}"


def _future(days: int = 30) -> str:
    return (dt.date.today() + dt.timedelta(days=days)).strftime("%Y-%m-%d")


def _past(days: int = 1) -> str:
    return (dt.date.today() - dt.timedelta(days=days)).strftime("%Y-%m-%d")


@pytest.mark.smoke
def test_set_expire_normalizes_to_end_of_day(seeded):
    """T2：只传日期时，落库时刻为当日 23:59:59；``null`` 恢复永久有效。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            account = _account()
            user = await api.ok("POST", "/api/v1/users", json={"account": account, "name": "有效期-01"})
            try:
                data = await api.ok(
                    "PUT", f"/api/v1/users/{user['id']}/expire",
                    json={"expireAt": _future(30), "reason": "回归设置"},
                )
                assert data["expireAt"][:10] == _future(30), data["expireAt"]
                assert "23:59:59" in data["expireAt"]
                state = data["accountState"]
                assert state["state"] in ("NORMAL", "SOON")
                assert state["daysLeft"] == 30
                assert state["renewable"] is False

                cleared = await api.ok(
                    "PUT", f"/api/v1/users/{user['id']}/expire", json={"expireAt": None}
                )
                assert cleared["expireAt"] is None
                assert cleared["accountState"]["state"] == "NONE"
                assert cleared["accountState"]["message"] == "永久有效"
            finally:
                await api.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())


@pytest.mark.smoke
def test_expired_account_cannot_use_business_but_can_renew(seeded):
    """T3：到期后业务接口 40201，续费中心与账号信息仍可访问。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "有效期-02"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD,
                                    cache_key=f"expiry:{account}")
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _future(10)})
                me = await mine.ok("GET", "/api/v1/auth/me")
                assert me["accountState"]["state"] in ("NORMAL", "SOON")

                # 到期：存量令牌立即失效于业务路径
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _past(1)})
                body = await mine.fail(
                    "POST", "/api/v1/scan/resolve", ACCOUNT_EXPIRED,
                    json={"content": "NO-SUCH-CODE"},
                )
                detail = body["data"]["detail"]
                assert "23:59:59" in detail["expireAt"]
                assert detail["renewPath"] == "/billing"

                # 白名单：续费中心仍可访问，且能看到 EXPIRED
                state = await mine.ok("GET", "/api/v1/billing/account")
                assert state["state"] == "EXPIRED"
                assert state["canUseBusiness"] is False
                plans = await mine.ok("GET", "/api/v1/billing/plans")
                assert "items" in plans

                # 恢复后业务路径重新可用
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _future(5)})
                active = await mine.call(
                    "POST", "/api/v1/scan/resolve", json={"content": "NO-SUCH-CODE"}
                )
                assert active["code"] != ACCOUNT_EXPIRED
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())


@pytest.mark.contract
def test_renew_extends_from_max_of_now_and_current(seeded):
    """T2：``renew`` 的基准是 ``max(now, 原有效期)``——提前续费不浪费天数。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            user = await api.ok("POST", "/api/v1/users",
                                json={"account": _account(), "name": "有效期-03"})
            try:
                first = await api.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                                     json={"expireAt": _future(100)})
                base = dt.datetime.strptime(first["expireAt"][:10], "%Y-%m-%d").date()
                renewed = await api.ok("POST", f"/api/v1/users/{user['id']}/renew",
                                       json={"days": 30})
                assert renewed["expireAt"][:10] == (base + dt.timedelta(days=30)).strftime("%Y-%m-%d")

                # 过期后续费：从今天起算，而不是从过去起算
                await api.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                             json={"expireAt": _past(20)})
                again = await api.ok("POST", f"/api/v1/users/{user['id']}/renew",
                                     json={"days": 10})
                expect = (dt.date.today() + dt.timedelta(days=10)).strftime("%Y-%m-%d")
                assert again["expireAt"][:10] == expect

                # 直接指定到期日
                fixed = await api.ok("POST", f"/api/v1/users/{user['id']}/renew",
                                     json={"expireAt": _future(365)})
                assert "23:59:59" in fixed["expireAt"]
            finally:
                await api.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())


@pytest.mark.contract
def test_expiry_endpoints_boundaries(seeded):
    """T4：非法日期 / 缺参 / 批量越权与不存在的用户。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            a = await api.ok("POST", "/api/v1/users", json={"account": _account(), "name": "有效期-04"})
            b = await api.ok("POST", "/api/v1/users", json={"account": _account(), "name": "有效期-05"})
            try:
                await api.fail("PUT", f"/api/v1/users/{a['id']}/expire",
                               VALIDATION, json={"expireAt": "不是日期"})
                await api.fail("POST", f"/api/v1/users/{a['id']}/renew", MISSING_PARAM, json={})
                await api.fail("PUT", "/api/v1/users/99999999/expire",
                               40401, json={"expireAt": _future(1)})

                result = await api.ok("POST", "/api/v1/users/batch-expire", json={
                    "userIds": [a["id"], b["id"], 99999999],
                    "mode": "SET",
                    "expireAt": _future(7),
                })
                assert result["updated"] == 2
                assert len(result["errors"]) == 1

                extended = await api.ok("POST", "/api/v1/users/batch-expire", json={
                    "userIds": [a["id"]],
                    "mode": "EXTEND",
                    "days": 3,
                })
                assert extended["updated"] == 1

                await api.fail("POST", "/api/v1/users/batch-expire", 40007,
                               json={"userIds": [a["id"]], "mode": "NOPE"})
            finally:
                await api.ok("DELETE", f"/api/v1/users/{a['id']}")
                await api.ok("DELETE", f"/api/v1/users/{b['id']}")

    run(_case())


@pytest.mark.contract
def test_expiry_write_requires_permission(seeded):
    """T6：无 ``system:user:edit`` 的角色不能给自己续命。"""

    async def _case() -> None:
        async with make_client() as client:
            from tests.conftest import api_by_role

            worker = await api_by_role(client, "R3")
            me = await worker.ok("GET", "/api/v1/auth/me")
            await worker.fail_any(
                "PUT", f"/api/v1/users/{me['id']}/expire",
                40301, 40302, json={"expireAt": _future(999)},
            )

    run(_case())


@pytest.mark.contract
def test_expired_token_refresh_keeps_limited_session(seeded):
    """T2：受限登录模式下 ``refresh`` 仍可用，业务路径仍被拦。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "有效期-06"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD,
                                    cache_key=f"expiry2:{account}")
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _past(3)})
                # 受限登录：密码正确仍可登录，但只能进续费/账号相关路径
                login_body = await mine.ok("POST", "/api/v1/auth/login",
                                           json={"account": account, "password": STAFF_PASSWORD})
                assert login_body["user"]["accountState"]["state"] == "EXPIRED"
                fresh = mine.with_token(login_body["accessToken"])
                await fresh.ok("GET", "/api/v1/billing/account")
                await fresh.fail("POST", "/api/v1/scan/resolve", ACCOUNT_EXPIRED,
                                 json={"content": "NO-SUCH-CODE"})

                refreshed = await fresh.ok("POST", "/api/v1/auth/refresh",
                                           json={"refreshToken": login_body["refreshToken"]})
                assert refreshed["accessToken"]
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())


@pytest.mark.contract
def test_unauth_billing_account_rejected(seeded):
    """T4：无令牌访问续费中心仍然 40101（白名单不等于免登录）。"""

    async def _case() -> None:
        async with make_client() as client:
            from tests.support.api import Api

            anon = Api(client)
            await anon.fail("GET", "/api/v1/billing/account", UNAUTHENTICATED)
            await anon.fail("GET", "/api/v1/billing/plans", UNAUTHENTICATED)

    run(_case())


def test_user_list_filters_by_expire_state(seeded):
    """T8：``GET /users?expireState=...`` 四个档位各自命中正确的账号。

    前端「有效期」筛选依赖这个服务端过滤，否则跨页时结果会错乱
    （只过滤当前页 = 假筛选）。
    """

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            prefix = _account("expf")
            made: list[int] = []
            try:
                plan = (("EXPIRED", _past(1)), ("SOON", _future(2)), ("NONE", None),
                        ("NORMAL", _future(60)))
                for index, (_, expire) in enumerate(plan):
                    user = await api.ok(
                        "POST", "/api/v1/users",
                        json={"account": f"{prefix}{index}", "name": f"筛选{index}"},
                    )
                    made.append(user["id"])
                    await api.ok(
                        "PUT", f"/api/v1/users/{user['id']}/expire",
                        json={"expireAt": expire},
                    )

                async def accounts(state: str) -> set[str]:
                    data = await api.ok(
                        "GET", "/api/v1/users",
                        params={"keyword": prefix, "pageSize": 50, "expireState": state},
                    )
                    return {row["account"] for row in data["list"]}

                assert await accounts("EXPIRED") == {f"{prefix}0"}
                assert await accounts("SOON") == {f"{prefix}1"}
                assert await accounts("NONE") == {f"{prefix}2"}
                assert await accounts("NORMAL") == {f"{prefix}3"}
                # 未传过滤条件：四个都在
                every = await api.ok(
                    "GET", "/api/v1/users", params={"keyword": prefix, "pageSize": 50}
                )
                assert {row["account"] for row in every["list"]} == {
                    f"{prefix}{index}" for index in range(4)
                }
            finally:
                for user_id in made:
                    await api.ok("DELETE", f"/api/v1/users/{user_id}")

    run(_case())
