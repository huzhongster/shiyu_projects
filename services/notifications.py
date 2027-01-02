# -*- coding: utf-8 -*-
"""services.notifications —— 账号类（验证码 / 临时密码）邮箱·短信发送适配器。

本模块是「账号安全类即时通知」的薄适配层，复用告警通知那套发送能力：

* 邮件 → ``services.mailer.send_email``（配置读 ``config/notify_config.json``
  的 ``channels.email`` + ``JAC_NOTIFY_*`` 覆盖，口令只来自
  ``JAC_NOTIFY_SMTP_PASSWORD``，别名 ``SMTP_PASSWORD``）；
* 短信 → ``services.sms.send_sms``（阿里云 Dysmsapi SDK，配置读
  ``config/sms_config.json`` + ``JAC_ALIBABA_*`` 覆盖；账号类模板取
  ``templates.otp`` / ``templates.temp_password``）。

旧的 ``JAC_SMTP_*`` 与 ``JAC_SMS_ENDPOINT|TOKEN|SENDER`` 环境变量已删除，不再读取。

与告警通道刻意保留的差异：
* **禁止 Mock 降级**：验证码 / 临时密码必须真实送达，未配置或发送失败一律抛
  ``NotificationError``，由调用方转成“通道未配置 / 503”；
* 只看渠道/服务自身开关（``channels.email.enabled`` / ``sms_config.enabled``），
  不受 ``notify_config.enabled`` 与 ``channels.sms.enabled``（告警开关）影响；
* 不走 ``notify_service`` 的级别路由与节流（验证码自带频控与一次性）。

日志只记录脱敏后的目的地址，不记录验证码、临时密码或完整联系方式。
"""
from __future__ import annotations

import importlib.util
import logging
from typing import Any

from services import mailer, sms
from services.notify_common import NotifyError
from services.notify_settings import (
    normalize_sms_purpose,
    resolve_account_sms_settings,
    resolve_email_settings,
)

logger = logging.getLogger("jac_s800.notifications")

#: 与 ``services.sms._MAX_PARAM_LEN`` 对齐：阿里云模板变量超长会被截断，
#: 临时密码一旦超长宁可直接报错，也不能把截断后的口令发给用户。
_MAX_SMS_PARAM_LEN = int(getattr(sms, "_MAX_PARAM_LEN", 20) or 20)

#: 阿里云 Dysmsapi 调用所需的三个 SDK 包（缺任一都不能真实发送）。
_ALIYUN_SMS_SDK_MODULES: tuple[str, ...] = (
    "alibabacloud_dysmsapi20170525",
    "alibabacloud_tea_openapi",
    "alibabacloud_tea_util",
)


class NotificationError(NotifyError):
    """账号类通知不可用 / 发送失败；``str(exc)`` 可直接展示给用户。"""


def _sdk_available() -> bool:
    """只探测阿里云短信 SDK 是否已安装（不建连、不发送）。"""
    try:
        return all(
            importlib.util.find_spec(mod) is not None
            for mod in _ALIYUN_SMS_SDK_MODULES
        )
    except Exception:  # noqa: BLE001 - 探测失败一律视作不可用
        return False


def email_configured() -> bool:
    """邮件通道是否可真实发送：``channels.email.enabled`` + SMTP 主机/发件人/口令。"""
    cfg = resolve_email_settings()
    return bool(cfg.get("enabled")) and mailer.email_configured(cfg)


def sms_configured(purpose: str = "otp") -> bool:
    """短信通道是否可真实发送（账号类）。

    需同时满足：``sms_config.enabled``（短信服务总开关）、签名 + 对应用途模板、
    凭据（AK/SK 或 CredentialClient）、阿里云 SDK 已安装。
    """
    key = normalize_sms_purpose(purpose)
    cfg = resolve_account_sms_settings(key)
    if not cfg.get("enabled"):
        return False
    if not sms.sms_configured(
        cfg,
        template_code=cfg.get("template_code"),
        sign_name=cfg.get("sign_name"),
    ):
        return False
    return _sdk_available()


def channel_available(channel: str, purpose: str = "otp") -> bool:
    """渠道是否可用于账号类通知（``email`` / ``sms``）。"""
    if channel == "email":
        return email_configured()
    if channel == "sms":
        return sms_configured(purpose)
    return False


def mask_destination(channel: str, destination: str) -> str:
    value = str(destination or "").strip()
    if channel == "email" and "@" in value:
        name, domain = value.split("@", 1)
        return (name[:2] + "***@" + domain) if name else "***@" + domain
    if channel == "sms":
        digits = "".join(ch for ch in value if ch.isdigit())
        return (digits[:3] + "****" + digits[-2:]) if len(digits) >= 7 else "***"
    return "***"


def _no_mock(settings: dict[str, Any]) -> dict[str, Any]:
    """账号类通知强制关闭 Mock/降级，并显式打开 enabled（可用性已由调用方判定）。"""
    return {**settings, "enabled": True, "mock": False, "mock_when_unconfigured": False}


def _send_email(destination: str, subject: str, body: str) -> None:
    cfg = resolve_email_settings()
    if not email_configured():
        raise NotificationError("邮件通道未配置", channel="email")
    result = mailer.send_email(destination, subject, body, settings=_no_mock(cfg))
    if result.get("success") and not result.get("mock"):
        return
    logger.warning(
        "[notify] 账号邮件发送失败 | destination=%s error=%s",
        mask_destination("email", destination), result.get("error") or "未知错误",
    )
    raise NotificationError("邮件发送失败，请检查通知邮件（SMTP）配置", channel="email")


def _send_sms(destination: str, purpose: str, params: dict[str, Any]) -> None:
    key = normalize_sms_purpose(purpose)
    cfg = resolve_account_sms_settings(key)
    if not sms_configured(key):
        raise NotificationError("短信通道未配置", channel="sms")
    for name, value in params.items():
        if len(str(value or "")) > _MAX_SMS_PARAM_LEN:
            logger.warning(
                "[notify] 账号短信模板变量超长 | destination=%s purpose=%s key=%s len=%d",
                mask_destination("sms", destination), key, name, len(str(value or "")),
            )
            raise NotificationError(
                f"短信模板变量 {name} 超过阿里云 {_MAX_SMS_PARAM_LEN} 字符上限，请改用邮件通道",
                channel="sms",
            )
    result = sms.send_sms(
        destination,
        params,
        template_code=cfg.get("template_code"),
        sign_name=cfg.get("sign_name"),
        settings=_no_mock(cfg),
    )
    if result.get("success") and not result.get("mock"):
        return
    logger.warning(
        "[notify] 账号短信发送失败 | destination=%s purpose=%s error=%s",
        mask_destination("sms", destination), key, result.get("error") or "未知错误",
    )
    raise NotificationError("短信发送失败，请检查通知短信（阿里云）配置", channel="sms")


def send_code(channel: str, destination: str, code: str, purpose: str) -> None:
    if channel == "email":
        if not email_configured():
            raise NotificationError("邮件通道未配置", channel="email")
        subject = "JAC 涂装质量平台验证码"
        body = f"您的验证码是：{code}，10 分钟内有效。请勿向他人泄露。"
        _send_email(destination, subject, body)
    elif channel == "sms":
        if not sms_configured("otp"):
            raise NotificationError("短信通道未配置", channel="sms")
        cfg = resolve_account_sms_settings("otp")
        param_key = str(cfg.get("template_param_key") or "code").strip() or "code"
        _send_sms(destination, "otp", {param_key: str(code)})
    else:
        raise NotificationError("不支持的通知渠道")
    logger.info("[notify] 验证码已发送 | channel=%s destination=%s purpose=%s",
                channel, mask_destination(channel, destination), purpose)


def send_temp_password(channel: str, destination: str, temp_password: str,
                       *, role: str, expires_in_hours: int) -> None:
    if channel == "email":
        if not email_configured():
            raise NotificationError("邮件通道未配置", channel="email")
        _send_email(
            destination, "JAC 涂装质量平台临时密码",
            f"您的新临时密码为：{temp_password}\n"
            f"该密码仅在 {expires_in_hours} 小时内有效，首次登录必须修改。",
        )
    elif channel == "sms":
        if not sms_configured("temp_password"):
            raise NotificationError("短信通道未配置", channel="sms")
        cfg = resolve_account_sms_settings("temp_password")
        param_key = str(cfg.get("template_param_key") or "password").strip() or "password"
        hours_key = str(cfg.get("hours_param_key") or "hours").strip() or "hours"
        _send_sms(destination, "temp_password", {
            param_key: str(temp_password),
            hours_key: str(expires_in_hours),
        })
    else:
        raise NotificationError("不支持的通知渠道")
    logger.info("[notify] 临时密码已发送 | channel=%s destination=%s role=%s",
                channel, mask_destination(channel, destination), role)
