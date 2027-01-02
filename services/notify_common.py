# -*- coding: utf-8 -*-
"""services.notify_common —— 通知模块（短信 / 邮件 / Webhook）共用工具。

集中放置三件容易各写一套的东西：

* **错误类型** ``NotifyError``：channels 适配层只抛它，路由层统一映射成
  ``50303 NOTIFY_UNAVAILABLE``；
* **校验** ``valid_phone`` / ``valid_email``：手机号按大陆 11 位规则，邮箱
  用宽松正则（阿里云/QQ 邮箱的 `+` 别名与子域名都要过）；
* **脱敏** ``mask_phone`` / ``mask_email`` / ``mask_secret``：日志与状态接口
  只允许出现脱敏值，验证码/密码/正文永不入日志。

环境变量读取一律走 ``env_bool`` / ``env_int`` / ``env_str``。注意「假值陷阱」：
``cfg.get(k) or DEFAULT`` 会把调用方刻意传的 ``0`` / ``False`` 当缺省，
所以这里用 ``raw is None`` 判断缺省，而不是真值判断。
"""
from __future__ import annotations

import os
import re
from typing import Any

__all__ = [
    "NotifyError",
    "VALID_LEVELS",
    "VALID_CHANNELS",
    "PHONE_RE",
    "EMAIL_RE",
    "valid_phone",
    "valid_email",
    "mask_phone",
    "mask_email",
    "mask_secret",
    "mask_emails",
    "mask_phones",
    "env_str",
    "env_bool",
    "env_int",
    "as_bool",
    "as_int",
]

#: 与 deepagent_plc ``tools/notify_service.py`` 对齐的告警级别（小写）。
VALID_LEVELS: tuple[str, ...] = ("warning", "major", "severe", "critical")

#: 已知通知渠道（顺序即默认渲染顺序）。
VALID_CHANNELS: tuple[str, ...] = ("email", "sms", "webhook")

PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+$")


class NotifyError(RuntimeError):
    """通知渠道不可用 / 配置缺失 / 发送失败的统一异常。

    携带 ``channel``（email / sms / webhook）与 ``detail``，路由层据此拼
    ``ApiError`` 的 ``detail``；``str(exc)`` 是给最终用户看的一句话。
    """

    def __init__(
        self,
        message: str,
        *,
        channel: str = "",
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.channel = channel
        self.detail = dict(detail or {})


# ============================================================
# 校验
# ============================================================
def valid_phone(value: Any) -> bool:
    """大陆手机号：11 位、1 开头、第二位 3-9。"""
    return bool(PHONE_RE.match(str(value or "").strip()))


def valid_email(value: Any) -> bool:
    """宽松邮箱校验（不做 DNS 查询，也不拒绝 ``+`` 别名）。"""
    text = str(value or "").strip()
    if not text or len(text) > 254 or ".." in text:
        return False
    return bool(EMAIL_RE.match(text))


# ============================================================
# 脱敏
# ============================================================
def mask_phone(value: Any) -> str:
    """``13812341234`` → ``138****1234``；过短的原样返回。"""
    text = str(value or "").strip()
    if len(text) <= 7:
        return text
    return f"{text[:3]}****{text[-4:]}"


def mask_email(value: Any) -> str:
    """``alice@example.com`` → ``al***@example.com``。"""
    text = str(value or "").strip()
    if "@" not in text:
        return mask_secret(text)
    local, _, domain = text.partition("@")
    if len(local) <= 1:
        return f"*@{domain}"
    return f"{local[:2]}***@{domain}" if len(local) > 2 else f"{local[0]}***@{domain}"


def mask_secret(value: Any, *, keep: int = 4) -> str:
    """任意密钥/口令：只保留首尾 ``keep`` 位，其余用 ``***``。"""
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= keep * 2:
        return "***"
    return f"{text[:keep]}***{text[-keep:]}"


def mask_phones(values: Any) -> list[str]:
    return [mask_phone(v) for v in (values or [])]


def mask_emails(values: Any) -> list[str]:
    return [mask_email(v) for v in (values or [])]


# ============================================================
# 环境变量读取
# ============================================================
def env_str(*names: str, default: str = "") -> str:
    """按顺序取第一个非空环境变量；都缺失返回 ``default``。"""
    for name in names:
        raw = os.environ.get(name)
        if raw is not None and raw.strip() != "":
            return raw.strip()
    return default


def env_bool(name: str, default: bool = False) -> bool:
    """读布尔型环境变量；未设置返回 ``default``（``0/false/no/off`` 为假）。"""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


def env_int(name: str, default: int) -> int:
    """读整数型环境变量；未设置或非法返回 ``default``。"""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def as_bool(value: Any, default: bool = False) -> bool:
    """把 JSON 布尔 / 字符串 / 数字统一成 bool（``None`` → ``default``）。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text == "":
        return default
    return text not in ("0", "false", "no", "off")


def as_int(value: Any, default: int, *, minimum: int | None = None,
           maximum: int | None = None) -> int:
    """把任意值转 int 并做区间钳制；无法解析返回 ``default``（同样受钳制）。"""
    try:
        number = default if value is None or value == "" else int(value)
    except (TypeError, ValueError):
        number = default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number
