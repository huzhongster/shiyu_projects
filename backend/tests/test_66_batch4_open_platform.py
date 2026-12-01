"""第四批验收 · 开放平台 / Webhook / 标签机直连 / PDA 扫码。

需求映射：

* IF-09~IF-16 开放接口鉴权（Bearer 令牌 + HMAC 头签名）、scope 控制、
  幂等写入（externalId）、限流（Retry-After）；
* IF-21/IF-22 应用管理、密钥轮换（旧令牌立即失效）、六类 Webhook 事件、
  指数退避重试、死信与人工重放、测试发送、签名校验；
* WM-036~040 标签机指令（TSPL/CPCL/ZPL）、打印任务留痕与重打；
* KIO-03 PDA 扫码解析（二维码带校验位 + 明文单号兜底）。
"""

from __future__ import annotations

import hashlib
import hmac as hmac_mod
import json
import time
import types

import httpx
import pytest

import app.services.webhook_service as wh_mod
from app.core.config import settings
from app.core.security import build_qr_payload
from app.services.open_platform_service import sign_request
from tests.conftest import api_by_role, make_client, run
from tests.factories import make_work_order, seed_id, start_work_order, uniq

FORBIDDEN = 40302
NOT_FOUND = 40401
UNAUTH = 40101
TOKEN_INVALID = 40103
RATE_LIMITED = 42901
FEATURE_DISABLED = 40307
MISSING_PARAM = 40002
BATCH_DUPLICATED = 40911

WH_SECRET = "whsec_" + "a1b2c3d4e5f6" + "7788"


def _ok(resp: httpx.Response) -> dict:
    body = resp.json()
    assert body["code"] == 0, f"期望成功，实际 {resp.status_code} {body}"
    return body["data"]


def _code(resp: httpx.Response) -> int:
    return resp.json()["code"]


async def _create_app(api, *, scopes: list[str], rate: int | None = None,
                      name: str | None = None) -> dict:
    payload: dict = {
        "appName": name or ("开放应用-" + uniq("OA")),
        "scopes": scopes,
    }
    if rate is not None:
        payload["rateLimitPerHour"] = rate
    return await api.ok("POST", "/api/v1/system/open-api/apps", json=payload)


async def _token(client: httpx.AsyncClient, app: dict) -> str:
    resp = await client.post("/open/v1/auth/token", json={
        "appKey": app["appKey"], "appSecret": app["appSecret"],
    })
    return _ok(resp)["accessToken"]


def _hmac_headers(app: dict, method: str, path: str, body: bytes = b"",
                  *, nonce: str | None = None, tamper: bool = False) -> dict:
    ts = str(int(time.time()))
    nonce = nonce or f"n-{uniq('N')}"
    sign = sign_request(app["appSecret"], method, path, ts, nonce, body)
    if tamper:
        sign = "0" * 64
    return {
        "X-Api-Key": app["appKey"],
        "X-Timestamp": ts,
        "X-Nonce": nonce,
        "X-Signature": sign,
    }


class _FakeHttpx:
    """替换 webhook 模块里的 httpx：记录回调并返回预设状态码。"""

    status = 200
    calls: list[dict] = []

    class _Client:
        def __init__(self, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, *, content=None, headers=None, **kwargs):
            _FakeHttpx.calls.append({
                "url": url,
                "body": content or b"",
                "headers": dict(headers or {}),
            })
            return httpx.Response(
                _FakeHttpx.status,
                request=httpx.Request("POST", url),
            )

    AsyncClient = _Client


# ============================================================== IF-21 应用管理
def test_open_admin_meta_and_app_lifecycle():
    """IF-21：能力声明齐全；明文密钥只在创建时返回一次；轮换后旧令牌失效。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            meta = await api.ok("GET", "/api/v1/system/open-api/meta")
            scope_codes = {item["code"] for item in meta["scopes"]}
            event_codes = {item["code"] for item in meta["webhook"]["events"]}
            assert {"product:read", "workorder:write", "*"} <= scope_codes
            assert {
                "order.confirmed", "workorder.completed", "inspection.failed",
                "inventory.low", "delivery.delayed", "complaint.created",
            } == event_codes

            app = await _create_app(api, scopes=["product:read"])
            assert app["appKey"].startswith("AK")
            assert len(app["appSecret"]) >= 24
            assert app["secretHint"].startswith("****")

            detail = await api.ok("GET", f"/api/v1/system/open-api/apps/{app['id']}")
            assert "appSecret" not in detail
            assert detail["secretHint"] == app["secretHint"]

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(settings, "open_api_enabled", True)
                old_token = await _token(client, app)
                resp = await client.get(
                    "/open/v1/materials",
                    headers={"Authorization": f"Bearer {old_token}"},
                )
                assert _code(resp) == 0

                await api.ok(
                    "POST", f"/api/v1/system/open-api/apps/{app['id']}/rotate-secret"
                )
                resp = await client.get(
                    "/open/v1/materials",
                    headers={"Authorization": f"Bearer {old_token}"},
                )
                assert _code(resp) == TOKEN_INVALID  # av 版本号失配

            await api.ok("DELETE", f"/api/v1/system/open-api/apps/{app['id']}")
            await api.fail("GET", f"/api/v1/system/open-api/apps/{app['id']}",
                           NOT_FOUND)

    run(_case())


# ================================================================ IF-09/10/11
def test_open_token_scopes_and_disabled_switch():
    """IF-09~IF-11：令牌鉴权 + scope 越权拒绝 + 总开关。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            app = await _create_app(api, scopes=["product:read", "workorder:read"])
            token = await _token(client, app)
            headers = {"Authorization": f"Bearer {token}"}

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(settings, "open_api_enabled", True)
                materials = _ok(await client.get("/open/v1/materials", headers=headers))
                assert materials["total"] >= 1
                product = materials["list"][0]
                by_code = _ok(await client.get(
                    f"/open/v1/materials/{product['code']}", headers=headers))
                assert by_code["id"] == product["id"]

                # workorder:read 可读、不可写
                assert _code(await client.get("/open/v1/work-orders", headers=headers)) == 0
                resp = await client.post("/open/v1/work-orders", headers=headers,
                                         json={"externalId": "scope-" + uniq("S"),
                                               "productId": product["id"],
                                               "planQty": 5})
                assert _code(resp) == FORBIDDEN

            # 总开关关闭（默认值）：一切开放接口拒绝
            resp = await client.get("/open/v1/materials", headers=headers)
            assert _code(resp) == FEATURE_DISABLED

    run(_case())


def test_open_hmac_signature_and_replay():
    """IF-10：HMAC 头签名成功 / 签名错误 / 时间戳过期 / nonce 重放。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            app = await _create_app(api, scopes=["product:read"])

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(settings, "open_api_enabled", True)
                headers = _hmac_headers(app, "GET", "/open/v1/materials")
                assert _code(await client.get("/open/v1/materials",
                                              headers=headers)) == 0

                bad = _hmac_headers(app, "GET", "/open/v1/materials", tamper=True)
                resp = await client.get("/open/v1/materials", headers=bad)
                assert _code(resp) == UNAUTH

                stale = _hmac_headers(app, "GET", "/open/v1/materials")
                stale["X-Timestamp"] = str(int(time.time()) - 3600)
                resp = await client.get("/open/v1/materials", headers=stale)
                assert _code(resp) == UNAUTH

                # nonce 重放：同一组头第二次到达必须拒绝
                replay = _hmac_headers(app, "GET", "/open/v1/materials")
                assert _code(await client.get("/open/v1/materials",
                                              headers=replay)) == 0
                resp = await client.get("/open/v1/materials", headers=replay)
                assert _code(resp) == UNAUTH

    run(_case())


# ============================================================ IF-12~IF-16 写入
def test_open_idempotency_and_validation():
    """IF-16：externalId 幂等重放返回首次结果；缺 externalId 拒绝。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            app = await _create_app(api, scopes=["workorder:write", "workorder:read"])
            token = await _token(client, app)
            headers = {"Authorization": f"Bearer {token}"}

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(settings, "open_api_enabled", True)
                external = "erp-wo-" + uniq("E")
                payload = {
                    "externalId": external,
                    "productId": seed_id("product", "P001"),
                    "planQty": 12,
                }
                first = _ok(await client.post("/open/v1/work-orders",
                                              headers=headers, json=payload))
                wo_no = first["woNo"]
                assert wo_no

                second = _ok(await client.post("/open/v1/work-orders",
                                               headers=headers, json=payload))
                assert second["idempotent"] is True
                assert second["data"]["woNo"] == wo_no

                # 库里确实只有一张
                listed = _ok(await client.get(
                    f"/open/v1/work-orders?keyword={wo_no}", headers=headers))
                assert listed["total"] == 1

                detail = _ok(await client.get(
                    f"/open/v1/work-orders/{wo_no}", headers=headers))
                assert detail["woNo"] == wo_no
                progress = _ok(await client.get(
                    f"/open/v1/work-orders/{wo_no}/progress", headers=headers))
                assert "woNo" in progress

                resp = await client.post("/open/v1/work-orders", headers=headers,
                                         json={"productId": seed_id("product", "P001"),
                                               "planQty": 3})
                assert _code(resp) == MISSING_PARAM

    run(_case())


def test_open_rate_limit_retry_after():
    """IF-15：按应用限流，超限返回 42901 + Retry-After 头。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            app = await _create_app(api, scopes=["product:read"], rate=2)
            token = await _token(client, app)
            headers = {"Authorization": f"Bearer {token}"}

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(settings, "open_api_enabled", True)
                for _ in range(2):
                    assert _code(await client.get("/open/v1/materials",
                                                  headers=headers)) == 0
                resp = await client.get("/open/v1/materials", headers=headers)
                assert _code(resp) == RATE_LIMITED
                assert resp.headers.get("retry-after") is not None

    run(_case())


# ============================================================== IF-22 Webhook
def test_webhook_endpoint_events_delivery_retry_dead():
    """IF-22：事件推送 → 成功 / 失败退避 → 死信 → 重排 → 人工重放与测试发送。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            endpoint = await api.ok("POST", "/api/v1/system/open-api/webhooks", json={
                "code": "wh-" + uniq("E"),
                "name": "ERP 回调",
                "url": "https://erp.example.com/hooks/blacklake",
                "secret": WH_SECRET,
                "events": ["order.confirmed", "complaint.created"],
                "headers": {"X-Token": "erp-token"},
            })
            assert endpoint["secretHint"].startswith("****")

            # ---- 触发 order.confirmed：建单 + 审核 ----
            order = await api.ok("POST", "/api/v1/sales/orders", json={
                "customerId": seed_id("customer"),
                "lines": [{"productId": seed_id("product", "P001"),
                           "qty": 2, "price": 10}],
            })
            await api.ok("POST", f"/api/v1/sales/orders/{order['id']}/audit")

            rows = await api.ok("GET",
                                "/api/v1/system/open-api/deliveries?status=PENDING")
            assert rows["total"] >= 1
            delivery = next(item for item in rows["list"]
                            if item["eventType"] == "order.confirmed")

            stats = await api.ok("GET", "/api/v1/system/open-api/stats")
            assert stats["PENDING"] >= 1

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(wh_mod, "httpx",
                           types.SimpleNamespace(AsyncClient=_FakeHttpx._Client))
                _FakeHttpx.calls.clear()
                _FakeHttpx.status = 200

                await api.ok("POST", "/api/v1/system/open-api/deliveries/dispatch",
                             json={"limit": 10})
                call = next(c for c in _FakeHttpx.calls
                            if c["headers"].get("X-Webhook-Id") == delivery["eventId"])
                assert call["headers"]["X-Token"] == "erp-token"
                # 验签：HMAC-SHA256(secret, timestamp, body)
                body = call["body"].decode("utf-8")
                expect = wh_mod.sign(WH_SECRET,
                                     call["headers"]["X-Webhook-Timestamp"], body)
                assert hmac_mod.compare_digest(
                    expect, call["headers"]["X-Webhook-Signature"])
                payload = json.loads(body)
                assert payload["event"] == "order.confirmed"
                assert payload["data"]["soNo"] == order["soNo"]

                done = await api.ok("GET",
                                    f"/api/v1/system/open-api/deliveries?status=SUCCESS")
                assert any(item["id"] == delivery["id"] for item in done["list"])

                # ---- 失败 → 退避：complaint.created 推 500 ----
                mp.setattr(settings, "webhook_retry_max", 1)
                _FakeHttpx.status = 500
                complaint = await api.ok("POST", "/api/v1/after-sales/complaints", json={
                    "source": "PHONE",
                    "customerName": "回调客户-" + uniq("C"),
                    "contact": "李工",
                    "contactPhone": "13800000000",
                    "description": "尺寸超差 2 件",
                    "severity": "L3",
                })
                assert complaint["complaintNo"]
                pending = await api.ok("GET",
                                       "/api/v1/system/open-api/deliveries?status=PENDING")
                failed = next(item for item in pending["list"]
                              if item["eventType"] == "complaint.created")
                await api.ok("POST", "/api/v1/system/open-api/deliveries/dispatch",
                             json={"limit": 10})
                dead = await api.ok(
                    "GET",
                    f"/api/v1/system/open-api/deliveries?status=DEAD")
                assert any(item["id"] == failed["id"] for item in dead["list"])

                # ---- 死信重排 + 恢复成功 ----
                _FakeHttpx.status = 200
                retry = await api.ok("POST",
                                     "/api/v1/system/open-api/deliveries/retry-dead")
                assert retry["requeued"] >= 1
                await api.ok("POST", "/api/v1/system/open-api/deliveries/dispatch",
                             json={"limit": 10})
                recovered = await api.ok(
                    "GET", f"/api/v1/system/open-api/deliveries?status=SUCCESS")
                assert any(item["id"] == failed["id"] for item in recovered["list"])

                # ---- 人工重放 + 测试发送 ----
                replayed = await api.ok(
                    "POST",
                    f"/api/v1/system/open-api/deliveries/{delivery['id']}/replay")
                assert replayed["status"] == "SUCCESS"
                ping = await api.ok(
                    "POST",
                    f"/api/v1/system/open-api/webhooks/{endpoint['id']}/test")
                assert ping["ok"] is True and ping["statusCode"] == 200

            await api.ok("DELETE",
                         f"/api/v1/system/open-api/webhooks/{endpoint['id']}")

    run(_case())


# ============================================================ WM-036~040 标签
def test_label_print_protocols_and_reprint():
    """WM-036~040：三种协议指令、任务留痕、重打置 REPRINTED。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            markers = {"TSPL": "SIZE", "CPCL": "! 0 200 200", "ZPL": "^XA"}
            job_ids: list[int] = []
            for protocol, marker in markers.items():
                job = await api.ok("POST", "/api/v1/labels/print", json={
                    "scene": "PRODUCT",
                    "productId": seed_id("product", "P001"),
                    "batchNo": "B" + uniq("T"),
                    "qty": 6,
                    "protocol": protocol,
                    "copies": 2,
                })
                assert marker in job["content"]
                assert job["copies"] == 2
                assert job["jobNo"]
                job_ids.append(job["jobId"])

            history = await api.ok("GET", "/api/v1/labels/print-jobs")
            assert history["total"] >= 3

            origin_id = job_ids[0]
            again = await api.ok(
                "POST", f"/api/v1/labels/print-jobs/{origin_id}/reprint",
                json={"copies": 1})
            assert again["content"]
            refreshed = await api.ok("GET", "/api/v1/labels/print-jobs")
            statuses = {item["id"]: item["status"] for item in refreshed["list"]}
            assert statuses[origin_id] == "REPRINTED"

            # 未知协议拒绝
            await api.fail("POST", "/api/v1/labels/print", 40007, json={
                "scene": "PRODUCT",
                "productId": seed_id("product", "P001"),
                "protocol": "ESCPOS",
            })

            # 工单场景：建一张工单直接下发
            wo = await make_work_order(api)
            wo_job = await api.ok("POST", "/api/v1/labels/print", json={
                "scene": "WORK_ORDER", "woIds": [wo["id"]], "protocol": "TSPL",
            })
            assert "SIZE" in wo_job["content"] and wo_job["labelCount"] >= 1

    run(_case())


# ================================================================ KIO-03 扫码
def test_scan_resolve_qr_plain_and_errors():
    """KIO-03：二维码（带校验位）/ 明文兜底 / 未识别 40401 / 伪造码 40911。"""

    async def _case():
        async with make_client() as client:
            admin = await api_by_role(client, "R1")
            api = await api_by_role(client, "R3")
            wo = await make_work_order(admin)
            await start_work_order(admin, wo["id"])
            qr = build_qr_payload("WO", "F001", wo["woNo"])

            resolved = await api.ok("POST", "/api/v1/scan/resolve",
                                    json={"content": qr})
            assert resolved["type"] == "WORK_ORDER"
            assert resolved["code"] == wo["woNo"]
            assert "报工" in resolved["actions"]

            plain = await api.ok("POST", "/api/v1/scan/resolve",
                                 json={"content": wo["woNo"]})
            assert plain["type"] == "WORK_ORDER"

            product = await api.ok("POST", "/api/v1/scan/resolve",
                                   json={"content": "P001"})
            assert product["type"] == "PRODUCT"

            await api.fail("POST", "/api/v1/scan/resolve", NOT_FOUND,
                           json={"content": "NO-SUCH-" + uniq("X")})
            await api.fail("POST", "/api/v1/scan/resolve", BATCH_DUPLICATED,
                           json={"content": "WO:F001:WO999:deadbeef"})

            # 未登录拒绝
            resp = await client.post("/api/v1/scan/resolve",
                                     json={"content": qr})
            assert resp.json()["code"] == UNAUTH

    run(_case())
