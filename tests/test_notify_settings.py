# -*- coding: utf-8 -*-
"""tests/test_notify_settings.py —— 通知配置加载/归一/脱敏（纯离线）。

断言的重点：
* 配置文件默认值（渠道默认关闭、Mock 默认开启）不被无意改动；
* 环境变量优先级高于 JSON，且 ``0`` / ``false`` 能被正确识别（假值陷阱）；
* ``channel_status()`` 里**不能**出现口令、AK Secret、完整手机号/邮箱。
"""
from __future__ import annotations

import json

import pytest

from services import notify_settings
from services.notify_common import as_int, env_bool, valid_email, valid_phone

_ENV_KEYS = (
    "JAC_SMS_ENABLED", "JAC_SMS_PROVIDER", "JAC_ALIBABA_ENDPOINT", "JAC_ALIBABA_ACCESS_KEY_ID",
    "JAC_ALIBABA_ACCESS_KEY_SECRET", "JAC_ALIBABA_SIGN_NAME", "JAC_ALIBABA_TEMPLATE_CODE",
    "JAC_ALIBABA_TEMPLATE_PARAM_KEY", "JAC_ALIBABA_USE_CREDENTIAL_CLIENT",
    "JAC_ALIBABA_OTP_TEMPLATE_CODE", "JAC_ALIBABA_OTP_PARAM_KEY",
    "JAC_ALIBABA_TEMP_PASSWORD_TEMPLATE_CODE", "JAC_ALIBABA_TEMP_PASSWORD_PARAM_KEY",
    "JAC_ALIBABA_TEMP_PASSWORD_HOURS_KEY",
    "JAC_SMS_TIMEOUT_SECONDS", "JAC_SMS_MOCK", "JAC_SMS_MOCK_WHEN_UNCONFIGURED",
    "ALIBABA_ACCESS_KEY_ID", "ALIBABA_ACCESS_KEY_SECRET", "ALIBABA_SIGN_NAME",
    "ALIBABA_TEMPLATE_CODE", "ALIBABA_TEMPLATE_PARAM_KEY", "ALIBABA_ENDPOINT",
    "ALIBABA_USE_CREDENTIAL_CLIENT",
    "JAC_NOTIFY_ENABLED", "JAC_NOTIFY_THROTTLE_SECONDS", "JAC_NOTIFY_MOCK",
    "JAC_NOTIFY_MOCK_WHEN_UNCONFIGURED",
    "JAC_NOTIFY_EMAIL_ENABLED", "JAC_NOTIFY_SMTP_HOST", "JAC_NOTIFY_SMTP_PORT",
    "JAC_NOTIFY_SMTP_USE_SSL", "JAC_NOTIFY_SMTP_USE_STARTTLS", "JAC_NOTIFY_SMTP_SENDER",
    "JAC_NOTIFY_SMTP_SENDER_NAME", "JAC_NOTIFY_SMTP_USERNAME", "JAC_NOTIFY_SMTP_PASSWORD",
    "JAC_NOTIFY_SMTP_TIMEOUT_SECONDS", "SMTP_PASSWORD",
    "JAC_NOTIFY_SMS_ENABLED", "JAC_NOTIFY_SMS_SIGN_NAME", "JAC_NOTIFY_SMS_TEMPLATE_CODE",
    "JAC_NOTIFY_SMS_TEMPLATE_PARAMS",
    "JAC_NOTIFY_WEBHOOK_ENABLED", "JAC_NOTIFY_WEBHOOK_URL", "JAC_NOTIFY_WEBHOOK_TYPE",
    "JAC_NOTIFY_WEBHOOK_TIMEOUT_SECONDS",
)


@pytest.fixture(autouse=True)
def clean_notify_env(monkeypatch: pytest.MonkeyPatch):
    """清掉通知相关环境变量与配置缓存，保证用例互不影响。"""
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    notify_settings.clear_settings_cache()
    yield
    notify_settings.clear_settings_cache()


# ============================================================
# 基础工具
# ============================================================
def test_common_validators_and_parsers() -> None:
    assert valid_phone("13812341234")
    assert not valid_phone("12812341234")  # 第二位必须 3-9
    assert not valid_phone("1381234123")
    assert valid_email("alice+alert@example.com.cn")
    assert not valid_email("not-an-email")
    assert as_int("5", 10, minimum=1, maximum=9) == 5
    assert as_int("999", 10, minimum=1, maximum=9) == 9
    assert as_int(None, 10, minimum=1) == 10
    assert as_int("", 10) == 10
    assert env_bool("DEFINITELY_NOT_SET_ENV", default=True) is True


# ============================================================
# 默认值
# ============================================================
def test_sms_defaults_are_safe() -> None:
    cfg = notify_settings.get_sms_settings()
    assert cfg["enabled"] is False, "短信默认关闭，避免误发"
    assert cfg["provider"] == "aliyun"
    assert cfg["endpoint"] == "dysmsapi.aliyuncs.com"
    assert cfg["template_param_key"] == "code"
    assert cfg["mock_when_unconfigured"] is True
    assert cfg["access_key_id"] == "" and cfg["access_key_secret"] == ""


def test_notify_defaults_shape() -> None:
    cfg = notify_settings.get_notify_settings()
    assert cfg["enabled"] is True
    assert cfg["throttle_seconds"] == 1800
    assert set(cfg["channels"].keys()) >= {"email", "sms", "webhook"}
    for name in ("email", "sms", "webhook"):
        assert cfg["channels"][name]["enabled"] is False, f"{name} 渠道默认关闭"
    # 配置里的 recipients/routing 被归一成 {group: {emails, phones}}
    assert "ops" in cfg["recipients"]
    assert set(cfg["recipients"]["ops"].keys()) == {"emails", "phones"}
    assert "warning" in cfg["routing"]
    assert cfg["routing"]["major"]["channels"] == ["email", "sms"]


# ============================================================
# 环境变量覆盖
# ============================================================
def test_env_overrides_sms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_SMS_ENABLED", "1")
    monkeypatch.setenv("JAC_ALIBABA_ACCESS_KEY_ID", "AK123456789")
    monkeypatch.setenv("JAC_ALIBABA_ACCESS_KEY_SECRET", "SECRET987654")
    monkeypatch.setenv("JAC_ALIBABA_SIGN_NAME", "江淮涂装")
    monkeypatch.setenv("JAC_ALIBABA_TEMPLATE_CODE", "SMS_0001")
    monkeypatch.setenv("JAC_SMS_TIMEOUT_SECONDS", "999")
    notify_settings.clear_settings_cache()

    cfg = notify_settings.get_sms_settings()
    assert cfg["enabled"] is True
    assert cfg["access_key_id"] == "AK123456789"
    assert cfg["sign_name"] == "江淮涂装"
    assert cfg["template_code"] == "SMS_0001"
    assert cfg["timeout_seconds"] == 120, "超时按最大值钳制"


def test_env_false_is_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """``JAC_NOTIFY_ENABLED=0`` 必须真的关掉，而不是被 ``or default`` 吃掉。"""
    monkeypatch.setenv("JAC_NOTIFY_ENABLED", "0")
    monkeypatch.setenv("JAC_NOTIFY_THROTTLE_SECONDS", "0")
    notify_settings.clear_settings_cache()

    cfg = notify_settings.get_notify_settings()
    assert cfg["enabled"] is False
    assert cfg["throttle_seconds"] == 0


def test_legacy_alibaba_env_names_supported(monkeypatch: pytest.MonkeyPatch) -> None:
    """deepagent_plc 的旧环境变量名（ALIBABA_* / SMTP_PASSWORD）仍可复用。"""
    monkeypatch.setenv("ALIBABA_ACCESS_KEY_ID", "OLD_AK")
    monkeypatch.setenv("ALIBABA_ACCESS_KEY_SECRET", "OLD_SK")
    monkeypatch.setenv("SMTP_PASSWORD", "mail-pass-123")
    notify_settings.clear_settings_cache()

    assert notify_settings.get_sms_settings()["access_key_id"] == "OLD_AK"
    assert notify_settings.resolve_email_settings()["password"] == "mail-pass-123"


def test_email_settings_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_NOTIFY_EMAIL_ENABLED", "1")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_PORT", "587")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_USE_SSL", "0")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_USE_STARTTLS", "1")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_SENDER", "alerts@example.com")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_PASSWORD", "p@ss")
    notify_settings.clear_settings_cache()

    cfg = notify_settings.resolve_email_settings()
    assert cfg["enabled"] is True
    assert cfg["smtp_host"] == "smtp.example.com"
    assert cfg["smtp_port"] == 587
    assert cfg["use_ssl"] is False and cfg["use_starttls"] is True
    assert cfg["sender"] == "alerts@example.com"
    assert cfg["password"] == "p@ss"


def test_sms_channel_falls_back_to_sms_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """notify_config.channels.sms 没填签名/模板时，回退 sms_config 的值。"""
    monkeypatch.setenv("JAC_ALIBABA_SIGN_NAME", "回退签名")
    monkeypatch.setenv("JAC_ALIBABA_TEMPLATE_CODE", "SMS_FALLBACK")
    notify_settings.clear_settings_cache()

    ch = notify_settings.resolve_sms_channel_settings()
    assert ch["sign_name"] == "回退签名"
    assert ch["template_code"] == "SMS_FALLBACK"
    assert ch["template_params"] == ["code"], "缺省参数键取 template_param_key"
    assert ch["enabled"] is False


def test_webhook_type_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_NOTIFY_WEBHOOK_TYPE", "FEISHU")
    notify_settings.clear_settings_cache()
    assert notify_settings.resolve_webhook_settings()["type"] == "feishu"

    monkeypatch.setenv("JAC_NOTIFY_WEBHOOK_TYPE", "slack")
    notify_settings.clear_settings_cache()
    assert notify_settings.resolve_webhook_settings()["type"] == "dingtalk", "未知类型回退钉钉"


# ============================================================
# 脱敏状态
# ============================================================
def test_channel_status_never_leaks_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_ALIBABA_ACCESS_KEY_ID", "AKID_VERY_SECRET_1234")
    monkeypatch.setenv("JAC_ALIBABA_ACCESS_KEY_SECRET", "SK_VERY_SECRET_5678")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_PASSWORD", "smtp-password-should-not-appear")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_SENDER", "alert@example.com")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_USERNAME", "alert@example.com")
    monkeypatch.setenv("JAC_NOTIFY_WEBHOOK_URL", "https://oapi.dingtalk.com/robot/send?access_token=SECRET")
    notify_settings.clear_settings_cache()

    status = notify_settings.channel_status()
    dumped = json.dumps(status, ensure_ascii=False)

    assert "SK_VERY_SECRET_5678" not in dumped
    assert "smtp-password-should-not-appear" not in dumped
    assert "access_token=SECRET" not in dumped
    assert "AKID_VERY_SECRET_1234" not in dumped

    email = status["channels"]["email"]
    assert email["password_configured"] is True
    assert email["sender"].startswith("al***@"), "发件人要脱敏"
    assert status["channels"]["sms"]["credential_mode"] == "ak"
    assert status["channels"]["webhook"]["url"].endswith("/***")
    # 收件人也只给脱敏值
    ops_emails = status["recipients"]["ops"]["emails"]
    assert all("***" in addr for addr in ops_emails)


def test_channel_status_recipient_masking() -> None:
    """配置里的真实收件人地址在状态接口里必须是脱敏形式。"""
    cfg = notify_settings.get_notify_settings()
    assert isinstance(cfg["recipients"], dict)
    status = notify_settings.channel_status()
    for entry in status["recipients"].values():
        for addr in entry["emails"]:
            assert addr == "" or "***" in addr
        for phone in entry["phones"]:
            assert "****" in phone or len(phone) <= 7


def test_reload_settings_clears_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    notify_settings.clear_settings_cache()
    first = notify_settings.get_sms_settings()
    assert first["sign_name"] == ""

    monkeypatch.setenv("JAC_ALIBABA_SIGN_NAME", "热更新签名")
    assert notify_settings.get_sms_settings()["sign_name"] == "", "缓存未清时不应变化"
    notify_settings.clear_settings_cache()
    assert notify_settings.get_sms_settings()["sign_name"] == "热更新签名"

    status = notify_settings.reload_settings()
    assert "channels" in status


# ============================================================
# 账号类短信模板（otp / temp_password）
# ============================================================
def test_account_sms_templates_default_and_legacy_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """otp 缺省回退顶层 template_code/template_param_key；temp_password 不回退。"""
    monkeypatch.setenv("JAC_ALIBABA_SIGN_NAME", "江淮涂装")
    monkeypatch.setenv("JAC_ALIBABA_TEMPLATE_CODE", "SMS_LEGACY")
    monkeypatch.setenv("JAC_ALIBABA_TEMPLATE_PARAM_KEY", "code")
    notify_settings.clear_settings_cache()

    cfg = notify_settings.get_sms_settings()
    assert cfg["templates"]["otp"]["template_code"] == "SMS_LEGACY"
    assert cfg["templates"]["otp"]["param_key"] == "code"
    assert cfg["templates"]["temp_password"]["template_code"] == "", "临时密码模板不回退"
    assert cfg["templates"]["temp_password"]["param_key"] == "password"
    assert cfg["templates"]["temp_password"]["hours_key"] == "hours"

    otp = notify_settings.resolve_account_sms_settings("otp")
    assert otp["sign_name"] == "江淮涂装"
    assert otp["template_code"] == "SMS_LEGACY"
    assert otp["template_param_key"] == "code"
    temp = notify_settings.resolve_account_sms_settings("temp_password")
    assert temp["template_code"] == "", "未单独配置时临时密码模板为空"
    assert temp["template_param_key"] == "password"
    assert temp["hours_param_key"] == "hours"


def test_account_sms_template_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_ALIBABA_TEMPLATE_CODE", "SMS_LEGACY")
    monkeypatch.setenv("JAC_ALIBABA_OTP_TEMPLATE_CODE", "SMS_OTP")
    monkeypatch.setenv("JAC_ALIBABA_OTP_PARAM_KEY", "otp")
    monkeypatch.setenv("JAC_ALIBABA_TEMP_PASSWORD_TEMPLATE_CODE", "SMS_TEMP")
    monkeypatch.setenv("JAC_ALIBABA_TEMP_PASSWORD_PARAM_KEY", "pwd")
    monkeypatch.setenv("JAC_ALIBABA_TEMP_PASSWORD_HOURS_KEY", "ttl")
    notify_settings.clear_settings_cache()

    otp = notify_settings.resolve_account_sms_settings("otp")
    assert (otp["template_code"], otp["template_param_key"]) == ("SMS_OTP", "otp")
    temp = notify_settings.resolve_account_sms_settings("temp_password")
    assert (temp["template_code"], temp["template_param_key"]) == ("SMS_TEMP", "pwd")
    assert temp["hours_param_key"] == "ttl"
    assert notify_settings.normalize_sms_purpose("temp-password") == "temp_password"
    assert notify_settings.normalize_sms_purpose("register") == "otp"


def test_channel_status_exposes_account_templates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_ALIBABA_OTP_TEMPLATE_CODE", "SMS_OTP")
    monkeypatch.setenv("JAC_ALIBABA_TEMP_PASSWORD_TEMPLATE_CODE", "SMS_TEMP")
    notify_settings.clear_settings_cache()

    sms_status = notify_settings.channel_status()["channels"]["sms"]
    templates = sms_status["templates"]
    assert templates["otp"] == {
        "template_code": "SMS_OTP", "param_key": "code", "configured": True,
    }
    assert templates["temp_password"] == {
        "template_code": "SMS_TEMP", "param_key": "password",
        "hours_key": "hours", "configured": True,
    }
