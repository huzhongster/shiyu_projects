"""密码哈希与 JWT 令牌。

- 密码：bcrypt 加盐哈希，从不存明文，也从不回传。
- 访问令牌：短时效（默认 15 分钟）JWT，前端只放内存。
- 刷新令牌：随机不透明串，只把 SHA-256 摘要入库，支持服务端撤销与轮换。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt

from app.core.config import settings
from app.core.errors import InvalidTokenError, TokenExpiredError

_BCRYPT_ROUNDS = 12
ACCESS_TOKEN_TYPE = "access"


# ── 密码 ────────────────────────────────────────────────────────────────
def hash_password(plain: str) -> str:
    if not plain:
        raise ValueError("密码不能为空")
    raw = plain.encode("utf-8")
    if len(raw) > 72:
        # bcrypt 只取前 72 字节，提前拒绝避免"看似成功实则截断"
        raise ValueError("密码过长（bcrypt 上限 72 字节）")
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    if not plain or not hashed:
        return False
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


# ── 访问令牌 ─────────────────────────────────────────────────────────────
def create_access_token(
    *, user_id: int, email: str, role: str, ttl_minutes: int | None = None
) -> tuple[str, int]:
    """返回 (token, expires_in_seconds)。"""
    ttl = ttl_minutes if ttl_minutes is not None else settings.access_token_ttl_minutes
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=ttl)

    payload: dict[str, Any] = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "type": ACCESS_TOKEN_TYPE,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, ttl * 60


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub", "type"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError() from exc
    except jwt.PyJWTError as exc:
        raise InvalidTokenError() from exc

    if payload.get("type") != ACCESS_TOKEN_TYPE:
        raise InvalidTokenError("令牌类型不正确")
    return payload


# ── 刷新令牌 ─────────────────────────────────────────────────────────────
def generate_refresh_token() -> tuple[str, str]:
    """返回 (明文, sha256 摘要)。明文只出现在响应里，库里只存摘要。"""
    raw = secrets.token_urlsafe(48)
    return raw, hash_refresh_token(raw)


def hash_refresh_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a, b)
