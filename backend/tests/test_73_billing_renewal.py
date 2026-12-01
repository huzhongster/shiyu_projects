"""F-PLT-4xx 在线续费：套餐 / 订单 / 支付回调 / 退款 / 到期预警。

关注四件「容易错且代价高」的事：

1. **金额与到期日**：预览与实际入账一致，金额只走整数分；
2. **回调幂等**：同一 ``channelTradeNo`` 重复回调只顺延一次；
3. **状态机**：CANCELLED / CLOSED 的订单不可支付，PAID 才能退款；
4. **到期预警**：同一账号同一档位只推一次，续费后重新起算。
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from tests.conftest import STAFF_PASSWORD, api_of, make_client, run
from tests.support import db as tdb

ORDER_NOT_PAYABLE = 40202
PAY_CHANNEL_UNSUPPORTED = 40203
PAY_CALLBACK_INVALID = 40204
PLAN_UNAVAILABLE = 40205


def _code(prefix: str = "PLAN") -> str:
    return f"{prefix}{uuid.uuid4().hex[:6].upper()}"


def _account() -> str:
    return f"bill{uuid.uuid4().hex[:8]}"


def _future(days: int) -> str:
    return (dt.date.today() + dt.timedelta(days=days)).strftime("%Y-%m-%d")


async def _make_plan(api, *, days: int = 365, price: int = 1990, status: str = "ON") -> dict:
    return await api.ok("POST", "/api/v1/billing/admin/plans", json={
        "code": _code(),
        "name": f"回归套餐-{days}天",
        "durationDays": days,
        "priceCents": price,
        "originalPriceCents": price + 1000,
        "status": status,
    })


@pytest.mark.smoke
def test_plan_and_order_flow_extends_expiry(seeded):
    """T2：套餐 → 下单 → 支付回调 → 账号顺延，预览与实际一致。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            plan = await _make_plan(admin, days=30, price=990)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "续费-01"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD, cache_key=f"bill:{account}")
                before = await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                                         json={"expireAt": _future(10)})
                assert before["expireAt"][:10] == _future(10)

                listed = await mine.ok("GET", "/api/v1/billing/plans")
                assert any(item["id"] == plan["id"] for item in listed["items"])

                quote = await mine.ok("POST", "/api/v1/billing/preview",
                                      json={"planId": plan["id"]})
                assert quote["amountCents"] == 990
                expect_after = (dt.date.today() + dt.timedelta(days=40)).strftime("%Y-%m-%d")
                assert quote["expireAtAfter"] == expect_after

                order = await mine.ok("POST", "/api/v1/billing/orders",
                                      json={"planId": plan["id"], "clientUuid": uuid.uuid4().hex})
                assert order["status"] == "PENDING"
                assert order["amountYuan"] == 9.9
                assert order["orderNo"].startswith("PA")

                # 幂等：同一 clientUuid 再提交一次，回放同一张订单
                replay = await mine.ok("POST", "/api/v1/billing/orders",
                                        json={"planId": plan["id"], "clientUuid": order["clientUuid"]})
                assert replay["orderNo"] == order["orderNo"]

                pay = await mine.ok("POST", f"/api/v1/billing/orders/{order['orderNo']}/pay",
                                    json={"channel": "MOCK"})
                assert pay["channel"] == "MOCK" and pay["mock"] is True

                from tests.support.api import Api

                anon = Api(client)
                done = await anon.ok(
                    "POST", "/api/v1/billing/callback/MOCK",
                    json={"orderNo": order["orderNo"], "tradeNo": pay["tradeNo"],
                          "amountCents": 990, "sign": pay["sign"]},
                )
                assert done["alreadyPaid"] is False

                state = await mine.ok("GET", "/api/v1/billing/account")
                assert state["expireAt"][:10] == expect_after

                # 重复回调：不再顺延
                again = await anon.ok(
                    "POST", "/api/v1/billing/callback/MOCK",
                    json={"orderNo": order["orderNo"], "tradeNo": pay["tradeNo"],
                          "amountCents": 990, "sign": pay["sign"]},
                )
                assert again["alreadyPaid"] is True
                state2 = await mine.ok("GET", "/api/v1/billing/account")
                assert state2["expireAt"] == state["expireAt"]

                detail = await mine.ok("GET", f"/api/v1/billing/orders/{order['orderNo']}")
                assert detail["status"] == "PAID"
                assert len(detail["payments"]) == 1
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")
                await admin.ok("DELETE", f"/api/v1/billing/admin/plans/{plan['id']}")

    run(_case())


@pytest.mark.contract
def test_callback_rejects_bad_sign_and_amount(seeded):
    """T4：签名错误 / 金额不符 / 渠道未开通，都不能把账号「白送」成已续费。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            plan = await _make_plan(admin, days=365, price=19900)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "续费-02"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD, cache_key=f"bill2:{account}")
                order = await mine.ok("POST", "/api/v1/billing/orders",
                                      json={"planId": plan["id"]})
                from tests.support.api import Api

                anon = Api(client)
                await anon.fail("POST", "/api/v1/billing/callback/MOCK", PAY_CALLBACK_INVALID,
                                json={"orderNo": order["orderNo"], "tradeNo": "T1",
                                      "amountCents": 19900, "sign": "deadbeef"})

                pay = await mine.ok("POST", f"/api/v1/billing/orders/{order['orderNo']}/pay",
                                    json={"channel": "MOCK"})
                await anon.fail("POST", "/api/v1/billing/callback/MOCK", PAY_CALLBACK_INVALID,
                                json={"orderNo": order["orderNo"], "tradeNo": pay["tradeNo"],
                                      "amountCents": 1, "sign": pay["sign"]})

                await mine.fail("POST", f"/api/v1/billing/orders/{order['orderNo']}/pay",
                                PAY_CHANNEL_UNSUPPORTED, json={"channel": "WECHAT"})

                state = await mine.ok("GET", "/api/v1/billing/account")
                assert state["state"] == "EXPIRED" or state["expireAt"] is None
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")
                await admin.ok("DELETE", f"/api/v1/billing/admin/plans/{plan['id']}")

    run(_case())


@pytest.mark.contract
def test_cancel_close_refund_state_machine(seeded):
    """T3：CANCELLED 不可支付；超时自动关单；退款把有效期退回原值。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            plan = await _make_plan(admin, days=30, price=1000)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "续费-03"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD, cache_key=f"bill3:{account}")
                keep = await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                                      json={"expireAt": _future(20)})

                # 1) 取消后不可支付
                order = await mine.ok("POST", "/api/v1/billing/orders",
                                      json={"planId": plan["id"]})
                await mine.ok("POST", f"/api/v1/billing/orders/{order['orderNo']}/cancel",
                              json={"reason": "回归-取消"})
                await mine.fail("POST", f"/api/v1/billing/orders/{order['orderNo']}/pay",
                                ORDER_NOT_PAYABLE, json={"channel": "MOCK"})

                # 2) 超时关单：直接把 closeAt 拨到过去，再让管理端巡检
                stale = await mine.ok("POST", "/api/v1/billing/orders",
                                      json={"planId": plan["id"]})
                tdb.fixture_write(
                    "UPDATE saas_order SET close_at = ? WHERE order_no = ?",
                    ((dt.datetime.now() - dt.timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"),
                     stale["orderNo"]),
                )
                closed = await admin.ok("POST", "/api/v1/billing/admin/close-expired")
                assert closed["closed"] >= 1
                assert stale["orderNo"] in closed["orderNos"]
                await mine.fail("POST", f"/api/v1/billing/orders/{stale['orderNo']}/pay",
                                ORDER_NOT_PAYABLE, json={"channel": "MOCK"})

                # 3) 支付成功后退款：有效期回退到下单前的值
                good = await mine.ok("POST", "/api/v1/billing/orders",
                                     json={"planId": plan["id"]})
                await mine.ok("POST", f"/api/v1/billing/orders/{good['orderNo']}/mock-pay")
                paid = await mine.ok("GET", "/api/v1/billing/account")
                assert paid["expireAt"][:10] != keep["expireAt"][:10]

                refunded = await admin.ok(
                    "POST", f"/api/v1/billing/admin/orders/{good['orderNo']}/refund",
                    json={"reason": "回归-退款"},
                )
                assert refunded["status"] == "REFUNDED"
                back = await mine.ok("GET", "/api/v1/billing/account")
                assert back["expireAt"][:10] == keep["expireAt"][:10]
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")
                await admin.ok("DELETE", f"/api/v1/billing/admin/plans/{plan['id']}")

    run(_case())


@pytest.mark.contract
def test_plan_unavailable_and_permissions(seeded):
    """T4：下架/不存在套餐 → 40205；普通用户看不到管理端订单。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            off = await _make_plan(admin, days=30, price=500, status="OFF")
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "续费-04"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD, cache_key=f"bill4:{account}")
                await mine.fail("POST", "/api/v1/billing/orders", PLAN_UNAVAILABLE,
                                json={"planId": off["id"]})
                await mine.fail("POST", "/api/v1/billing/orders", PLAN_UNAVAILABLE,
                                json={"planId": 99999999})
                await mine.fail_any("GET", "/api/v1/billing/admin/orders", 40301, 40302)
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")
                await admin.ok("DELETE", f"/api/v1/billing/admin/plans/{off['id']}")

    run(_case())


@pytest.mark.contract
def test_expiry_notice_is_idempotent(seeded):
    """T2：到期预警按档位去重，重复执行不会刷屏；续费后重新起算。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "续费-05"})
            try:
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _future(3)})
                first = await admin.ok("POST", "/api/v1/billing/admin/notices/run")
                assert first["sent"] >= 1
                second = await admin.ok("POST", "/api/v1/billing/admin/notices/run")
                assert second["sent"] == 0

                listed = await admin.ok("GET", "/api/v1/billing/admin/notices",
                                        params={"userId": user["id"]})
                assert listed["total"] >= 1

                # 续费后到期日变化 → 同一档位可再次提醒
                await admin.ok("POST", f"/api/v1/users/{user['id']}/renew", json={"days": 30})
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _future(1)})
                third = await admin.ok("POST", "/api/v1/billing/admin/notices/run")
                assert third["sent"] >= 1
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())
