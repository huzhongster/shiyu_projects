# -*- coding: utf-8 -*-
"""用例共用的小工具。"""
from __future__ import annotations

from typing import Any

from ..context import CaseContext
from ..errors import Blocked
from ..http import Response


def envelope_ok(ctx: CaseContext, resp: Response, name: str, *, severity: int = 3) -> bool:
    ok = ctx.check(
        name,
        resp.status == 200 and resp.code == 0 and isinstance(resp.envelope, dict),
        expected="HTTP 200 且 code=0 的 JSON 包络",
        actual=f"HTTP {resp.status}，code={resp.code}",
        severity=severity,
    )
    if ok:
        meta = (resp.envelope or {}).get("meta")
        ctx.check(
            f"{name}：响应元信息",
            isinstance(meta, dict) and bool(meta.get("trace_id")),
            expected="meta 含 trace_id",
            actual="缺失" if not isinstance(meta, dict) or not meta.get("trace_id") else "存在",
            severity=3,
        )
    return ok


def error_shape(ctx: CaseContext, resp: Response, name: str, *, http: int, code: int, severity: int = 3) -> bool:
    env = resp.envelope or {}
    err = env.get("error")
    return ctx.check(
        name,
        resp.status == http and env.get("code") == code and isinstance(err, dict)
        and env.get("data") is None,
        expected=f"HTTP {http}，code={code}，error 对象，data=null",
        actual=f"HTTP {resp.status}，code={env.get('code')}，error={'有' if isinstance(err, dict) else '无'}",
        severity=severity,
    )


def verified_user(ctx: CaseContext, role: str, token: str) -> dict[str, Any]:
    resp = ctx.http.request("GET", "/api/v1/auth/me", token=token)
    if resp.status == 401 or not resp.success:
        raise Blocked(f"角色 {role} 的 Token 无法通过 /auth/me（HTTP {resp.status}）")
    user = ctx.data_dict(resp).get("user")
    if not isinstance(user, dict):
        raise Blocked("认证接口未返回 user 信息")
    return user


_SECRET_FIELD_NAMES = {
    "password", "password_hash", "passwordhash", "pwd", "token", "token_hash",
    "tokenhash", "secret", "salt", "session_token", "sessiontoken",
}


def has_secret_fields(value: Any) -> list[str]:
    bad: list[str] = []
    if isinstance(value, dict):
        for key, val in value.items():
            low = str(key).lower()
            if low in _SECRET_FIELD_NAMES:
                bad.append(str(key))
            bad.extend(has_secret_fields(val))
    elif isinstance(value, list):
        for item in value:
            bad.extend(has_secret_fields(item))
    return sorted(set(bad))


def walk_dicts(value: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(value, dict):
        out.append(value)
        for v in value.values():
            out.extend(walk_dicts(v))
    elif isinstance(value, list):
        for v in value:
            out.extend(walk_dicts(v))
    return out


def as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
