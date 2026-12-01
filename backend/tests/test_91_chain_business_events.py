"""C06 业务事件外发：动作发生 → 事件登记 → 订阅过滤 → 签名投递 → 退避/死信。

链路图
------

::

    业务动作（销售确认 / 工单完工 / 检验不合格 / 库存跌破安全线 / 客诉受理）
        │  事务内 emit（只写库，不联网）
        ▼
    webhook_delivery（PENDING，带 event_id 去重键）
        │  按端点订阅过滤：没订阅 = 不生成记录
        ▼
    dispatch_pending ──▶ HMAC-SHA256 签名 POST ──▶ 2xx 成功
                                            └──▶ 失败：FAILED + 退避时刻
                                                  └▶ 超限：DEAD ──▶ 人工重放

本链路守的四个不变量
--------------------

1. **业务不等网络**：动作提交后立刻有投递记录，且业务单据已落库；
2. **订阅即边界**：只投给订阅了该事件的端点，事件名不合法要 40007；
3. **可验签**：``X-Webhook-Signature = HMAC(secret, ts + "." + body)``，
   消费方按 ``X-Webhook-Id`` 去重；
4. **失败可追**：退避时间与端点失败连续次数都要留痕，不能让失败静默。

三条纪律（与 ``test_80``~``test_90`` 一致）
------------------------------------------

1. **断言读两端**：接口回吐 + ``webhook_delivery`` 库内事实；
2. **业务结论优先**：断言事件类型、实体号、签名字节，而不是 HTTP 200；
3. **不重复测**：投递机制细节（死信重排、测试发送）已由 ``test_66`` 覆盖，
   这里只补"真实业务动作能否触发正确事件"这层。
"""

from __future__ import annotations

import hmac as hmac_mod
import json

import pytest

import app.services.webhook_service as wh_mod
from app.services.webhook_service import EVENTS
from tests.factories import make_product, make_sales_order, uniq
from tests.support.chain import (
    ENUM_INVALID,
    api_by_role,
    api_second_tenant,
    assert_stock_conserved,
    complaint,
    fake_webhook,
    factory,
    inspection_from_work_order,
    ledger_of,
    make_client,
    run,
    settings,
    stock_in,
    tdb,
    webhook_off,
    webhook_on,
    wo_to_finished,
    wo_to_running,
)

pytestmark = pytest.mark.contract

BASE = "/api/v1/system/open-api"
SECRET_A = "whsec_chain_aaaaaaaaaaaaaaaa"
SECRET_B = "whsec_chain_bbbbbbbbbbbbbbbb"


async def _endpoint(api, events, *, secret: str = SECRET_A,
                    url: str = "https://hooks.example.test/chain",
                    headers: dict | None = None) -> dict:
    return await api.ok("POST", f"{BASE}/webhooks", json={
        "code": "wh-" + uniq("C6"),
        "name": "全链路回调",
        "url": url,
        "secret": secret,
        "events": list(events),
        "headers": headers or {"X-Token": "chain"},
    })


async def _deliveries(api, **filters) -> list[dict]:
    query = "&".join(f"{key}={value}" for key, value in filters.items())
    page = await api.ok("GET", f"{BASE}/deliveries?pageSize=100&{query}")
    return page["list"]


def _body(call: dict) -> str:
    return call["body"].decode("utf-8")


# --------------------------------------------------------------------------
# 正向：五类业务动作各自触发正确事件，且数据里带得出业务单号
def test_business_actions_emit_domain_events():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            endpoint = await _endpoint(api, list(EVENTS))
            ctx = await factory(api)
            finished = ctx["finished"]["id"]

            # ① 销售订单确认
            so = await make_sales_order(api, customerId=ctx["customer"]["id"],
                                        lines=[{"productId": finished,
                                                "qty": 4, "price": 20}])
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit", json={})
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit", json={})

            # ② 工单完工（完工事件在 finish 内发出）
            wo, _tasks = await wo_to_running(api, finished, qty=4)
            await wo_to_finished(api, wo)

            # ③ 完工检验判不合格
            ins = await inspection_from_work_order(
                api, wo["id"], result="FAIL", sampleQty=5, defectQty=2)
            assert ins["result"] == "FAIL"

            # ④ 库存跌破安全线（新物料，首次建预警才发事件）
            risky = await make_product(api, code="RSK-" + uniq("P"),
                                       name="低库存物料", safetyStock=50)
            await stock_in(api, risky["id"], qty=3, warehouse_id=ctx["warehouseId"])
            assert tdb.scalar("SELECT COUNT(*) FROM inventory_alert "
                              "WHERE product_id = ? AND status = 'OPEN'",
                              (risky["id"],), 0) == 1

            # ⑤ 客诉受理
            row = await complaint(api, customer_id=ctx["customer"]["id"],
                                  product_id=finished, batch_no="EVT-" + uniq("B"))

            expect = {
                "order.confirmed": ("sales_order", so["soNo"]),
                "workorder.completed": ("work_order", wo["woNo"]),
                "inspection.failed": ("inspection", ins["insNo"]),
                "inventory.low": ("product", risky["code"]),
                "complaint.created": ("complaint", row["complaintNo"]),
            }
            for event, (entity, number) in expect.items():
                rows = await _deliveries(api, endpointId=endpoint["id"],
                                         eventType=event)
                assert len(rows) == 1, f"{event} 应只登记一条投递"
                delivery = rows[0]
                assert delivery["status"] == "PENDING"
                assert delivery["entity"] == entity
                assert delivery["eventId"], "投递必须带幂等键"
                data = delivery["payload"]["data"]
                assert delivery["payload"]["event"] == event
                assert delivery["payload"]["eventName"] == EVENTS[event]
                assert number in json.dumps(data, ensure_ascii=False), \
                    f"{event} 的报文要带得出业务单号 {number}"

            assert_stock_conserved(risky["id"])
            assert ledger_of(risky["id"]) == 3

    run(scenario())


# --------------------------------------------------------------------------
# 正向：投递按订阅裁剪 + 签名可验 + 成功回写
def test_dispatch_respects_subscription_and_signature():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            ep_a = await _endpoint(api, ["order.confirmed"], secret=SECRET_A,
                                   url="https://hooks.example.test/a")
            ep_b = await _endpoint(api, ["complaint.created"], secret=SECRET_B,
                                   url="https://hooks.example.test/b")

            so = await make_sales_order(api, customerId=ctx["customer"]["id"],
                                        lines=[{"productId": ctx["finished"]["id"],
                                                "qty": 2, "price": 15}])
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/submit", json={})
            await api.ok("POST", f"/api/v1/sales/orders/{so['id']}/audit", json={})
            await complaint(api, customer_id=ctx["customer"]["id"],
                            product_id=ctx["finished"]["id"], qty=1)

            with fake_webhook(200) as recorder:
                result = await api.ok("POST", f"{BASE}/deliveries/dispatch",
                                      json={"limit": 50})
                assert result["failed"] == 0
                # 库里可能还有本文件前面用例留下的待投递记录，只看这两个端点
                scoped = [call for call in recorder.calls
                          if call["url"] in ("https://hooks.example.test/a",
                                             "https://hooks.example.test/b")]
                calls = {(call["url"], json.loads(_body(call))["event"]): call
                         for call in scoped}
                assert len(scoped) == 2, "每个端点只该收到自己订阅的事件"
                assert set(calls) == {
                    ("https://hooks.example.test/a", "order.confirmed"),
                    ("https://hooks.example.test/b", "complaint.created"),
                }

                for (url, event), call in calls.items():
                    secret = SECRET_A if url.endswith("/a") else SECRET_B
                    headers = call["headers"]
                    expect = wh_mod.sign(secret, headers["X-Webhook-Timestamp"],
                                         _body(call))
                    assert hmac_mod.compare_digest(
                        expect, headers["X-Webhook-Signature"]), "签名必须与密钥匹配"
                    assert headers["X-Webhook-Event"] == event
                    assert headers["X-Token"] == "chain"
                    payload = json.loads(_body(call))
                    assert payload["tenantId"]
                    assert payload["occurredAt"]

            for endpoint in (ep_a, ep_b):
                rows = await _deliveries(api, endpointId=endpoint["id"])
                assert [item["status"] for item in rows] == ["SUCCESS"]
                assert rows[0]["deliveredAt"]
                assert rows[0]["lastStatusCode"] == 200

            failed_ok = await _deliveries(api, endpointId=ep_a["id"],
                                          eventType="complaint.created")
            assert failed_ok == [], "未订阅的事件不应产生投递"

    run(scenario())


# --------------------------------------------------------------------------
# 负向 1：总开关关闭时业务照常，但一条投递都不登记
def test_master_switch_off_blocks_emission():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            endpoint = await _endpoint(api, ["complaint.created"])

            with webhook_off():
                assert settings.webhook_enabled is False
                off_row = await complaint(api, customer_id=ctx["customer"]["id"],
                                          product_id=ctx["finished"]["id"], qty=1)
                assert off_row["complaintNo"], "关闭回调不影响客诉本身"
                assert await _deliveries(api, endpointId=endpoint["id"]) == []
                skipped = await api.ok("POST", f"{BASE}/deliveries/dispatch",
                                       json={"limit": 10})
                assert skipped.get("skipped") is True

            with webhook_on():
                on_row = await complaint(api, customer_id=ctx["customer"]["id"],
                                         product_id=ctx["finished"]["id"], qty=1)
                rows = await _deliveries(api, endpointId=endpoint["id"])
                assert len(rows) == 1, "开关打开后只补新事件，不追历史"
                assert on_row["complaintNo"] in json.dumps(
                    rows[0]["payload"], ensure_ascii=False)

    run(scenario())


# --------------------------------------------------------------------------
# 负向 2：事件名不合法（订阅端与发射端都拦）
def test_unknown_event_name_rejected():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("POST", f"{BASE}/webhooks", code=ENUM_INVALID, json={
                "code": "wh-" + uniq("BAD"),
                "name": "错误订阅",
                "url": "https://hooks.example.test/bad",
                "secret": SECRET_A,
                "events": ["order.created"],
            })
            endpoint = await _endpoint(api, ["order.confirmed"])
            await api.fail("PUT", f"{BASE}/webhooks/{endpoint['id']}",
                           code=ENUM_INVALID,
                           json={"events": ["order.confirmed", "not.an.event"]})

            meta = await api.ok("GET", f"{BASE}/meta")
            allowed = {item["code"] for item in meta["webhook"]["events"]}
            assert allowed == set(EVENTS), "对外声明的事件清单就是可订阅上限"
            assert "order.created" not in allowed

    run(scenario())


# --------------------------------------------------------------------------
# 负向 3：投递失败要留退避时间与端点失败次数，重放成功后清零
def test_failed_delivery_backs_off_and_resets_on_success():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            ctx = await factory(api)
            endpoint = await _endpoint(api, ["complaint.created"])
            await complaint(api, customer_id=ctx["customer"]["id"],
                            product_id=ctx["finished"]["id"], qty=1)

            with fake_webhook(500):
                result = await api.ok("POST", f"{BASE}/deliveries/dispatch",
                                      json={"limit": 10})
                assert result["success"] == 0 and result["failed"] >= 1
                rows = await _deliveries(api, endpointId=endpoint["id"])
                failed = rows[0]
                assert failed["status"] == "FAILED", "未超上限只退避，不进死信"
                assert failed["attempts"] == 1
                assert failed["nextRetryAt"], "退避必须留出下次重试时刻"
                assert "HTTP 500" in (failed["lastError"] or "")
                assert failed["lastStatusCode"] == 500

            detail = await api.ok("GET", f"{BASE}/webhooks/{endpoint['id']}")
            assert detail["failStreak"] == 1
            assert detail["lastFailureAt"]

            with fake_webhook(200):
                replayed = await api.ok(
                    "POST", f"{BASE}/deliveries/{failed['id']}/replay")
                assert replayed["status"] == "SUCCESS"
                assert replayed["replayOfId"] == failed["id"]
                assert replayed["eventId"] != failed["eventId"], "重放要换幂等键"

            detail = await api.ok("GET", f"{BASE}/webhooks/{endpoint['id']}")
            assert detail["failStreak"] == 0, "成功后失败连续次数要归零"
            assert detail["lastSuccessAt"]

    run(scenario())


# --------------------------------------------------------------------------
# 负向 4：跨租户的端点收不到别家的事件
def test_cross_tenant_events_isolated(second_tenant: dict) -> None:
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            other = await api_second_tenant(client)
            ctx = await factory(api)
            mine = await _endpoint(api, list(EVENTS))
            theirs = await _endpoint(other, list(EVENTS), secret=SECRET_B,
                                     url="https://hooks.example.test/b")

            await complaint(api, customer_id=ctx["customer"]["id"],
                            product_id=ctx["finished"]["id"], qty=1)

            rows = await _deliveries(api, endpointId=mine["id"])
            assert len(rows) >= 1
            assert await _deliveries(other, eventType="complaint.created") == [], \
                "他租户不应看到本租户事件"
            assert await _deliveries(other, endpointId=theirs["id"]) == []

    run(scenario())
