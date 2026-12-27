# -*- coding: utf-8 -*-
"""Cookie 写入/清除助手。

HTTPS 会话继续使用 ``__Host-`` 前缀 + ``Secure``；HTTP 明文访问使用独立的
非 ``__Host-`` 前缀、非 Secure Cookie，二者名称隔离，避免浏览器丢弃 Cookie。
"""
from __future__ import annotations

from typing import Any

from services.auth_settings import (
    COOKIE_REMEMBER,
    COOKIE_REMEMBER_HTTP,
    COOKIE_SESSION,
    COOKIE_SESSION_HTTP,
    get_config,
)


def _is_https(scheme: str | None) -> bool:
    return str(scheme or "https").strip().lower() != "http"


def session_cookie_name(scheme: str | None = "https") -> str:
    return COOKIE_SESSION if _is_https(scheme) else COOKIE_SESSION_HTTP


def remember_cookie_name(scheme: str | None = "https") -> str:
    return COOKIE_REMEMBER if _is_https(scheme) else COOKIE_REMEMBER_HTTP


def set_session_cookie(response: Any, token: str, scheme: str = "https") -> None:
    if not token:
        return
    secure = _is_https(scheme)
    # 会话 Cookie 不设 Max-Age：浏览器关闭即清，实际生命周期由服务端判定。
    response.set_cookie(
        key=session_cookie_name(scheme), value=token, max_age=None, path="/",
        secure=secure, httponly=True, samesite="strict",
    )


def set_remember_cookie(response: Any, token: str, scheme: str = "https") -> None:
    if not token:
        return
    response.set_cookie(
        key=remember_cookie_name(scheme), value=token,
        max_age=int(get_config()["remember_ttl_seconds"]),
        path="/", secure=_is_https(scheme), httponly=True, samesite="strict",
    )


def clear_session_cookie(response: Any, scheme: str = "https") -> None:
    response.delete_cookie(
        key=session_cookie_name(scheme), path="/", secure=_is_https(scheme),
        httponly=True, samesite="strict",
    )


def clear_auth_cookies(response: Any) -> None:
    # 同时清理 HTTPS / HTTP 两套名称，避免切换协议或退出后残留旧 Cookie。
    for name, secure in (
        (COOKIE_SESSION, True),
        (COOKIE_REMEMBER, True),
        (COOKIE_SESSION_HTTP, False),
        (COOKIE_REMEMBER_HTTP, False),
    ):
        response.delete_cookie(
            key=name, path="/", secure=secure, httponly=True, samesite="strict",
        )
