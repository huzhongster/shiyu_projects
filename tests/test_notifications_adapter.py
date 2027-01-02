# -*- coding: utf-8 -*-
"""tests/test_notifications_adapter.py —— 账号类通知适配层（纯离线）。

覆盖 ``services/notifications.py`` 的核心约定：

* 旧环境变量 ``JAC_SMTP_*`` / ``JAC_SMS_ENDPOINT|TOKEN|SENDER`` 不再生效；
* 邮件复用 ``services.mailer.send_email``、短信复用 ``services.sms.send_sms``；
* 账号类通知**强制关闭 Mock**（即使 ``JAC_SMS_MOCK=1`` / ``JAC_NOTIFY_MOCK=1``）；
* 未配置 / SDK 缺失 / 发送失败 / 模板变量超长一律抛 ``NotificationError``；
* 短信按 purpose 选模板（``templates.otp`` / ``templates.temp_password``）。
"""
from __future__ import annotations

import pytest

from services import mailer, notifications, notify_settings, sms
from services.notify_common import NotifyError

_ENV_KEYS = (
    "JAC_SMTP_HOST", "JAC_SMTP_PORT", "JAC_SMTP_USER", "JAC_SMTP_PASSWORD",
    "JAC_SMTP_FROM", "JAC_SMTP_STARTTLS", "JAC_SMTP_SSL",
    "JAC_SMS_ENDPOINT", "JAC_SMS_TOKEN", "JAC_SMS_SENDER",
    "JAC_SMS_ENABLED", "JAC_SMS_PROVIDER", "JAC_ALIBABA_ENDPOINT",
    "JAC_ALIBABA_ACCESS_KEY_ID", "JAC_ALIBABA_ACCESS_KEY_SECRET",
    "JAC_ALIBABA_SIGN_NAME", "JAC_ALIBABA_TEMPLATE_CODE",
    "JAC_ALIBABA_TEMPLATE_PARAM_KEY", "JAC_ALIBABA_USE_CREDENTIAL_CLIENT",
    "JAC_ALIBABA_OTP_TEMPLATE_CODE", "JAC_ALIBABA_OTP_PARAM_KEY",
    "JAC_ALIBABA_TEMP_PASSWORD_TEMPLATE_CODE", "JAC_ALIBABA_TEMP_PASSWORD_PARAM_KEY",
    "JAC_ALIBABA_TEMP_PASSWORD_HOURS_KEY",
    "ALIBABA_ACCESS_KEY_ID", "ALIBABA_ACCESS_KEY_SECRET", "ALIBABA_SIGN_NAME",
    "ALIBABA_TEMPLATE_CODE", "ALIBABA_TEMPLATE_PARAM_KEY", "ALIBABA_ENDPOINT",
    "ALIBABA_USE_CREDENTIAL_CLIENT",
    "JAC_SMS_TIMEOUT_SECONDS", "JAC_SMS_MOCK", "JAC_SMS_MOCK_WHEN_UNCONFIGURED",
    "JAC_NOTIFY_ENABLED", "JAC_NOTIFY_MOCK", "JAC_NOTIFY_MOCK_WHEN_UNCONFIGURED",
    "JAC_NOTIFY_EMAIL_ENABLED", "JAC_NOTIFY_SMTP_HOST", "JAC_NOTIFY_SMTP_PORT",
    "JAC_NOTIFY_SMTP_USE_SSL", "JAC_NOTIFY_SMTP_USE_STARTTLS", "JAC_NOTIFY_SMTP_SENDER",
    "JAC_NOTIFY_SMTP_SENDER_NAME", "JAC_NOTIFY_SMTP_USERNAME", "JAC_NOTIFY_SMTP_PASSWORD",
    "JAC_NOTIFY_SMTP_TIMEOUT_SECONDS", "SMTP_PASSWORD",
    "JAC_NOTIFY_SMS_ENABLED", "JAC_NOTIFY_SMS_SIGN_NAME", "JAC_NOTIFY_SMS_TEMPLATE_CODE",
    "JAC_NOTIFY_SMS_TEMPLATE_PARAMS",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch):
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    notify_settings.clear_settings_cache()
    yield
    notify_settings.clear_settings_cache()


def _configure_email(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_NOTIFY_EMAIL_ENABLED", "1")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_PORT", "465")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_SENDER", "no-reply@example.com")
    monkeypatch.setenv("JAC_NOTIFY_SMTP_PASSWORD", "smtp-secret")
    notify_settings.clear_settings_cache()


def _configure_sms(monkeypatch: pytest.MonkeyPatch, *, with_temp: bool = True) -> None:
    monkeypatch.setenv("JAC_SMS_ENABLED", "1")
    monkeypatch.setenv("JAC_ALIBABA_ACCESS_KEY_ID", "AK_TEST")
    monkeypatch.setenv("JAC_ALIBABA_ACCESS_KEY_SECRET", "SK_TEST")
    monkeypatch.setenv("JAC_ALIBABA_SIGN_NAME", "江淮涂装")
    monkeypatch.setenv("JAC_ALIBABA_OTP_TEMPLATE_CODE", "SMS_OTP_1")
    if with_temp:
        monkeypatch.setenv("JAC_ALIBABA_TEMP_PASSWORD_TEMPLATE_CODE", "SMS_TEMP_1")
    notify_settings.clear_settings_cache()


@pytest.fixture
def sdk_ready(monkeypatch: pytest.MonkeyPatch):
    called: list[bool] = []

    def _probe() -> bool:
        called.append(True)
        return True

    monkeypatch.setattr(notifications, "_sdk_available", _probe)
    return called


# ============================================================
# 旧环境变量不再读取
# ============================================================
def test_legacy_env_vars_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_SMTP_HOST", "smtp.legacy.com")
    monkeypatch.setenv("JAC_SMTP_PORT", "587")
    monkeypatch.setenv("JAC_SMTP_USER", "legacy@example.com")
    monkeypatch.setenv("JAC_SMTP_PASSWORD", "legacy-pass")
    monkeypatch.setenv("JAC_SMTP_FROM", "legacy@example.com")
    monkeypatch.setenv("JAC_SMTP_STARTTLS", "1")
    monkeypatch.setenv("JAC_SMS_ENDPOINT", "https://sms.legacy.example/send")
    monkeypatch.setenv("JAC_SMS_TOKEN", "legacy-token")
    monkeypatch.setenv("JAC_SMS_SENDER", "legacy")
    notify_settings.clear_settings_cache()

    assert notifications.email_configured() is False
    assert notifications.sms_configured() is False
    assert notifications.channel_available("email") is False
    assert notifications.channel_available("sms") is False
    with pytest.raises(notifications.NotificationError):
        notifications.send_code("email", "alice@example.com", "123456", "reset_password")
    with pytest.raises(notifications.NotificationError):
        notifications.send_code("sms", "13812341234", "123456", "reset_password")


def test_notification_error_is_notify_error() -> None:
    assert issubclass(notifications.NotificationError, NotifyError)
    err = notifications.NotificationError("通道不可用", channel="sms")
    assert str(err) == "通道不可用"
    assert err.channel == "sms"


def test_unknown_channel_is_unavailable() -> None:
    assert notifications.channel_available("webhook") is False
    with pytest.raises(notifications.NotificationError):
        notifications.send_code("webhook", "https://example.com/hook", "123456", "otp")


# ============================================================
# 邮件：配置判定与委派 mailer
# ============================================================
def test_email_configured_requires_enabled_host_sender_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_email(monkeypatch)
    assert notifications.email_configured() is True
    assert notifications.channel_available("email") is True

    # 关掉渠道开关即不可用（即使 SMTP 主机/口令齐备）
    monkeypatch.setenv("JAC_NOTIFY_EMAIL_ENABLED", "0")
    notify_settings.clear_settings_cache()
    assert notifications.email_configured() is False

    monkeypatch.setenv("JAC_NOTIFY_EMAIL_ENABLED", "1")
    monkeypatch.delenv("JAC_NOTIFY_SMTP_PASSWORD", raising=False)
    notify_settings.clear_settings_cache()
    assert notifications.email_configured() is False, "缺 SMTP 口令不可用"


def test_send_code_email_delegates_to_mailer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_email(monkeypatch)
    monkeypatch.setenv("JAC_NOTIFY_MOCK", "1")  # 账号类必须无视 Mock
    notify_settings.clear_settings_cache()
    calls: list[dict] = []

    def fake_send(to, subject, body, **kwargs):  # noqa: ANN001
        calls.append({"to": to, "subject": subject, "body": body, **kwargs})
        return {"success": True, "recipients": 1, "message": "ok"}

    monkeypatch.setattr(mailer, "send_email", fake_send)
    notifications.send_code("email", "alice@example.com", "654321", "register")

    assert len(calls) == 1
    call = calls[0]
    assert call["to"] == "alice@example.com"
    assert call["subject"] == "JAC 涂装质量平台验证码"
    assert call["body"] == "您的验证码是：654321，10 分钟内有效。请勿向他人泄露。"
    settings = call["settings"]
    assert settings["mock"] is False and settings["mock_when_unconfigured"] is False
    assert settings["enabled"] is True
    assert settings["smtp_host"] == "smtp.example.com"


def test_send_temp_password_email_delegates_to_mailer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_email(monkeypatch)
    calls: list[dict] = []

    def fake_send(to, subject, body, **kwargs):  # noqa: ANN001
        calls.append({"to": to, "subject": subject, "body": body, **kwargs})
        return {"success": True, "recipients": 1, "message": "ok"}

    monkeypatch.setattr(mailer, "send_email", fake_send)
    notifications.send_temp_password(
        "email", "alice@example.com", "Abc123!@#xyz98765", role="quality", expires_in_hours=24,
    )

    assert len(calls) == 1
    assert calls[0]["subject"] == "JAC 涂装质量平台临时密码"
    assert calls[0]["body"] == (
        "您的新临时密码为：Abc123!@#xyz98765\n该密码仅在 24 小时内有效，首次登录必须修改。"
    )


def test_email_send_failure_raises_notification_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_email(monkeypatch)

    def fake_fail(to, subject, body, **kwargs):  # noqa: ANN001
        return {"success": False, "error": "535 auth failed"}

    monkeypatch.setattr(mailer, "send_email", fake_fail)
    with pytest.raises(notifications.NotificationError) as exc:
        notifications.send_code("email", "alice@example.com", "123456", "otp")
    assert "SMTP" in str(exc.value)

    def fake_mock(to, subject, body, **kwargs):  # noqa: ANN001
        return {"success": True, "mock": True, "message": "mock"}

    monkeypatch.setattr(mailer, "send_email", fake_mock)
    with pytest.raises(notifications.NotificationError, match="邮件发送失败"):
        notifications.send_code("email", "alice@example.com", "123456", "otp")


# ============================================================
# 短信：配置判定、模板选择、委派 sms
# ============================================================
def test_sms_configured_requires_service_switch_template_credentials_sdk(
    monkeypatch: pytest.MonkeyPatch, sdk_ready: list[bool],
) -> None:
    _configure_sms(monkeypatch)
    assert notifications.sms_configured() is True, "默认 otp 用途"
    assert notifications.sms_configured("otp") is True
    assert notifications.sms_configured("temp_password") is True
    assert notifications.channel_available("sms") is True
    assert sdk_ready, "配置探测必须实际检查阿里云 SDK 是否安装"

    # 账号类短信只看 sms_config.enabled，不受告警渠道开关影响
    monkeypatch.setenv("JAC_NOTIFY_SMS_ENABLED", "0")
    notify_settings.clear_settings_cache()
    assert notifications.sms_configured("otp") is True

    # 短信服务总开关关闭 → 不可用
    monkeypatch.setenv("JAC_SMS_ENABLED", "0")
    notify_settings.clear_settings_cache()
    assert notifications.sms_configured("otp") is False

    # 凭据缺失 → 不可用
    monkeypatch.setenv("JAC_SMS_ENABLED", "1")
    monkeypatch.delenv("JAC_ALIBABA_ACCESS_KEY_SECRET", raising=False)
    notify_settings.clear_settings_cache()
    assert notifications.sms_configured("otp") is False


def test_sms_configured_false_when_sdk_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure_sms(monkeypatch)
    monkeypatch.setattr(notifications, "_sdk_available", lambda: False)
    assert notifications.sms_configured("otp") is False
    assert notifications.sms_configured("temp_password") is False
    with pytest.raises(notifications.NotificationError):
        notifications.send_code("sms", "13812341234", "123456", "otp")


def test_sms_temp_password_requires_own_template(
    monkeypatch: pytest.MonkeyPatch, sdk_ready: list[bool],
) -> None:
    _configure_sms(monkeypatch, with_temp=False)
    assert notifications.sms_configured("otp") is True
    assert notifications.sms_configured("temp_password") is False, "临时密码模板不回退 otp 模板"
    with pytest.raises(notifications.NotificationError):
        notifications.send_temp_password(
            "sms", "13812341234", "Abc123!@#xyz98765", role="quality", expires_in_hours=24,
        )


def test_send_code_sms_delegates_with_otp_template(
    monkeypatch: pytest.MonkeyPatch, sdk_ready: list[bool],
) -> None:
    _configure_sms(monkeypatch)
    monkeypatch.setenv("JAC_SMS_MOCK", "1")  # 账号类必须无视 Mock
    notify_settings.clear_settings_cache()
    calls: list[dict] = []

    def fake_send(phone, template_params=None, **kwargs):  # noqa: ANN001
        calls.append({"phone": phone, "params": template_params, **kwargs})
        return {"success": True, "code": "OK", "biz_id": "1", "request_id": "r"}

    monkeypatch.setattr(sms, "send_sms", fake_send)
    notifications.send_code("sms", "13812341234", "888999", "reset_password")

    assert len(calls) == 1
    call = calls[0]
    assert call["phone"] == "13812341234"
    assert call["params"] == {"code": "888999"}
    assert call["template_code"] == "SMS_OTP_1"
    assert call["sign_name"] == "江淮涂装"
    settings = call["settings"]
    assert settings["mock"] is False and settings["mock_when_unconfigured"] is False
    assert settings["enabled"] is True


def test_send_code_sms_custom_param_key(
    monkeypatch: pytest.MonkeyPatch, sdk_ready: list[bool],
) -> None:
    _configure_sms(monkeypatch)
    monkeypatch.setenv("JAC_ALIBABA_OTP_PARAM_KEY", "otp")
    notify_settings.clear_settings_cache()
    calls: list[dict] = []

    def fake_send(phone, template_params=None, **kwargs):  # noqa: ANN001
        calls.append({"phone": phone, "params": template_params, **kwargs})
        return {"success": True, "code": "OK"}

    monkeypatch.setattr(sms, "send_sms", fake_send)
    notifications.send_code("sms", "13812341234", "888999", "otp")
    assert calls[0]["params"] == {"otp": "888999"}


def test_send_temp_password_sms_delegates_with_temp_template(
    monkeypatch: pytest.MonkeyPatch, sdk_ready: list[bool],
) -> None:
    _configure_sms(monkeypatch)
    calls: list[dict] = []

    def fake_send(phone, template_params=None, **kwargs):  # noqa: ANN001
        calls.append({"phone": phone, "params": template_params, **kwargs})
        return {"success": True, "code": "OK"}

    monkeypatch.setattr(sms, "send_sms", fake_send)
    notifications.send_temp_password(
        "sms", "13812341234", "Abc123!@#xyz98765", role="sysadmin", expires_in_hours=24,
    )

    assert len(calls) == 1
    call = calls[0]
    assert call["phone"] == "13812341234"
    assert call["params"] == {"password": "Abc123!@#xyz98765", "hours": "24"}
    assert call["template_code"] == "SMS_TEMP_1"
    assert call["sign_name"] == "江淮涂装"
    assert call["settings"]["mock"] is False


def test_sms_temp_password_over_length_raises_before_sending(
    monkeypatch: pytest.MonkeyPatch, sdk_ready: list[bool],
) -> None:
    _configure_sms(monkeypatch)
    calls: list[dict] = []
    monkeypatch.setattr(
        sms, "send_sms",
        lambda *a, **kw: calls.append({"args": a, "kwargs": kw}) or {"success": True},
    )
    too_long = "A1b2C3d4E5f6G7h8I9j0K1"  # 22 字符 > 阿里云模板变量 20 字符上限
    with pytest.raises(notifications.NotificationError, match="20"):
        notifications.send_temp_password(
            "sms", "13812341234", too_long, role="quality", expires_in_hours=24,
        )
    assert calls == [], "超长参数必须直接报错，不能截断后发出"


def test_sms_send_failure_raises_notification_error(
    monkeypatch: pytest.MonkeyPatch, sdk_ready: list[bool],
) -> None:
    _configure_sms(monkeypatch)
    monkeypatch.setattr(
        sms, "send_sms",
        lambda *a, **kw: {"success": False, "error": "isv.BUSINESS_LIMIT_CONTROL"},
    )
    with pytest.raises(notifications.NotificationError, match="短信发送失败"):
        notifications.send_code("sms", "13812341234", "123456", "otp")

    monkeypatch.setattr(sms, "send_sms", lambda *a, **kw: {"success": True, "mock": True})
    with pytest.raises(notifications.NotificationError, match="短信发送失败"):
        notifications.send_code("sms", "13812341234", "123456", "otp")


# ============================================================
# 脱敏
# ============================================================
def test_mask_destination_format_unchanged() -> None:
    assert notifications.mask_destination("email", "alice@example.com") == "al***@example.com"
    assert notifications.mask_destination("email", "@example.com") == "***@example.com"
    assert notifications.mask_destination("sms", "13812341234") == "138****34"
    assert notifications.mask_destination("sms", "12345") == "***"
    assert notifications.mask_destination("webhook", "https://example.com/hook") == "***"


# ============================================================
# 账号层：联系方式选择按用途取模板
# ============================================================
def test_contact_channel_passes_purpose(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import accounts  # noqa: PLC0415

    seen: list[str] = []
    monkeypatch.setattr(notifications, "email_configured", lambda: False)
    monkeypatch.setattr(
        notifications, "sms_configured",
        lambda purpose="otp": seen.append(purpose) or True,
    )
    user = {"email": "alice@example.com", "phone": "13812341234"}

    assert accounts._contact_channel(user) == ("sms", "13812341234")
    assert accounts._contact_channel(user, purpose="temp_password") == ("sms", "13812341234")
    assert seen == ["otp", "temp_password"]
