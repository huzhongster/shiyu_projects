"""密码哈希与 JWT 编解码（对应 ``docs/00`` §十）。"""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets
from typing import Any

import bcrypt
import jwt

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

JWT_ALGORITHM = settings.jwt_algorithm


# --------------------------------------------------------------------------- 密码
def hash_password(password: str) -> str:
    rounds = max(4, min(settings.bcrypt_rounds, 16))
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=rounds)).decode()


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def check_password_strength(password: str) -> None:
    """8–20 位且同时包含字母与数字。"""
    if not 8 <= len(password) <= 20:
        raise AppError(ErrorCode.VALIDATION, "密码长度需为 8–20 位")
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        raise AppError(ErrorCode.VALIDATION, "密码需同时包含字母与数字")


def phone_masked(phone: str | None) -> str | None:
    if not phone or len(phone) < 7:
        return phone
    return f"{phone[:3]}****{phone[-4:]}"


# --------------------------------------------------------------------------- JWT
def create_token(
    *,
    user_id: int,
    tenant_id: int,
    role_ids: list[int],
    scope: str = "WEB",
    token_type: str = "access",
    ttl_seconds: int | None = None,
    extra: dict[str, Any] | None = None,
) -> tuple[str, str, int]:
    """返回 ``(token, jti, expires_in)``。"""
    now = dt.datetime.now(dt.timezone.utc)
    ttl = ttl_seconds if ttl_seconds is not None else (
        settings.access_token_ttl_seconds if token_type == "access" else settings.refresh_token_ttl_seconds
    )
    jti = secrets.token_hex(16)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "tid": tenant_id,
        "rid": list(role_ids),
        "scope": scope,
        "type": token_type,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int((now + dt.timedelta(seconds=ttl)).timestamp()),
    }
    if extra:
        payload.update(extra)
    token = jwt.encode(payload, settings.jwt_secret, algorithm=JWT_ALGORITHM)
    return token, jti, ttl


def decode_token(token: str, *, expected_type: str | None = None) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise AppError(ErrorCode.TOKEN_EXPIRED) from exc
    except jwt.PyJWTError as exc:
        raise AppError(ErrorCode.TOKEN_INVALID) from exc
    if expected_type and payload.get("type") != expected_type:
        raise AppError(ErrorCode.TOKEN_INVALID)
    return payload


# --------------------------------------------------------------------------- 二维码
def qr_checksum(raw: str, *, length: int = 6) -> str:
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()
    return digest[:length].upper()


def build_qr_payload(kind: str, tenant_code: str, code: str) -> str:
    """``WO:{tenantCode}:{woNo}:{checksum}`` / ``EMP:{tenantCode}:{employeeNo}:{checksum}``。"""
    raw = f"{kind}:{tenant_code}:{code}"
    return f"{raw}:{qr_checksum(raw)}"


def parse_qr_payload(payload: str) -> tuple[str, str, str]:
    parts = (payload or "").split(":")
    if len(parts) != 4:
        raise AppError(ErrorCode.BATCH_DUPLICATED, "二维码无效，请重新打印")
    kind, tenant_code, code, checksum = parts
    if qr_checksum(f"{kind}:{tenant_code}:{code}") != checksum:
        raise AppError(ErrorCode.BATCH_DUPLICATED, "二维码无效，请重新打印")
    if kind not in {"WO", "EMP"}:
        raise AppError(ErrorCode.BATCH_DUPLICATED, "二维码无效，请重新打印")
    return kind, tenant_code, code
