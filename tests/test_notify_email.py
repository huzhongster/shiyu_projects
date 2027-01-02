# -*- coding: utf-8 -*-
"""tests/test_notify_email.py —— SMTP 邮件适配（纯离线，假 SMTP 客户端）。

覆盖：未配置/未启用降级 Mock、SSL 与 STARTTLS 两条链路、登录、抄送/密送、
HTML 正文、附件、异常转失败结果、收件人校验。
"""
from __future__ import annotations

import smtplib
from typing import Any

import pytest

from services import mailer


def _settings(**over: Any) -> dict[str, Any]:
    base = {
        "enabled": True,
        "smtp_host": "smtp.example.com",
        "smtp_port": 465,
        "use_ssl": True,
        "use_starttls": False,
        "sender": "alerts@example.com",
        "sender_name": "江淮涂装质量平台",
        "username": "alerts@example.com",
        "password": "smtp-secret",
        "timeout_seconds": 5,
        "mock": False,
        "mock_when_unconfigured": True,
    }
    base.update(over)
    return base


class _FakeSMTP:
    """记录构造参数与调用序列的假 SMTP 客户端。"""

    instances: list["_FakeSMTP"] = []
    fail_on_send: Exception | None = None
    fail_on_login: Exception | None = None

    def __init__(self, host: str, port: int, timeout: float | None = None,
                 context: Any = None, **_kw: Any) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context = context
        self.ehlo_calls = 0
        self.starttls_used = False
        self.login_args: tuple[str, str] | None = None
        self.sent: tuple[Any, str | None, list[str] | None] | None = None
        self.closed = False
        _FakeSMTP.instances.append(self)

    def __enter__(self) -> "_FakeSMTP":
        return self

    def __exit__(self, *args: Any) -> bool:
        self.closed = True
        return False

    def ehlo(self) -> None:
        self.ehlo_calls += 1

    def starttls(self, context: Any = None) -> None:
        self.starttls_used = True
        self.context = context

    def login(self, username: str, password: str) -> None:
        if _FakeSMTP.fail_on_login is not None:
            raise _FakeSMTP.fail_on_login
        self.login_args = (username, password)

    def send_message(self, message: Any, from_addr: str | None = None,
                     to_addrs: list[str] | None = None) -> None:
        if _FakeSMTP.fail_on_send is not None:
            raise _FakeSMTP.fail_on_send
        self.sent = (message, from_addr, to_addrs)


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch):
    _FakeSMTP.instances = []
    _FakeSMTP.fail_on_send = None
    _FakeSMTP.fail_on_login = None
    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    yield _FakeSMTP


# ============================================================
# 状态判断
# ============================================================
def test_email_configured_requires_host_sender_password() -> None:
    assert mailer.email_configured(_settings()) is True
    assert mailer.email_configured(_settings(smtp_host="")) is False
    assert mailer.email_configured(_settings(sender="bad")) is False
    assert mailer.email_configured(_settings(password="")) is False


def test_email_enabled_flag() -> None:
    assert mailer.email_enabled(_settings(enabled=True)) is True
    assert mailer.email_enabled(_settings(enabled=False)) is False


# ============================================================
# Mock / 失败分支
# ============================================================
def test_unconfigured_falls_back_to_mock(fake_smtp) -> None:
    result = mailer.send_email(
        "ops@example.com", "主题", "正文",
        settings=_settings(smtp_host="", password=""),
    )
    assert result["success"] is True
    assert result["mock"] is True
    assert result["recipients"] == 1
    assert fake_smtp.instances == [], "Mock 不应真的建 SMTP 连接"


def test_disabled_without_mock_is_failure(fake_smtp) -> None:
    result = mailer.send_email(
        "ops@example.com", "主题", "正文",
        settings=_settings(enabled=False, mock_when_unconfigured=False),
    )
    assert result["success"] is False
    assert "未启用" in result["error"]
    assert fake_smtp.instances == []


def test_forced_mock_overrides_configured(fake_smtp) -> None:
    result = mailer.send_email("ops@example.com", "主题", "正文", settings=_settings(mock=True))
    assert result["success"] is True and result["mock"] is True
    assert fake_smtp.instances == []


def test_invalid_recipient_returns_error() -> None:
    result = mailer.send_email("not-an-email", "主题", "正文", settings=_settings())
    assert result["success"] is False
    assert "格式不正确" in result["error"]


def test_no_recipient_returns_error() -> None:
    result = mailer.send_email([], "主题", "正文", settings=_settings())
    assert result["success"] is False
    assert "无收件人" in result["error"]


def test_invalid_sender_returns_error() -> None:
    result = mailer.send_email(
        "ops@example.com", "主题", "正文", settings=_settings(sender="nope"),
    )
    assert result["success"] is False
    assert "发件人" in result["error"]


# ============================================================
# SSL 链路
# ============================================================
def test_send_via_ssl_with_login_and_headers(fake_smtp) -> None:
    result = mailer.send_email(
        ["ops@example.com", "oncall@example.com"], "停线告警", "产线 L1 停机 63s",
        cc="lead@example.com", bcc=["audit@example.com"],
        settings=_settings(),
    )
    assert result["success"] is True
    assert result["recipients"] == 4, "to + cc + bcc 去重后共 4 个"

    smtp = fake_smtp.instances[0]
    assert (smtp.host, smtp.port, smtp.timeout) == ("smtp.example.com", 465, 5)
    assert smtp.context is not None, "SSL 必须带 TLS 上下文"
    assert smtp.login_args == ("alerts@example.com", "smtp-secret")
    assert smtp.starttls_used is False

    message, from_addr, to_addrs = smtp.sent
    assert from_addr == "alerts@example.com"
    assert set(to_addrs) == {"ops@example.com", "oncall@example.com",
                             "lead@example.com", "audit@example.com"}
    assert message["Subject"] == "停线告警"
    assert message["To"] == "ops@example.com, oncall@example.com"
    assert message["Cc"] == "lead@example.com"
    assert "江淮涂装质量平台" in message["From"], "中文显示名要编码后保留"


def test_send_via_starttls_without_ssl(fake_smtp) -> None:
    result = mailer.send_email(
        "ops@example.com", "主题", "正文",
        settings=_settings(use_ssl=False, use_starttls=True, smtp_port=587),
    )
    assert result["success"] is True
    smtp = fake_smtp.instances[0]
    assert (smtp.host, smtp.port) == ("smtp.example.com", 587)
    assert smtp.starttls_used is True
    assert smtp.ehlo_calls >= 2, "STARTTLS 前后都要 EHLO"


def test_login_skipped_when_no_username(fake_smtp) -> None:
    result = mailer.send_email(
        "ops@example.com", "主题", "正文",
        settings=_settings(username="", sender="relay@example.com"),
    )
    assert result["success"] is True
    assert fake_smtp.instances[0].login_args is None


# ============================================================
# HTML 与附件
# ============================================================
def test_html_and_attachment_are_attached(fake_smtp) -> None:
    result = mailer.send_email(
        "ops@example.com", "日报", "纯文本正文",
        html="<h1>日报</h1><p>内容</p>",
        attachments=[{"filename": "report.pdf", "content": b"%PDF-1.4 fake",
                      "mime": "application/pdf"}],
        settings=_settings(),
    )
    assert result["success"] is True
    message = fake_smtp.instances[0].sent[0]
    html_body = message.get_body(preferencelist=("html",))
    assert html_body is not None, "HTML 应作为 alternative 分支"
    assert "<h1>日报</h1>" in html_body.get_content()
    plain_body = message.get_body(preferencelist=("plain",))
    assert plain_body is not None and "纯文本正文" in plain_body.get_content()
    attachments = list(message.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_filename() == "report.pdf"
    assert attachments[0].get_content_type() == "application/pdf"


def test_subject_crlf_is_sanitized(fake_smtp) -> None:
    result = mailer.send_email(
        "ops@example.com", "正常主题\r\nBcc: evil@example.com", "正文",
        settings=_settings(),
    )
    assert result["success"] is True
    message = fake_smtp.instances[0].sent[0]
    assert "\n" not in message["Subject"]
    assert "Bcc" not in (message["Bcc"] if message["Bcc"] else "")


# ============================================================
# 异常
# ============================================================
def test_smtp_exception_returns_failure(fake_smtp) -> None:
    fake_smtp.fail_on_send = smtplib.SMTPException("connection refused")
    result = mailer.send_email("ops@example.com", "主题", "正文", settings=_settings())
    assert result["success"] is False
    assert "connection refused" in result["error"]


def test_login_exception_returns_failure(fake_smtp) -> None:
    fake_smtp.fail_on_login = smtplib.SMTPAuthenticationError(535, b"bad credentials")
    result = mailer.send_email("ops@example.com", "主题", "正文", settings=_settings())
    assert result["success"] is False
    assert result["error"]
