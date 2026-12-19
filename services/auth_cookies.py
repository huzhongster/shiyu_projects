# -*- coding: utf-8 -*-
"""Cookie 写入/清除助手。所有认证 Cookie 都固定使用 ``__Host-`` 安全属性。"""
from __future__ import annotations

from typing import Any

from services.auth_settings import COOKIE_REMEMBER, COOKIE_SESSION, get_config


def set_session_cookie(response: Any, token: str) -> None:
    if not token:
        return
    # 会话 Cookie 不设 Max-Age：浏览器关闭即清，实际生命周期由服务端判定。
    response.set_cookie(
        key=COOKIE_SESSION, value=token, max_age=None, path="/",
        secure=True, httponly=True, samesite="strict",
    )


def set_remember_cookie(response: Any, token: str) -> None:
    if not token:
        return
    response.set_cookie(
        key=COOKIE_REMEMBER, value=token,
        max_age=int(get_config()["remember_ttl_seconds"]),
        path="/", secure=True, httponly=True, samesite="strict",
    )


def clear_session_cookie(response: Any) -> None:
    response.delete_cookie(
        key=COOKIE_SESSION, path="/", secure=True, httponly=True, samesite="strict",
    )


def clear_auth_cookies(response: Any) -> None:
    for name in (COOKIE_SESSION, COOKIE_REMEMBER):
        response.delete_cookie(
            key=name, path="/", secure=True, httponly=True, samesite="strict",
        )
