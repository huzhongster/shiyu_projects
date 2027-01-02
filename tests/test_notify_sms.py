# -*- coding: utf-8 -*-
"""tests/test_notify_sms.py —— 阿里云短信适配（纯离线，假 SDK）。

不联网、不装真实凭据：``services.sms._import_sdk`` 被替换成假 SDK，
断言请求字段、模板参数 JSON、成功/失败码分支、凭据方式与批次容错。
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from services import sms


class _Req:
    def __init__(self, **kw: Any) -> None:
        self.__dict__.update(kw)


class _Runtime:
    def __init__(self, **kw: Any) -> None:
        self.__dict__.update(kw)


class _Config:
    def __init__(self, credential: Any = None, **kw: Any) -> None:
        self.credential = credential
        self.access_key_id = ""
        self.access_key_secret = ""
        self.endpoint = ""


class _FakeClient:
    instances: list["_FakeClient"] = []
    body: Any = SimpleNamespace(code="OK", message="OK", biz_id="biz-1", request_id="req-1")
    error: Exception | None = None

    def __init__(self, config: _Config) -> None:
        self.config = config
        self.calls: list[tuple[Any, Any]] = []
        _FakeClient.instances.append(self)

    def send_sms_with_options(self, request: Any, runtime: Any) -> Any:
        self.calls.append((request, runtime))
        if _FakeClient.error is not None:
            raise _FakeClient.error
        return SimpleNamespace(body=_FakeClient.body)


def _settings(**over: Any) -> dict[str, Any]:
    base = {
        "enabled": True,
        "provider": "aliyun",
        "endpoint": "dysmsapi.aliyuncs.com",
        "access_key_id": "AKID",
        "access_key_secret": "AKSECRET",
        "sign_name": "江淮涂装",
        "template_code": "SMS_100",
        "template_param_key": "code",
        "use_credential_client": False,
        "timeout_seconds": 7,
        "mock": False,
        "mock_when_unconfigured": True,
    }
    base.update(over)
    return base


@pytest.fixture(autouse=True)
def fake_sdk(monkeypatch: pytest.MonkeyPatch):
    _FakeClient.instances = []
    _FakeClient.body = SimpleNamespace(code="OK", message="OK", biz_id="biz-1", request_id="req-1")
    _FakeClient.error = None

    def _import_sdk():  # noqa: ANN202
        return (
            SimpleNamespace(SendSmsRequest=_Req),
            SimpleNamespace(RuntimeOptions=_Runtime),
            _FakeClient,
            SimpleNamespace(Config=_Config),
        )

    monkeypatch.setattr(sms, "_import_sdk", _import_sdk)
    sms.reset_client()
    yield _FakeClient
    sms.reset_client()


# ============================================================
# 配置判断
# ============================================================
def test_sms_enabled_and_configured() -> None:
    assert sms.sms_enabled(_settings()) is True
    assert sms.sms_enabled(_settings(enabled=False)) is False
    assert sms.sms_configured(_settings()) is True
    assert sms.sms_configured(_settings(sign_name="")) is False
    assert sms.sms_configured(_settings(access_key_secret="")) is False
    assert sms.sms_configured(_settings(use_credential_client=True,
                                       access_key_id="", access_key_secret="")) is True


# ============================================================
# 发送
# ============================================================
def test_send_sms_success_records_request(fake_sdk) -> None:
    result = sms.send_sms("13812341234", {"code": "123456"}, settings=_settings())
    assert result["success"] is True
    assert result["code"] == "OK"
    assert result["biz_id"] == "biz-1"

    client = fake_sdk.instances[-1]
    request, runtime = client.calls[0]
    assert request.phone_numbers == "13812341234"
    assert request.sign_name == "江淮涂装"
    assert request.template_code == "SMS_100"
    assert json.loads(request.template_param) == {"code": "123456"}
    assert runtime.connect_timeout == 7 and runtime.read_timeout == 7
    assert runtime.autoretry is False


def test_send_sms_template_code_and_sign_override(fake_sdk) -> None:
    sms.send_sms(
        "13812341234", {"code": "8888"},
        template_code="SMS_ALERT", sign_name="告警签名", settings=_settings(),
    )
    request, _ = fake_sdk.instances[-1].calls[0]
    assert request.template_code == "SMS_ALERT"
    assert request.sign_name == "告警签名"


def test_send_sms_without_params_sends_empty_template_param(fake_sdk) -> None:
    sms.send_sms("13812341234", None, settings=_settings())
    request, _ = fake_sdk.instances[-1].calls[0]
    assert request.template_param == ""


def test_template_param_fills_placeholder_and_truncates(fake_sdk) -> None:
    long_value = "x" * 40
    sms.send_sms("13812341234", {"code": "", "line": long_value}, settings=_settings())
    request, _ = fake_sdk.instances[-1].calls[0]
    payload = json.loads(request.template_param)
    assert payload["code"] == "000000", "空值要给非空缺省参数"
    assert len(payload["line"]) == 20


def test_send_sms_gateway_error(fake_sdk) -> None:
    fake_sdk.body = SimpleNamespace(code="isv.BUSINESS_LIMIT_CONTROL", message="触发限流",
                                    biz_id="", request_id="req-9")
    result = sms.send_sms("13812341234", {"code": "1"}, settings=_settings())
    assert result["success"] is False
    assert result["code"] == "isv.BUSINESS_LIMIT_CONTROL"
    assert "限流" in result["error"]


def test_send_sms_exception_is_wrapped(fake_sdk) -> None:
    fake_sdk.error = RuntimeError("network down")
    result = sms.send_sms("13812341234", {"code": "1"}, settings=_settings())
    assert result["success"] is False
    assert "network down" in result["error"]


def test_send_sms_invalid_phone_short_circuits(fake_sdk) -> None:
    result = sms.send_sms("12345", {"code": "1"}, settings=_settings())
    assert result["success"] is False
    assert "手机号" in result["error"]
    assert fake_sdk.instances == []


# ============================================================
# Mock / 未配置 / 未启用
# ============================================================
def test_unconfigured_falls_back_to_mock(fake_sdk) -> None:
    result = sms.send_sms("13812341234", {"code": "1"},
                          settings=_settings(access_key_secret=""))
    assert result["success"] is True and result["mock"] is True
    assert result["destination"] == "138****1234"
    assert fake_sdk.instances == []


def test_disabled_falls_back_to_mock(fake_sdk) -> None:
    result = sms.send_sms("13812341234", {"code": "1"}, settings=_settings(enabled=False))
    assert result["success"] is True and result["mock"] is True
    assert fake_sdk.instances == []


def test_disabled_without_mock_is_failure(fake_sdk) -> None:
    result = sms.send_sms(
        "13812341234", {"code": "1"},
        settings=_settings(enabled=False, mock_when_unconfigured=False),
    )
    assert result["success"] is False
    assert "未启用" in result["error"]


def test_unconfigured_without_mock_is_failure(fake_sdk) -> None:
    result = sms.send_sms(
        "13812341234", {"code": "1"},
        settings=_settings(access_key_secret="", mock_when_unconfigured=False),
    )
    assert result["success"] is False
    assert "未配置" in result["error"]


# ============================================================
# 客户端
# ============================================================
def test_alibaba_client_is_singleton_and_resettable(fake_sdk) -> None:
    first = sms.get_alibaba_client(_settings())
    second = sms.get_alibaba_client(_settings())
    assert first is not None and first is second
    assert len(fake_sdk.instances) == 1

    sms.reset_client()
    third = sms.get_alibaba_client(_settings())
    assert third is not first
    assert len(fake_sdk.instances) == 2


def test_alibaba_client_returns_none_when_unconfigured() -> None:
    assert sms.get_alibaba_client(_settings(sign_name="")) is None


def test_credential_client_mode_used_first(monkeypatch: pytest.MonkeyPatch, fake_sdk) -> None:
    used: list[str] = []

    class _Credential:
        pass

    def _import_credential_client():
        used.append("credential")
        return _Credential

    monkeypatch.setattr(sms, "_import_credential_client", _import_credential_client)
    client = sms.get_alibaba_client(
        _settings(use_credential_client=True, access_key_id="", access_key_secret="")
    )
    assert client is not None
    assert used == ["credential"]
    assert isinstance(client.config.credential, _Credential)


# ============================================================
# 验证码与批量
# ============================================================
def test_send_sms_code_uses_param_key(fake_sdk) -> None:
    result = sms.send_sms_code("13812341234", "654321",
                               settings=_settings(template_param_key="vcode"))
    assert result["success"] is True
    request, _ = fake_sdk.instances[-1].calls[0]
    assert json.loads(request.template_param) == {"vcode": "654321"}


def test_batch_sends_each_phone_and_masks_failures(fake_sdk, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class _PartialClient(_FakeClient):
        def send_sms_with_options(self, request: Any, runtime: Any) -> Any:
            calls.append(request.phone_numbers)
            if request.phone_numbers == "13900000000":
                return SimpleNamespace(body=SimpleNamespace(
                    code="isv.MOBILE_NUMBER_ILLEGAL", message="号码非法",
                    biz_id="", request_id="req-bad"))
            return SimpleNamespace(body=SimpleNamespace(
                code="OK", message="OK", biz_id="b", request_id="r"))

    monkeypatch.setattr(sms, "_import_sdk", lambda: (
        SimpleNamespace(SendSmsRequest=_Req),
        SimpleNamespace(RuntimeOptions=_Runtime),
        _PartialClient,
        SimpleNamespace(Config=_Config),
    ))
    sms.reset_client()

    result = sms.send_sms_batch(
        ["13812341234", "13900000000"], {"code": "1"}, settings=_settings(),
    )
    assert result["success"] is True  # 部分成功
    assert result["sent"] == 1
    assert result["failed"] and result["failed"][0].startswith("139****0000:"), \
        "失败原因里必须是脱敏手机号"
    assert calls == ["13812341234", "13900000000"]


def test_batch_empty_phones() -> None:
    result = sms.send_sms_batch([], {"code": "1"}, settings=_settings())
    assert result["success"] is False
    assert result["sent"] == 0
    assert "无收件手机号" in result["error"]


def test_batch_mock_marks_results(fake_sdk) -> None:
    result = sms.send_sms_batch(
        ["13812341234", "13900000000"], {"code": "1"}, settings=_settings(mock=True),
    )
    assert result["success"] is True
    assert result["mock"] is True
    assert result["sent"] == 2
    assert result["failed"] == []
    assert all(r.get("mock") for r in result["results"])
    for item in result["results"]:
        assert item["phone"].count("*") == 4, "结果里的手机号必须脱敏"
