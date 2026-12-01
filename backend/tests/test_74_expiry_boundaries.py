"""账号有效期 / 到期拦截 / 到期预警 / 在线续费 —— 边界回归（T-边界）。

``test_72`` / ``test_73`` 覆盖「功能对不对」，本文件只补**边界与人性弱点**：

1. **日期语义**：今天 / 昨天 / 临界提醒档位（7 天）/ 带时间 / 空值 / 非法串；
2. **拦截覆盖面**：到期后哪些路径仍可访问（续费白名单），其余一律 40201 且 HTTP 402；
3. **开关**：``billing_allow_expired_login`` 关掉后，登录 / 刷新 / 存量会话全断；
4. **续费天数**：0 / 负数 / 超长；``days`` 与 ``expireAt`` 互斥优先；
5. **支付与订单状态机**：重复支付、取消后回调、待支付退款、重复退款；
6. **退款回滚**：永久账号（``expire_at = None``）续费后退款必须回到永久；
7. **跨租户**：A 租户管理员改不了 B 租户的账号；B 租户订单的回调照样能入账；
8. **预警档位**：恰好在档位内推、超出档位不推、已到期不推。

所有用例自建自删（用户 / 套餐），不留垃圾数据污染其它用例。
"""

from __future__ import annotations

import datetime as dt
import uuid
from unittest.mock import patch

import pytest

from app.core.config import get_settings
from app.services.billing_service import sign_callback
from tests.conftest import STAFF_PASSWORD, Api, api_of, api_second_tenant, make_client, run
from tests.support.api import Api as ApiClass
from tests.support.seed import SECOND_TENANT_CODE

ACCOUNT_EXPIRED = 40201
VALIDATION = 40001
MISSING_PARAM = 40002
ENUM_INVALID = 40007
INVALID_STATE = 40013
NOT_FOUND = 40401
FORBIDDEN = 40301
ORDER_NOT_PAYABLE = 40202
PAY_CHANNEL_UNSUPPORTED = 40203
PAY_CALLBACK_INVALID = 40204
PLAN_UNAVAILABLE = 40205

PERMISSION_CODES = (40301, 40302)


# ------------------------------------------------------------------ 小工具
def _account(prefix: str = "edge") -> str:
    return f"{prefix}{uuid.uuid4().hex[:8]}"


def _future(days: int) -> str:
    return (dt.date.today() + dt.timedelta(days=days)).strftime("%Y-%m-%d")


def _past(days: int) -> str:
    return (dt.date.today() - dt.timedelta(days=days)).strftime("%Y-%m-%d")


async def _new_user(api: ApiClass, name: str = "边界用户") -> dict:
    return await api.ok("POST", "/api/v1/users", json={"account": _account(), "name": name})


async def _make_plan(api: ApiClass, *, days: int = 30, price: int = 990,
                     status: str = "ON") -> dict:
    return await api.ok("POST", "/api/v1/billing/admin/plans", json={
        "code": f"P{uuid.uuid4().hex[:6].upper()}",
        "name": f"边界套餐-{days}天",
        "durationDays": days,
        "priceCents": price,
        "originalPriceCents": price + 500,
        "status": status,
    })


# ------------------------------------------------- 1. 日期语义与状态判定
@pytest.mark.contract
def test_expire_date_boundaries(seeded):
    """到期日临界：今天 / 昨天 / 提醒档位边界（7 天）/ 档位之外。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "边界-日期"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD, cache_key=f"edge1:{account}")

                async def state_of() -> dict:
                    return await mine.ok("GET", "/api/v1/billing/account")

                # 今天到期：23:59:59 当天仍可用 → 不算过期，但已进入提醒档位
                today_text = dt.date.today().strftime("%Y-%m-%d")
                today = await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                                       json={"expireAt": today_text})
                # 用户记录里的 expireAt 走通用序列化（ISO 8601），状态快照走 23:59:59 文本
                assert today["expireAt"].startswith(f"{today_text}T23:59:59")
                state = await state_of()
                assert state["state"] == "SOON"
                assert state["daysLeft"] == 0
                assert state["canUseBusiness"] is True

                # 昨天到期：过期，daysLeft 为负
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _past(1)})
                state = await state_of()
                assert state["state"] == "EXPIRED"
                assert state["daysLeft"] == -1
                assert state["canUseBusiness"] is False

                # 提醒档位最大 7 天 → 第 7 天是 SOON，第 8 天回到 NORMAL
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _future(7)})
                assert (await state_of())["state"] == "SOON"
                normal = await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                                        json={"expireAt": _future(8)})
                assert normal["accountState"]["state"] == "NORMAL"
                assert normal["accountState"]["renewable"] is False
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())


@pytest.mark.contract
def test_expire_string_normalization_and_invalid(seeded):
    """``expireAt`` 的字符串口径：纯日期补 23:59:59、零点同样补、显式时间保留。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            user = await _new_user(api, "边界-归一")
            try:
                plain = await api.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                                     json={"expireAt": "2030-01-31"})
                assert plain["expireAt"].startswith("2030-01-31T23:59:59")

                iso_zero = await api.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                                        json={"expireAt": "2030-01-31T00:00:00"})
                assert iso_zero["expireAt"].startswith("2030-01-31T23:59:59")

                # 显式给了时分秒就尊重原值（运维需要「今天 12 点整失效」）
                explicit = await api.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                                        json={"expireAt": "2030-01-31 12:00:00"})
                assert explicit["expireAt"].startswith("2030-01-31T12:00:00")

                # 空串 / null 都表示永久有效
                for blank in ("", None):
                    cleared = await api.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                                           json={"expireAt": blank})
                    assert cleared["expireAt"] is None
                    assert cleared["accountState"]["state"] == "NONE"
                    assert cleared["accountState"]["message"] == "永久有效"

                body = await api.fail("PUT", f"/api/v1/users/{user['id']}/expire",
                                      VALIDATION, json={"expireAt": "2030-13-45"})
                assert "格式" in body["message"]
            finally:
                await api.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())


# ------------------------------------------------- 2. 续费天数与批量边界
@pytest.mark.contract
def test_renew_days_boundaries(seeded):
    """``days`` 边界：0 视为缺参、负数报校验、超长天数不溢出。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            user = await _new_user(api, "边界-天数")
            try:
                await api.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                             json={"expireAt": None})

                await api.fail("POST", f"/api/v1/users/{user['id']}/renew",
                               MISSING_PARAM, json={"days": 0})
                await api.fail("POST", f"/api/v1/users/{user['id']}/renew",
                               VALIDATION, json={"days": -30})
                await api.fail("POST", f"/api/v1/users/{user['id']}/renew",
                               MISSING_PARAM, json={"expireAt": ""})

                far = await api.ok("POST", f"/api/v1/users/{user['id']}/renew",
                                   json={"days": 36500})
                expect_far = (dt.date.today() + dt.timedelta(days=36500)).strftime("%Y-%m-%d")
                assert far["expireAt"].startswith(expect_far)

                # days 与 expireAt 同时给出时以 expireAt 为准（覆盖式设置）
                both = await api.ok("POST", f"/api/v1/users/{user['id']}/renew",
                                    json={"days": 999, "expireAt": _future(5)})
                assert both["expireAt"][:10] == _future(5)

                await api.fail("POST", f"/api/v1/users/{user['id']}/renew",
                               VALIDATION, json={"expireAt": "明天"})
            finally:
                await api.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())


@pytest.mark.contract
def test_batch_expire_boundaries(seeded):
    """批量端点：空列表、重复 id、EXTEND 缺天数、大小写 mode、回落永久。"""

    async def _case() -> None:
        async with make_client() as client:
            api = await api_of(client)
            a = await _new_user(api, "边界-批量A")
            b = await _new_user(api, "边界-批量B")
            try:
                await api.fail("POST", "/api/v1/users/batch-expire",
                               MISSING_PARAM, json={"userIds": [], "mode": "SET"})

                dup = await api.ok("POST", "/api/v1/users/batch-expire", json={
                    "userIds": [a["id"], a["id"]],
                    "mode": "SET",
                    "expireAt": _future(10),
                })
                assert dup["updated"] == 1  # 重复 id 去重，不重复写

                # EXTEND 缺天数：逐条回收错误，而不是整批 500
                broken = await api.ok("POST", "/api/v1/users/batch-expire", json={
                    "userIds": [a["id"], 99999999],
                    "mode": "EXTEND",
                })
                assert broken["updated"] == 0
                assert len(broken["errors"]) == 2

                lower = await api.ok("POST", "/api/v1/users/batch-expire", json={
                    "userIds": [a["id"], b["id"]],
                    "mode": "extend",
                    "days": 2,
                })
                assert lower["updated"] == 2

                cleared = await api.ok("POST", "/api/v1/users/batch-expire", json={
                    "userIds": [a["id"], b["id"]],
                    "mode": "SET",
                    "expireAt": None,
                })
                assert cleared["updated"] == 2
                for user_id in (a["id"], b["id"]):
                    detail = await api.ok("GET", f"/api/v1/users/{user_id}")
                    assert detail["expireAt"] is None

                await api.fail("POST", "/api/v1/users/batch-expire",
                               ENUM_INVALID, json={"userIds": [a["id"]], "mode": "HALF"})
            finally:
                await api.ok("DELETE", f"/api/v1/users/{a['id']}")
                await api.ok("DELETE", f"/api/v1/users/{b['id']}")

    run(_case())


@pytest.mark.contract
def test_expiry_write_is_tenant_scoped(second_tenant, seeded):
    """跨租户：B 租户管理员既改不了 A 租户账号，也批量不到。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            other = await api_second_tenant(client)
            user = await _new_user(admin, "边界-跨租户")
            try:
                await other.fail("PUT", f"/api/v1/users/{user['id']}/expire",
                                 NOT_FOUND, json={"expireAt": _future(999)})
                await other.fail("POST", f"/api/v1/users/{user['id']}/renew",
                                 NOT_FOUND, json={"days": 9999})
                result = await other.ok("POST", "/api/v1/users/batch-expire", json={
                    "userIds": [user["id"]],
                    "mode": "SET",
                    "expireAt": _future(999),
                })
                assert result["updated"] == 0 and len(result["errors"]) == 1

                # A 租户账号确实没被改动
                detail = await admin.ok("GET", f"/api/v1/users/{user['id']}")
                assert detail["expireAt"] is None
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())


# ------------------------------------------------- 3. 到期拦截的覆盖面
@pytest.mark.contract
def test_expired_gate_allows_billing_only(seeded):
    """到期后：白名单路径 200，业务路径 40201 且 HTTP 402。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "边界-拦截"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD, cache_key=f"edge3:{account}")
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _past(2)})

                # ---- 白名单：让用户能看见提醒、能自己续费
                for path in ("/api/v1/billing/account", "/api/v1/billing/plans",
                             "/api/v1/billing/orders", "/api/v1/auth/me",
                             "/api/v1/notifications", "/api/v1/notifications/unread-count",
                             "/api/v1/meta/entities"):
                    await mine.ok("GET", path)

                # ---- 业务路径：一律 40201，且 HTTP 状态码是 402
                for method, path in (("GET", "/api/v1/work-orders"),
                                     ("GET", "/api/v1/users"),
                                     ("GET", "/api/v1/stock/balances"),
                                     ("GET", "/api/v1/reports/catalog")):
                    body = await mine.fail(method, path, ACCOUNT_EXPIRED)
                    detail = body["data"]["detail"]
                    assert detail["state"] == "EXPIRED"
                    assert detail["renewPath"] == "/billing"
                    assert detail["expireAt"].endswith("23:59:59")

                resp = await mine.raw("POST", "/api/v1/scan/resolve",
                                      json={"content": "NO-SUCH"})
                assert resp.status_code == 402
                assert resp.json()["code"] == ACCOUNT_EXPIRED
                assert resp.json()["data"]["detail"]["daysLeft"] == -2
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())


@pytest.mark.contract
def test_expired_login_switch_off_blocks_everything(seeded):
    """``billing_allow_expired_login=False``：登录、刷新、存量令牌全部 40201。"""

    async def _case() -> None:
        settings = get_settings()
        async with make_client() as client:
            admin = await api_of(client)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "边界-开关"})
            try:
                # 先正常登录拿一对令牌，再把账号改成已到期
                body = await ApiClass(client).ok(
                    "POST", "/api/v1/auth/login",
                    json={"account": account, "password": STAFF_PASSWORD},
                )
                stale = ApiClass(client, body["accessToken"])
                refresh_token = body["refreshToken"]
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _past(1)})

                with patch.object(settings, "billing_allow_expired_login", False):
                    # 存量令牌：连续费页都不给进
                    await stale.fail("GET", "/api/v1/billing/account", ACCOUNT_EXPIRED)
                    # 刷新令牌同样被拦（刷新接口没有登录态，也必须判到期）
                    await stale.fail("POST", "/api/v1/auth/refresh", ACCOUNT_EXPIRED,
                                     json={"refreshToken": refresh_token})
                    # 重新登录：密码正确也不放行
                    await ApiClass(client).fail(
                        "POST", "/api/v1/auth/login", ACCOUNT_EXPIRED,
                        json={"account": account, "password": STAFF_PASSWORD},
                    )

                # 开关打开（默认）后立刻恢复「受限登录」
                relaxed = ApiClass(client)
                logged = await relaxed.ok("POST", "/api/v1/auth/login",
                                          json={"account": account, "password": STAFF_PASSWORD})
                assert logged["user"]["accountState"]["state"] == "EXPIRED"
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")

    run(_case())


@pytest.mark.contract
def test_expired_user_can_self_rescue_by_paying(seeded):
    """到期账号自助续费闭环：下单 → 模拟支付 → 业务路径恢复。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            plan = await _make_plan(admin, days=30, price=1990)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "边界-自救"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD, cache_key=f"edge5:{account}")
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _past(10)})
                assert (await mine.raw("GET", "/api/v1/work-orders")).json()["code"] == \
                    ACCOUNT_EXPIRED

                # 过期状态下的预览：入账基准是「今天」，不是「十天前」
                quote = await mine.ok("POST", "/api/v1/billing/preview",
                                      json={"planId": plan["id"]})
                assert quote["currentState"] == "EXPIRED"
                assert quote["expireAtAfter"] == _future(30)

                order = await mine.ok("POST", "/api/v1/billing/orders",
                                      json={"planId": plan["id"]})
                paid = await mine.ok("POST", f"/api/v1/billing/orders/{order['orderNo']}/mock-pay")
                assert paid["alreadyPaid"] is False

                after = await mine.ok("GET", "/api/v1/billing/account")
                assert after["state"] == "NORMAL" and after["canUseBusiness"] is True
                # 业务路径不再返回 40201（权限另算）
                assert (await mine.raw("GET", "/api/v1/work-orders")).json()["code"] != \
                    ACCOUNT_EXPIRED
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")
                await admin.ok("DELETE", f"/api/v1/billing/admin/plans/{plan['id']}")

    run(_case())


# ------------------------------------------------- 4. 订单 / 支付状态机边界
@pytest.mark.contract
def test_order_state_machine_boundaries(seeded):
    """重复支付、取消后回调、待支付退款、重复退款——都不能多送有效期。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            plan = await _make_plan(admin, days=30, price=1000)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "边界-状态机"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD, cache_key=f"edge6:{account}")
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": _future(3)})

                # 1) 待支付订单直接退款：状态机不允许
                pending = await mine.ok("POST", "/api/v1/billing/orders",
                                        json={"planId": plan["id"]})
                await admin.fail("POST",
                                 f"/api/v1/billing/admin/orders/{pending['orderNo']}/refund",
                                 INVALID_STATE, json={"reason": "边界"})

                # 2) 取消后的订单：既不能支付，也不能再取消
                await mine.ok("POST", f"/api/v1/billing/orders/{pending['orderNo']}/cancel",
                              json={"reason": "边界-取消"})
                await admin.fail("POST", f"/api/v1/billing/orders/{pending['orderNo']}/pay",
                                 ORDER_NOT_PAYABLE, json={"channel": "MOCK"})
                await mine.fail_any("POST",
                                    f"/api/v1/billing/orders/{pending['orderNo']}/cancel",
                                    INVALID_STATE, ORDER_NOT_PAYABLE, json={})

                # 3) 已取消订单收到「签名合法」的回调：状态机必须挡住，不能白送有效期
                before = await mine.ok("GET", "/api/v1/billing/account")
                sign = sign_callback(
                    get_settings().billing_mock_secret,
                    pending["orderNo"], "MOCKTRADE-X", pending["amountCents"],
                )
                anon = ApiClass(client)
                await anon.fail("POST", "/api/v1/billing/callback/MOCK", INVALID_STATE, json={
                    "orderNo": pending["orderNo"], "tradeNo": "MOCKTRADE-X",
                    "amountCents": pending["amountCents"], "sign": sign,
                })
                assert (await mine.ok("GET", "/api/v1/billing/account"))["expireAt"] == \
                    before["expireAt"]

                # 4) 已支付订单：重复支付 / 重复回调 / 重复退款都不叠加
                good = await mine.ok("POST", "/api/v1/billing/orders",
                                     json={"planId": plan["id"]})
                await mine.ok("POST", f"/api/v1/billing/orders/{good['orderNo']}/mock-pay")
                await mine.fail("POST", f"/api/v1/billing/orders/{good['orderNo']}/pay",
                                ORDER_NOT_PAYABLE, json={"channel": "MOCK"})
                # MOCK 渠道的交易号固定为 ``MOCK{订单号}``，重算一份合法签名回来重放
                trade_no = f"MOCK{good['orderNo']}"
                replay = await anon.ok("POST", "/api/v1/billing/callback/MOCK", json={
                    "orderNo": good["orderNo"], "tradeNo": trade_no,
                    "amountCents": good["amountCents"],
                    "sign": sign_callback(get_settings().billing_mock_secret,
                                          good["orderNo"], trade_no, good["amountCents"]),
                })
                assert replay["alreadyPaid"] is True

                await admin.ok("POST", f"/api/v1/billing/admin/orders/{good['orderNo']}/refund",
                               json={"reason": "边界-退款"})
                await admin.fail("POST",
                                 f"/api/v1/billing/admin/orders/{good['orderNo']}/refund",
                                 INVALID_STATE, json={"reason": "重复退款"})
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")
                await admin.ok("DELETE", f"/api/v1/billing/admin/plans/{plan['id']}")

    run(_case())


@pytest.mark.contract
def test_refund_restores_permanent_account(seeded):
    """永久账号（``expire_at=None``）续费后退款，必须回到「永久有效」。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            plan = await _make_plan(admin, days=365, price=9990)
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "边界-退款"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD, cache_key=f"edge7:{account}")
                assert (await mine.ok("GET", "/api/v1/billing/account"))["state"] == "NONE"

                order = await mine.ok("POST", "/api/v1/billing/orders",
                                      json={"planId": plan["id"]})
                await mine.ok("POST", f"/api/v1/billing/orders/{order['orderNo']}/mock-pay")
                assert (await mine.ok("GET", "/api/v1/billing/account"))["state"] == "NORMAL"

                await admin.ok("POST",
                               f"/api/v1/billing/admin/orders/{order['orderNo']}/refund",
                               json={"reason": "边界-永久回滚"})
                back = await mine.ok("GET", "/api/v1/billing/account")
                assert back["expireAt"] is None
                assert back["state"] == "NONE"
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")
                await admin.ok("DELETE", f"/api/v1/billing/admin/plans/{plan['id']}")

    run(_case())


# ------------------------------------------------- 5. 回调与渠道边界
@pytest.mark.contract
def test_callback_channel_and_order_edges(seeded):
    """回调边界：未知渠道 / 不存在的订单 / 缺交易号，都要显式失败。"""

    async def _case() -> None:
        async with make_client() as client:
            anon = ApiClass(client)
            await anon.fail("POST", "/api/v1/billing/callback/PAYPAL",
                            PAY_CHANNEL_UNSUPPORTED,
                            json={"orderNo": "PA0", "tradeNo": "T", "amountCents": 1,
                                  "sign": "x"})
            # 微信/支付宝：适配器已注册但未开通 → 签名校验必然失败（不会被当成成功）
            await anon.fail("POST", "/api/v1/billing/callback/WECHAT",
                            PAY_CALLBACK_INVALID,
                            json={"orderNo": "PA0", "tradeNo": "T", "amountCents": 1,
                                  "sign": "x"})
            await anon.fail("POST", "/api/v1/billing/callback/MOCK",
                            PAY_CALLBACK_INVALID,
                            json={"orderNo": "PA-NOT-EXIST", "tradeNo": "T",
                                  "amountCents": 1, "sign": "deadbeef"})

    run(_case())


# ------------------------------------------------- 6. 跨租户回调入账
@pytest.mark.contract
def test_cross_tenant_callback_settles(second_tenant, seeded):
    """B 租户的订单，匿名回调（无租户上下文）也要落到 B 租户账号上。"""

    async def _case() -> None:
        from tests.conftest import token_of

        async with make_client() as client:
            admin_b = await api_second_tenant(client)
            plan = await _make_plan(admin_b, days=60, price=6000)
            account = _account("edgeb")
            user = await admin_b.ok("POST", "/api/v1/users",
                                    json={"account": account, "name": "B租户-回调"})
            try:
                token = await token_of(client, account, STAFF_PASSWORD,
                                       tenant_code=SECOND_TENANT_CODE,
                                       cache_key=f"edgeb:{account}")
                mine = ApiClass(client, token)
                order = await mine.ok("POST", "/api/v1/billing/orders",
                                      json={"planId": plan["id"]})
                # 回归：单号流水按租户独立计数，回调却只能靠单号跨租户定位订单，
                # 因此订单号必须全局唯一（否则回调会落到别人家的订单上）。
                from tests.support import db as tdb

                assert tdb.scalar("SELECT COUNT(*) FROM saas_order WHERE order_no = ?",
                                  (order["orderNo"],)) == 1
                pay = await mine.ok("POST", f"/api/v1/billing/orders/{order['orderNo']}/pay",
                                    json={"channel": "MOCK"})

                anon = ApiClass(client)
                done = await anon.ok("POST", "/api/v1/billing/callback/MOCK", json={
                    "orderNo": order["orderNo"], "tradeNo": pay["tradeNo"],
                    "amountCents": order["amountCents"], "sign": pay["sign"],
                })
                assert done["alreadyPaid"] is False

                state = await mine.ok("GET", "/api/v1/billing/account")
                assert state["state"] == "NORMAL"
                assert state["expireAt"][:10] == _future(60)
            finally:
                await admin_b.ok("DELETE", f"/api/v1/users/{user['id']}")
                await admin_b.ok("DELETE", f"/api/v1/billing/admin/plans/{plan['id']}")

    run(_case())


# ------------------------------------------------- 7. 套餐可见性与权限
@pytest.mark.contract
def test_plan_visibility_and_admin_permissions(seeded):
    """下架套餐不出现在用户侧列表；管理端接口普通账号一律 403。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            on = await _make_plan(admin, days=30, price=1000, status="ON")
            off = await _make_plan(admin, days=30, price=1000, status="OFF")
            account = _account()
            user = await admin.ok("POST", "/api/v1/users",
                                  json={"account": account, "name": "边界-套餐"})
            try:
                mine = await api_of(client, account, STAFF_PASSWORD, cache_key=f"edge8:{account}")
                listed = await mine.ok("GET", "/api/v1/billing/plans")
                ids = {item["id"] for item in listed["items"]}
                assert on["id"] in ids and off["id"] not in ids

                await mine.fail("POST", "/api/v1/billing/preview",
                                PLAN_UNAVAILABLE, json={"planId": off["id"]})
                await mine.fail("POST", "/api/v1/billing/preview",
                                PLAN_UNAVAILABLE, json={"planId": "not-a-number"})
                await mine.fail("POST", "/api/v1/billing/preview",
                                PLAN_UNAVAILABLE, json={})

                await mine.fail_any("GET", "/api/v1/billing/admin/plans/on-sale",
                                    *PERMISSION_CODES)
                await mine.fail_any("POST", "/api/v1/billing/admin/close-expired",
                                    *PERMISSION_CODES)
                await mine.fail_any("POST", "/api/v1/billing/admin/notices/run",
                                    *PERMISSION_CODES)
                await mine.fail_any("GET", "/api/v1/billing/admin/expired-detail",
                                    *PERMISSION_CODES)
                await mine.fail_any("POST", "/api/v1/billing/admin/plans",
                                    *PERMISSION_CODES,
                                    json={"code": "HACK", "name": "x", "durationDays": 1,
                                          "priceCents": 1})
            finally:
                await admin.ok("DELETE", f"/api/v1/users/{user['id']}")
                for plan in (on, off):
                    await admin.ok("DELETE", f"/api/v1/billing/admin/plans/{plan['id']}")

    run(_case())


# ------------------------------------------------- 8. 到期预警档位
@pytest.mark.contract
def test_notice_slot_boundaries(seeded):
    """预警档位：命中 7/3/1 才推；8 天后到期与已到期都不推；同档位只推一次。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)

            async def notices_of(user_id: int) -> dict:
                return await admin.ok("GET", "/api/v1/billing/admin/notices",
                                      params={"userId": user_id})

            async def make(expire: str | None) -> int:
                user = await _new_user(admin, "边界-预警")
                await admin.ok("PUT", f"/api/v1/users/{user['id']}/expire",
                               json={"expireAt": expire})
                return user["id"]

            inside = await make(_future(1))
            outside = await make(_future(8))
            gone = await make(_past(2))
            try:
                await admin.ok("POST", "/api/v1/billing/admin/notices/run")

                assert (await notices_of(inside))["total"] == 1
                assert (await notices_of(outside))["total"] == 0
                assert (await notices_of(gone))["total"] == 0

                # 再跑一次：同一账号 + 同一到期日 + 同一档位不重复推
                again = await admin.ok("POST", "/api/v1/billing/admin/notices/run")
                assert again["sent"] == 0
                assert (await notices_of(inside))["total"] == 1

                # 档位变化（1 天 → 3 天前）会重新提醒一次
                await admin.ok("PUT", f"/api/v1/users/{inside}/expire",
                               json={"expireAt": _future(3)})
                await admin.ok("POST", "/api/v1/billing/admin/notices/run")
                assert (await notices_of(inside))["total"] == 2
            finally:
                for user_id in (inside, outside, gone):
                    await admin.ok("DELETE", f"/api/v1/users/{user_id}")

    run(_case())


# ------------------------------------------------- 9. 到期文案自检接口
@pytest.mark.contract
def test_expired_detail_endpoint(seeded):
    """``GET /billing/admin/expired-detail`` 供前端/运维预览提醒文案。"""

    async def _case() -> None:
        async with make_client() as client:
            admin = await api_of(client)
            expired = await admin.ok("GET", "/api/v1/billing/admin/expired-detail",
                                     params={"expireAt": _past(1)})
            assert expired["state"] == "EXPIRED"
            assert expired["renewPath"] == "/billing"
            assert expired["daysLeft"] == -1

            forever = await admin.ok("GET", "/api/v1/billing/admin/expired-detail")
            assert forever["state"] == "NONE"
            assert forever["expireAt"] is None

    run(_case())
