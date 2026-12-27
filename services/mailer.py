# -*- coding: utf-8 -*-
"""services.mailer —— SMTP 邮件发送适配（标准库 smtplib，零新增依赖）。

与 deepagent_plc ``tools/notify_service.py::_send_email`` 对齐并做了扩展：

* 支持纯文本 + 可选 HTML 正文（``multipart/alternative``）与附件；
* ``SMTP_SSL``（默认 465）或明文 + ``STARTTLS``（587）两条链路，均用系统
  默认 TLS 上下文校验服务端证书；
* 发件人显示名用 ``formataddr`` 编码（中文显示名不出现乱码）；
* 未配置（缺 SMTP 主机/发件人/密码）或强制 Mock 时降级为只写日志；
* 网络/认证异常一律包装成 ``{"success": False, "error": ...}``，不向上抛。

日志只记录脱敏收件人、主题与收件人数；正文与附件内容不入日志。
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any

from services.notify_common import mask_email, valid_email
from services.notify_settings import resolve_email_settings

logger = logging.getLogger("jac_s800.mailer")

__all__ = [
    "email_enabled",
    "email_configured",
    "send_email",
]


# ============================================================
# 状态
# ============================================================
def email_enabled(settings: dict[str, Any] | None = None) -> bool:
    """配置层面是否启用邮件（``channels.email.enabled``）。"""
    cfg = settings if settings is not None else resolve_email_settings()
    return bool(cfg.get("enabled"))


def email_configured(settings: dict[str, Any] | None = None) -> bool:
    """是否具备真实发送条件：SMTP 主机 + 合法发件人 + 口令。"""
    cfg = settings if settings is not None else resolve_email_settings()
    host = str(cfg.get("smtp_host") or "").strip()
    sender = str(cfg.get("sender") or "").strip()
    password = str(cfg.get("password") or "")
    return bool(host and sender and valid_email(sender) and password)


# ============================================================
# 内部工具
# ============================================================
def _as_address_list(value: Any) -> list[str]:
    """把 str / list 归一成去空白、去重保序的地址列表。"""
    if value is None:
        return []
    items = [value] if isinstance(value, str) else list(value)
    out: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _split_addresses(value: Any, field: str) -> tuple[list[str], str]:
    """校验并拆分地址列表；返回 ``(合法地址, 错误说明)``。"""
    items = _as_address_list(value)
    bad = [item for item in items if not valid_email(item)]
    if bad:
        shown = ", ".join(mask_email(v) for v in bad[:5])
        return [], f"{field} 邮箱格式不正确：{shown}"
    return items, ""


def _clean_header(value: Any, *, limit: int = 300) -> str:
    """单行头字段清洗：去掉 CR/LF 防头注入，并截断超长值。"""
    text = str(value or "")
    text = text.replace("\r", " ").replace("\n", " ").strip()
    return text[:limit] or "（无主题）"


def _masked(recipients: list[str]) -> list[str]:
    return [mask_email(v) for v in recipients]


def _mock_result(recipients: list[str], reason: str) -> dict[str, Any]:
    logger.info(
        "[mailer] Mock 邮件已记录 | to=%s count=%d reason=%s",
        _masked(recipients), len(recipients), reason,
    )
    return {
        "success": True,
        "mock": True,
        "recipients": len(recipients),
        "message": f"Mock 邮件已记录日志（收件人 {len(recipients)}，{reason}）",
    }


def _build_message(
    *,
    sender: str,
    sender_name: str,
    to: list[str],
    cc: list[str],
    subject: str,
    body: str,
    html: str | None,
    attachments: list[dict[str, Any]] | None,
) -> EmailMessage:
    """构造邮件：纯文本 + 可选 HTML + 可选附件。"""
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((sender_name, sender)) if sender_name else sender
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)

    msg.set_content(body or "", subtype="plain", charset="utf-8")
    if html:
        msg.add_alternative(html, subtype="html", charset="utf-8")

    for item in attachments or []:
        if not isinstance(item, dict):
            continue
        filename = str(item.get("filename") or "").strip()
        if not filename:
            continue
        content = item.get("content")
        if isinstance(content, str):
            payload = content.encode("utf-8")
        elif isinstance(content, (bytes, bytearray)):
            payload = bytes(content)
        else:
            continue
        mime = str(item.get("mime") or "application/octet-stream").strip().lower()
        maintype, _, subtype = mime.partition("/")
        msg.add_attachment(
            payload,
            maintype=maintype or "application",
            subtype=subtype or "octet-stream",
            filename=filename,
        )
    return msg


# ============================================================
# 发送
# ============================================================
def send_email(
    to: str | list[str] | tuple[str, ...],
    subject: str,
    body: str,
    *,
    html: str | None = None,
    cc: str | list[str] | None = None,
    bcc: str | list[str] | None = None,
    attachments: list[dict[str, Any]] | None = None,
    sender: str | None = None,
    sender_name: str | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """发送一封邮件（收件人支持单个地址或地址列表）。

    Args:
        to: 收件人（To）。
        subject: 主题（CR/LF 会被清洗）。
        body: 纯文本正文。
        html: 可选 HTML 正文（与纯文本组成 ``multipart/alternative``）。
        cc / bcc: 抄送 / 密送。
        attachments: ``[{"filename": "...", "content": bytes|str, "mime": "application/pdf"}]``。
        sender / sender_name: 覆盖配置里的发件人（如某类通知用独立发件箱）。
        settings: 直接传入的邮件配置（缺省 ``resolve_email_settings()``）。

    Returns:
        ``{"success": bool, ...}``：成功带 ``recipients``；Mock 带 ``mock=True``；
        失败带 ``error``（SMTP 异常永不向上抛）。
    """
    cfg = settings if settings is not None else resolve_email_settings()

    to_list, err = _split_addresses(to, "收件人")
    if err:
        return {"success": False, "error": err}
    if not to_list:
        return {"success": False, "error": "无收件人"}
    cc_list, err = _split_addresses(cc, "抄送")
    if err:
        return {"success": False, "error": err}
    bcc_list, err = _split_addresses(bcc, "密送")
    if err:
        return {"success": False, "error": err}

    sender_addr = str(sender or cfg.get("sender") or "").strip()
    if not valid_email(sender_addr):
        return {"success": False, "error": "发件人邮箱未配置或格式不正确"}
    display_name = str(sender_name if sender_name is not None else cfg.get("sender_name") or "").strip()

    all_recipients = list(dict.fromkeys([*to_list, *cc_list, *bcc_list]))
    enabled = bool(cfg.get("enabled"))
    configured = email_configured(cfg)

    if cfg.get("mock"):
        return _mock_result(all_recipients, "强制 Mock")
    if not enabled:
        if cfg.get("mock_when_unconfigured"):
            return _mock_result(all_recipients, "渠道未启用")
        return {"success": False, "error": "邮件渠道未启用（channels.email.enabled=false）"}
    if not configured:
        if cfg.get("mock_when_unconfigured"):
            return _mock_result(all_recipients, "未配置凭据")
        return {"success": False, "error": "邮件渠道未配置（缺 SMTP 主机/发件人/口令）"}

    host = str(cfg.get("smtp_host") or "").strip()
    port = int(cfg.get("smtp_port") or 465)
    timeout = int(cfg.get("timeout_seconds") or 10)
    username = str(cfg.get("username") or "").strip()
    password = str(cfg.get("password") or "")

    try:
        message = _build_message(
            sender=sender_addr,
            sender_name=display_name,
            to=to_list,
            cc=cc_list,
            subject=_clean_header(subject),
            body=body or "",
            html=html,
            attachments=attachments,
        )
        context = ssl.create_default_context()
        if cfg.get("use_ssl"):
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=context) as smtp:
                if username and password:
                    smtp.login(username, password)
                smtp.send_message(message, from_addr=sender_addr, to_addrs=all_recipients)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as smtp:
                smtp.ehlo()
                if cfg.get("use_starttls"):
                    smtp.starttls(context=context)
                    smtp.ehlo()
                if username and password:
                    smtp.login(username, password)
                smtp.send_message(message, from_addr=sender_addr, to_addrs=all_recipients)

        logger.info(
            "[mailer] 邮件发送成功 | to=%s count=%d subject=%s",
            _masked(all_recipients), len(all_recipients), _clean_header(subject, limit=80),
        )
        return {
            "success": True,
            "recipients": len(all_recipients),
            "message": f"邮件已发送至 {len(all_recipients)} 个收件人",
        }
    except Exception as exc:  # noqa: BLE001 - SMTP 失败统一转成失败结果
        logger.error(
            "[mailer] 邮件发送失败 | to=%s host=%s port=%s error=%s",
            _masked(all_recipients), host, port, exc,
        )
        return {"success": False, "error": str(exc)}
