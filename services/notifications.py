# -*- coding: utf-8 -*-
"""services.notifications —— 邮箱/短信验证码与临时密码发送适配器。

发送配置只从环境变量读取；日志只记录脱敏后的目的地址，不记录验证码、临时
密码或完整联系方式。未配置对应通道时明确抛错，由业务接口返回“通道未配置”。
"""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage
from typing import Any

import httpx

logger = logging.getLogger("jac_s800.notifications")


class NotificationError(RuntimeError):
    pass


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def email_configured() -> bool:
    return bool(_env("JAC_SMTP_HOST") and _env("JAC_SMTP_FROM"))


def sms_configured() -> bool:
    return bool(_env("JAC_SMS_ENDPOINT"))


def channel_available(channel: str) -> bool:
    return email_configured() if channel == "email" else sms_configured()


def mask_destination(channel: str, destination: str) -> str:
    value = str(destination or "").strip()
    if channel == "email" and "@" in value:
        name, domain = value.split("@", 1)
        return (name[:2] + "***@" + domain) if name else "***@" + domain
    if channel == "sms":
        digits = "".join(ch for ch in value if ch.isdigit())
        return (digits[:3] + "****" + digits[-2:]) if len(digits) >= 7 else "***"
    return "***"


def _send_email(destination: str, subject: str, body: str) -> None:
    host = _env("JAC_SMTP_HOST")
    port = int(_env("JAC_SMTP_PORT", "587") or 587)
    user = _env("JAC_SMTP_USER")
    password = _env("JAC_SMTP_PASSWORD")
    sender = _env("JAC_SMTP_FROM")
    use_ssl = _env("JAC_SMTP_SSL", "0") in ("1", "true", "yes")
    starttls = _env("JAC_SMTP_STARTTLS", "1") not in ("0", "false", "no")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = destination
    msg.set_content(body)
    try:
        if use_ssl:
            server = smtplib.SMTP_SSL(host, port, timeout=15)
        else:
            server = smtplib.SMTP(host, port, timeout=15)
        with server:
            if starttls and not use_ssl:
                server.starttls()
            if user:
                server.login(user, password)
            server.send_message(msg)
    except Exception as exc:  # noqa: BLE001
        raise NotificationError("邮件发送失败，请检查 SMTP 配置") from exc


def _send_sms(destination: str, content: str) -> None:
    endpoint = _env("JAC_SMS_ENDPOINT")
    token = _env("JAC_SMS_TOKEN")
    sender = _env("JAC_SMS_SENDER")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload: dict[str, Any] = {"phone": destination, "content": content}
    if sender:
        payload["sender"] = sender
    try:
        resp = httpx.post(endpoint, json=payload, headers=headers, timeout=15)
        resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise NotificationError("短信发送失败，请检查短信网关配置") from exc


def send_code(channel: str, destination: str, code: str, purpose: str) -> None:
    if channel == "email":
        if not email_configured():
            raise NotificationError("邮件通道未配置")
        subject = "JAC 涂装质量平台验证码"
        body = f"您的验证码是：{code}，10 分钟内有效。请勿向他人泄露。"
        _send_email(destination, subject, body)
    elif channel == "sms":
        if not sms_configured():
            raise NotificationError("短信通道未配置")
        _send_sms(destination, f"JAC涂装质量平台验证码：{code}，10分钟内有效。")
    else:
        raise NotificationError("不支持的通知渠道")
    logger.info("[notify] 验证码已发送 | channel=%s destination=%s purpose=%s",
                channel, mask_destination(channel, destination), purpose)


def send_temp_password(channel: str, destination: str, temp_password: str,
                       *, role: str, expires_in_hours: int) -> None:
    if channel == "email":
        if not email_configured():
            raise NotificationError("邮件通道未配置")
        _send_email(
            destination, "JAC 涂装质量平台临时密码",
            f"您的新临时密码为：{temp_password}\n"
            f"该密码仅在 {expires_in_hours} 小时内有效，首次登录必须修改。",
        )
    elif channel == "sms":
        if not sms_configured():
            raise NotificationError("短信通道未配置")
        _send_sms(
            destination,
            f"JAC涂装质量平台临时密码：{temp_password}，{expires_in_hours}小时内有效，首次登录必须修改。",
        )
    else:
        raise NotificationError("不支持的通知渠道")
    logger.info("[notify] 临时密码已发送 | channel=%s destination=%s role=%s",
                channel, mask_destination(channel, destination), role)
