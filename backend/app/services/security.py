"""安全原语：口令哈希与 JWT 签发/校验。

口令哈希直接使用 bcrypt 库，不经 passlib —— passlib 1.7.4 读取
bcrypt.__about__.__version__ 的方式与 bcrypt >= 4.1 不兼容，会打印
无害但干扰日志的告警。这里显式调用 bcrypt，行为等价且更可控。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
from jose import JWTError, jwt

from app.core.config import get_settings
from app.i18n import tmsg
from app.core.errors import UnauthorizedError

ALGORITHM = "HS256"
_TOKEN_TYPE_ACCESS = "access"
_TOKEN_TYPE_REFRESH = "refresh"
_BCRYPT_MAX_BYTES = 72


# ---------------------------------------------------------------- 口令
def hash_password(raw: str) -> str:
    if not raw or len(raw) < 8:
        raise ValueError("口令长度至少 8 位")
    settings = get_settings()
    material = raw.encode("utf-8")[:_BCRYPT_MAX_BYTES]
    salt = bcrypt.gensalt(rounds=settings.bcrypt_rounds)
    return bcrypt.hashpw(material, salt).decode("utf-8")


def verify_password(raw: str, hashed: str) -> bool:
    if not raw or not hashed:
        return False
    try:
        material = raw.encode("utf-8")[:_BCRYPT_MAX_BYTES]
        return bcrypt.checkpw(material, hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------- 令牌
def _encode(payload: dict[str, Any], ttl: timedelta) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    body = {
        **payload,
        "iat": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
        "jti": secrets.token_urlsafe(16),
    }
    return jwt.encode(body, settings.resolved_secret_key(), algorithm=ALGORITHM)


def create_access_token(*, user_id: int, username: str, role_code: str) -> str:
    settings = get_settings()
    return _encode(
        {
            "sub": str(user_id),
            "username": username,
            "role": role_code,
            "type": _TOKEN_TYPE_ACCESS,
        },
        timedelta(minutes=settings.access_token_ttl_minutes),
    )


def create_refresh_token(*, user_id: int, username: str, role_code: str) -> tuple[str, datetime]:
    settings = get_settings()
    ttl = timedelta(days=settings.refresh_token_ttl_days)
    token = _encode(
        {
            "sub": str(user_id),
            "username": username,
            "role": role_code,
            "type": _TOKEN_TYPE_REFRESH,
        },
        ttl,
    )
    return token, datetime.now(timezone.utc) + ttl


def decode_token(token: str, *, expected_type: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.resolved_secret_key(), algorithms=[ALGORITHM])
    except JWTError as exc:
        raise UnauthorizedError(tmsg("error.auth.tokenInvalid")) from exc
    if payload.get("type") != expected_type:
        raise UnauthorizedError(tmsg("error.auth.tokenType"))
    return payload


def token_fingerprint(token: str) -> str:
    """刷新令牌只存指纹，不存明文。"""
    settings = get_settings()
    return hmac.new(
        settings.resolved_secret_key().encode(),
        token.encode(),
        hashlib.sha256,
    ).hexdigest()
