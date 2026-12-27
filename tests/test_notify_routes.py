# -*- coding: utf-8 -*-
"""tests/test_notify_routes.py —— /api/v1/notify/* 端点（离线，不连 DB / 不真发）。

用一个最小 FastAPI 应用（只挂通知子路由 + 统一错误处理）验证：权限矩阵、
参数校验、成功包络、失败映射到 ``50303``，以及短信模板参数映射。
"""
from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from routes.api_v1 import register_error_handlers
from routes.api_v1.notify_routes import router as notify_router


def _build_client() -> TestClient:
    app = FastAPI()

    @app.middleware("http")
    async def _inject_user(request: Request, call_next):  # noqa: ANN001, ANN202
        role = request.headers.get("x-test-role", "ops")
        request.state.user = {"userUid": "u-test", "username": "tester",
                              "displayName": "Tester", "role": role}
        return await call_next(request)

    app.include_router(notify_router, prefix="/api/v1")
    register_error_handlers(app)
    return TestClient(app)


@pytest.fixture
def client() -> TestClient:
    return _build_client()


def _role(role: str) -> dict[str, str]:
    return {"X-Test-Role": role}


# ============================================================
# GET /notify/channels
# ============================================================
def test_channels_returns_masked_status(client: TestClient) -> None:
    r = client.get("/api/v1/notify/channels", headers=_role("ops"))
    assert r.status_code == 200
    payload = r.json()
    assert payload["code"] == 0
    data = payload["data"]
    assert set(data["channels"].keys()) == {"email", "sms", "webhook"}
    assert "recipients" in data and "routing" in data


def test_channels_denied_for_supplier(client: TestClient) -> None:
    r = client.get("/api/v1/notify/channels", headers=_role("supplier"))
    assert r.status_code == 403
    assert r.json()["code"] == 40302


# ============================================================
# POST /notify/email
# ============================================================
def test_email_invalid_address_is_bad_param(client: TestClient) -> None:
    r = client.post("/api/v1/notify/email", headers=_role("ops"), json={
        "to": ["not-an-email"], "subject": "主题", "body": "正文",
    })
    assert r.status_code == 400
    payload = r.json()
    assert payload["code"] == 40001
    assert "邮箱格式不正确" in payload["message"]


def test_email_success_envelope(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def _send(to, subject, body, **kw):  # noqa: ANN001
        captured.update({"to": to, "subject": subject, "body": body, **kw})
        return {"success": True, "recipients": len(to), "message": "邮件已发送至 2 个收件人"}

    monkeypatch.setattr("routes.api_v1.notify_routes.mailer.send_email", _send)
    r = client.post("/api/v1/notify/email", headers=_role("ops"), json={
        "to": "a@example.com, b@example.com", "subject": "巡检日报",
        "body": "一切正常", "cc": ["c@example.com"],
    })
    assert r.status_code == 200
    payload = r.json()
    assert payload["code"] == 0
    assert payload["data"]["recipients"] == 2
    assert captured["to"] == ["a@example.com", "b@example.com"]
    assert captured["cc"] == ["c@example.com"]


def test_email_failure_maps_to_50303(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "routes.api_v1.notify_routes.mailer.send_email",
        lambda *a, **kw: {"success": False, "error": "smtp timeout"},
    )
    r = client.post("/api/v1/notify/email", headers=_role("ops"), json={
        "to": ["a@example.com"], "subject": "主题", "body": "正文",
    })
    assert r.status_code == 503
    payload = r.json()
    assert payload["code"] == 50303
    assert "smtp timeout" in payload["message"]
    assert payload["error"]["detail"]["channel"] == "email"


def test_email_denied_for_supplier(client: TestClient) -> None:
    r = client.post("/api/v1/notify/email", headers=_role("supplier"), json={
        "to": ["a@example.com"], "subject": "主题", "body": "正文",
    })
    assert r.status_code == 403
    assert r.json()["code"] == 40302


# ============================================================
# POST /notify/sms
# ============================================================
def test_sms_maps_code_to_template_param(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    monkeypatch.setattr(
        "routes.api_v1.notify_routes.resolve_sms_channel_settings",
        lambda *a, **kw: {"template_params": ["vcode"]},
    )

    def _batch(phones, params=None, **kw):  # noqa: ANN001
        captured.update({"phones": phones, "params": params, **kw})
        return {"success": True, "sent": len(phones), "failed": [], "results": []}

    monkeypatch.setattr("routes.api_v1.notify_routes.sms.send_sms_batch", _batch)
    r = client.post("/api/v1/notify/sms", headers=_role("ops"), json={
        "phones": "13812341234,13900000000", "code": "654321",
        "template_code": "SMS_X", "sign_name": "签名",
    })
    assert r.status_code == 200
    payload = r.json()
    assert payload["code"] == 0
    assert payload["data"]["sent"] == 2
    assert captured["phones"] == ["13812341234", "13900000000"]
    assert captured["params"] == {"vcode": "654321"}
    assert captured["template_code"] == "SMS_X"
    assert captured["sign_name"] == "签名"


def test_sms_explicit_template_params_take_precedence(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    monkeypatch.setattr(
        "routes.api_v1.notify_routes.resolve_sms_channel_settings",
        lambda *a, **kw: {"template_params": ["code"]},
    )

    def _batch(phones, params=None, **kw):  # noqa: ANN001
        captured.update({"params": params})
        return {"success": True, "sent": 1, "failed": [], "results": []}

    monkeypatch.setattr("routes.api_v1.notify_routes.sms.send_sms_batch", _batch)
    r = client.post("/api/v1/notify/sms", headers=_role("ops"), json={
        "phones": ["13812341234"], "code": "111111",
        "template_params": {"code": "222222", "line": "L1"},
    })
    assert r.status_code == 200
    assert captured["params"] == {"code": "222222", "line": "L1"}


def test_sms_invalid_phone_is_bad_param(client: TestClient) -> None:
    r = client.post("/api/v1/notify/sms", headers=_role("ops"),
                    json={"phones": ["12345"], "code": "1"})
    assert r.status_code == 400
    assert r.json()["code"] == 40001
    assert "手机号格式不正确" in r.json()["message"]


def test_sms_all_failed_maps_to_50303(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "routes.api_v1.notify_routes.sms.send_sms_batch",
        lambda *a, **kw: {"success": False, "sent": 0, "failed": ["138****1234:限流"],
                          "results": [], "error": "全部失败"},
    )
    r = client.post("/api/v1/notify/sms", headers=_role("ops"),
                    json={"phones": ["13812341234"], "code": "1"})
    assert r.status_code == 503
    assert r.json()["code"] == 50303


# ============================================================
# POST /notify/test
# ============================================================
def test_test_endpoint_reports_success(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "routes.api_v1.notify_routes.notify_service.test_channels",
        lambda channels=None, **kw: {"email": {"success": True}, "sms": {"skipped": True}},
    )
    r = client.post("/api/v1/notify/test", headers=_role("ops"),
                    json={"channels": ["email", "sms"], "groups": ["ops"]})
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["success"] is True
    assert data["results"]["sms"]["skipped"] is True


def test_test_endpoint_success_false_when_all_fail(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "routes.api_v1.notify_routes.notify_service.test_channels",
        lambda channels=None, **kw: {"email": {"success": False, "error": "x"}},
    )
    r = client.post("/api/v1/notify/test", headers=_role("ops"), json={"channels": ["email"]})
    assert r.status_code == 200
    assert r.json()["data"]["success"] is False


def test_test_endpoint_validates_explicit_phones(client: TestClient) -> None:
    r = client.post("/api/v1/notify/test", headers=_role("ops"),
                    json={"channels": ["sms"], "phones": ["abc"]})
    assert r.status_code == 400
    assert r.json()["code"] == 40001


# ============================================================
# POST /notify/alert
# ============================================================
def test_alert_endpoint_passes_event(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def _send(event):  # noqa: ANN001
        captured.update(event)
        return {"sent": True, "throttled": False,
                "channels": {"email": {"success": True}}}

    monkeypatch.setattr("routes.api_v1.notify_routes.notify_service.send_alert", _send)
    r = client.post("/api/v1/notify/alert", headers=_role("ops"), json={
        "level": "major", "title": "L1 停线", "message": "停机 63s",
        "channels": ["email"], "groups": ["oncall"], "throttle_seconds": 5,
        "params": {"line": "L1", "code": "105"},
    })
    assert r.status_code == 200
    payload = r.json()
    assert payload["code"] == 0
    assert captured["level"] == "major"
    assert captured["title"] == "L1 停线"
    assert captured["dedup_key"] == "L1 停线", "缺省 dedup_key 取 title"
    assert captured["channels"] == ["email"]
    assert captured["groups"] == ["oncall"]
    assert captured["throttle_seconds"] == 5
    assert captured["line"] == "L1" and captured["code"] == "105"


def test_alert_endpoint_requires_title(client: TestClient) -> None:
    r = client.post("/api/v1/notify/alert", headers=_role("ops"), json={"level": "major"})
    assert r.status_code in (400, 422), "缺 title 应被参数校验拦下"
    assert r.json()["code"] != 0


# ============================================================
# POST /notify/reload
# ============================================================
def test_reload_requires_sysadmin(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "routes.api_v1.notify_routes.notify_service.reload_config",
        lambda: {"env": "test", "channels": {}},
    )
    denied = client.post("/api/v1/notify/reload", headers=_role("ops"))
    assert denied.status_code == 403
    assert denied.json()["code"] == 40302

    allowed = client.post("/api/v1/notify/reload", headers=_role("sysadmin"))
    assert allowed.status_code == 200
    assert allowed.json()["code"] == 0
    assert "重新加载" in allowed.json()["message"]
