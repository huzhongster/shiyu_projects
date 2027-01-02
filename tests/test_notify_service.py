# -*- coding: utf-8 -*-
"""tests/test_notify_service.py —— 统一通知门面（纯离线，发送全部打桩）。

覆盖：节流去重、级别路由、收件人分组去重、渠道失败隔离、事件级覆盖、
渠道测试绕过节流、配置热加载。
"""
from __future__ import annotations

from typing import Any

import pytest

from services import mailer, notify_service, sms


def _notify_cfg(**over: Any) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "enabled": True,
        "channels": {
            "email": {
                "enabled": True, "smtp_host": "smtp.example.com", "smtp_port": 465,
                "use_ssl": True, "use_starttls": False, "sender": "alerts@example.com",
                "sender_name": "江淮涂装质量平台", "username": "", "timeout_seconds": 10,
            },
            "sms": {
                "enabled": True, "sign_name": "江淮涂装", "template_code": "SMS_ALERT",
                "template_params": ["code"],
            },
            "webhook": {
                "enabled": True, "url": "https://hook.example.com/robot",
                "type": "dingtalk", "timeout_seconds": 5,
            },
        },
        "recipients": {
            "ops": {
                "emails": ["ops@example.com", "ops@example.com"],
                "phones": ["13800000001"],
            },
            "oncall": {
                "emails": ["oncall@example.com"],
                "phones": ["13800000002", "13800000001"],
            },
        },
        "routing": {
            "warning": {"channels": ["email"], "groups": ["ops"]},
            "major": {"channels": ["email", "sms"], "groups": ["ops", "oncall"]},
            "severe": {"channels": ["email", "sms", "webhook"], "groups": ["ops", "oncall"]},
        },
        "throttle_seconds": 60,
        "mock": False,
        "mock_when_unconfigured": True,
    }
    cfg.update(over)
    return cfg


def _sms_cfg(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "enabled": True, "provider": "aliyun", "endpoint": "dysmsapi.aliyuncs.com",
        "access_key_id": "AK", "access_key_secret": "SK", "sign_name": "江淮涂装",
        "template_code": "SMS_ALERT", "template_param_key": "code",
        "use_credential_client": False, "timeout_seconds": 5,
        "mock": False, "mock_when_unconfigured": True,
    }
    base.update(over)
    return base


class _Calls:
    def __init__(self) -> None:
        self.email: list[dict[str, Any]] = []
        self.sms: list[dict[str, Any]] = []
        self.webhook: list[dict[str, Any]] = []


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch):
    """把 notify_service 的配置读取与三个发送器全部换成记录桩。"""
    calls = _Calls()
    cfg_holder: dict[str, Any] = {"notify": _notify_cfg(), "sms": _sms_cfg()}

    def _send_email(to, subject, body, **kw):  # noqa: ANN001
        calls.email.append({"to": list(to), "subject": subject, "body": body, **kw})
        return {"success": True, "recipients": len(to)}

    def _send_sms_batch(phones, template_params=None, **kw):  # noqa: ANN001
        calls.sms.append({"phones": list(phones), "params": template_params, **kw})
        return {"success": True, "sent": len(phones), "failed": [], "results": []}

    class _Resp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

    def _post(url, json=None, timeout=None):  # noqa: ANN001
        calls.webhook.append({"url": url, "json": json, "timeout": timeout})
        return _Resp()

    monkeypatch.setattr(notify_service, "get_notify_settings", lambda: cfg_holder["notify"])
    monkeypatch.setattr(notify_service, "get_sms_settings", lambda: cfg_holder["sms"])
    monkeypatch.setattr(notify_service.mailer, "send_email", _send_email)
    monkeypatch.setattr(notify_service.sms, "send_sms_batch", _send_sms_batch)
    monkeypatch.setattr(notify_service.httpx, "post", _post)
    monkeypatch.setattr(notify_service, "clear_settings_cache", lambda: None)
    monkeypatch.setattr(notify_service.sms, "reset_client", lambda: None)

    notify_service.clear_throttle()
    yield calls, cfg_holder
    notify_service.clear_throttle()


# ============================================================
# 节流
# ============================================================
def test_throttle_blocks_within_window(harness) -> None:
    assert notify_service.check_throttle("k1", 60) is True
    assert notify_service.check_throttle("k1", 60) is False, "窗口内重复应被拦"
    assert notify_service.check_throttle("k2", 60) is True, "不同 key 互不影响"

    notify_service.clear_throttle()
    assert notify_service.check_throttle("k1", 60) is True


def test_throttle_zero_window_never_blocks(harness) -> None:
    assert notify_service.check_throttle("k", 0) is True
    assert notify_service.check_throttle("k", 0) is True


def test_throttle_ignores_empty_key(harness) -> None:
    assert notify_service.check_throttle("", 60) is True
    assert notify_service.check_throttle("", 60) is True


# ============================================================
# 收件人
# ============================================================
def test_collect_recipients_dedupes_and_preserves_order() -> None:
    emails, phones = notify_service.collect_recipients(
        _notify_cfg(), ["ops", "oncall"],
    )
    assert emails == ["ops@example.com", "oncall@example.com"]
    assert phones == ["13800000001", "13800000002"]
    assert notify_service.collect_recipients(_notify_cfg(), []) == ([], [])
    assert notify_service.collect_recipients(_notify_cfg(), ["不存在的组"]) == ([], [])


# ============================================================
# send_alert
# ============================================================
def test_send_alert_routes_by_level(harness) -> None:
    calls, _ = harness
    result = notify_service.send_alert({
        "level": "warning", "title": "节拍偏高", "message": "ST03 停机 63s",
        "dedup_key": "warn-1",
    })
    assert result["sent"] is True
    assert result["throttled"] is False
    assert set(result["channels"].keys()) == {"email"}, "warning 只走 email"
    assert calls.email[0]["to"] == ["ops@example.com"]
    assert calls.sms == [] and calls.webhook == []


def test_send_alert_major_hits_email_and_sms(harness) -> None:
    calls, _ = harness
    result = notify_service.send_alert({
        "level": "major", "title": "停线", "message": "L1 停线",
        "dedup_key": "major-1", "line": "L1", "code": "105",
    })
    assert set(result["channels"].keys()) == {"email", "sms"}
    assert sorted(calls.sms[0]["phones"]) == ["13800000001", "13800000002"]
    assert calls.sms[0]["params"] == {"code": "105"}, "模板参数按 channels.sms.template_params 取"
    assert calls.sms[0]["template_code"] == "SMS_ALERT"
    assert calls.sms[0]["sign_name"] == "江淮涂装"
    assert calls.email[0]["to"] == ["ops@example.com", "oncall@example.com"]


def test_send_alert_throttles_duplicate_dedup_key(harness) -> None:
    calls, _ = harness
    first = notify_service.send_alert({"level": "warning", "title": "A", "dedup_key": "dup"})
    second = notify_service.send_alert({"level": "warning", "title": "A", "dedup_key": "dup"})
    assert first["sent"] is True
    assert second["throttled"] is True and second["sent"] is False
    assert len(calls.email) == 1, "被节流的告警不应再触发发送"


def test_send_alert_event_throttle_override_zero(harness) -> None:
    calls, _ = harness
    notify_service.send_alert({"level": "warning", "title": "A", "dedup_key": "d",
                               "throttle_seconds": 0})
    notify_service.send_alert({"level": "warning", "title": "A", "dedup_key": "d",
                               "throttle_seconds": 0})
    assert len(calls.email) == 2, "事件级 throttle_seconds=0 表示不节流"


def test_send_alert_disabled_globally(harness) -> None:
    calls, holder = harness
    holder["notify"] = _notify_cfg(enabled=False)
    result = notify_service.send_alert({"level": "warning", "title": "A"})
    assert result["sent"] is False
    assert result["disabled"] is True
    assert result["channels"] == {}
    assert calls.email == []


def test_send_alert_event_overrides_channels_and_groups(harness) -> None:
    calls, _ = harness
    notify_service.send_alert({
        "level": "warning", "title": "只发给 oncall",
        "channels": ["email"], "groups": ["oncall"], "dedup_key": "ov-1",
    })
    assert calls.email[0]["to"] == ["oncall@example.com"]


def test_send_alert_unknown_level_falls_back_to_warning(harness) -> None:
    calls, _ = harness
    result = notify_service.send_alert({"level": "urgent!!", "title": "未知级别",
                                        "dedup_key": "lvl-1"})
    assert set(result["channels"].keys()) == {"email"}
    assert calls.email


def test_send_alert_channel_failure_is_isolated(harness, monkeypatch: pytest.MonkeyPatch) -> None:
    calls, _ = harness

    def _boom(*_a, **_kw):  # noqa: ANN002, ANN003
        raise RuntimeError("smtp exploded")

    monkeypatch.setattr(notify_service.mailer, "send_email", _boom)
    result = notify_service.send_alert({
        "level": "severe", "title": "多渠道路由", "dedup_key": "iso-1",
    })
    assert result["sent"] is True, "email 失败不影响 sms/webhook"
    assert result["channels"]["email"]["success"] is False
    assert "smtp exploded" in result["channels"]["email"]["error"]
    assert result["channels"]["sms"]["success"] is True
    assert result["channels"]["webhook"]["success"] is True
    assert calls.webhook[0]["json"] == {
        "msgtype": "text",
        "text": {"content": "多渠道路由"},
    }


def test_send_alert_skips_disabled_channel(harness) -> None:
    calls, holder = harness
    cfg = _notify_cfg()
    cfg["channels"]["sms"]["enabled"] = False
    holder["notify"] = cfg
    result = notify_service.send_alert({
        "level": "major", "title": "短信渠道关闭", "dedup_key": "dis-1",
    })
    assert result["channels"]["sms"].get("skipped") is True
    assert calls.sms == []


def test_send_alert_webhook_feishu_payload(harness) -> None:
    calls, holder = harness
    cfg = _notify_cfg()
    cfg["channels"]["webhook"]["type"] = "feishu"
    holder["notify"] = cfg
    notify_service.send_alert({"level": "severe", "title": "飞书", "dedup_key": "fs-1"})
    assert calls.webhook[0]["json"] == {"msg_type": "text", "content": {"text": "飞书"}}


def test_send_alert_webhook_failure_captured(harness, monkeypatch: pytest.MonkeyPatch) -> None:
    _, _holder = harness

    def _boom(*_a, **_kw):  # noqa: ANN002, ANN003
        raise RuntimeError("dns error")

    monkeypatch.setattr(notify_service.httpx, "post", _boom)
    result = notify_service.send_alert({"level": "severe", "title": "勾子挂了",
                                        "dedup_key": "wf-1"})
    assert result["channels"]["webhook"]["success"] is False
    assert "dns error" in result["channels"]["webhook"]["error"]


# ============================================================
# test_channels / reload
# ============================================================
def test_test_channels_bypasses_throttle(harness) -> None:
    calls, _ = harness
    # 先把节流状态占满（节流键与标题同名）
    notify_service.check_throttle("【测试】通知渠道连通性测试", 3600)
    results = notify_service.test_channels(["email"])
    assert results["email"]["success"] is True
    assert len(calls.email) >= 1


def test_test_channels_uses_explicit_recipients(harness) -> None:
    calls, _ = harness
    results = notify_service.test_channels(
        ["email", "sms"], emails=["someone@example.com"], phones=["13900000000"],
    )
    assert set(results.keys()) == {"email", "sms"}
    assert calls.email[0]["to"] == ["someone@example.com"]
    assert calls.sms[0]["phones"] == ["13900000000"]


def test_test_channels_skips_disabled(harness) -> None:
    calls, holder = harness
    cfg = _notify_cfg()
    cfg["channels"]["email"]["enabled"] = False
    holder["notify"] = cfg
    results = notify_service.test_channels(["email"])
    assert results["email"].get("skipped") is True
    assert calls.email == []


def test_reload_config_returns_status(harness, monkeypatch: pytest.MonkeyPatch) -> None:
    _, _holder = harness
    monkeypatch.setattr(notify_service, "channel_status", lambda: {"env": "test", "channels": {}})
    status = notify_service.reload_config()
    assert status == {"env": "test", "channels": {}}
