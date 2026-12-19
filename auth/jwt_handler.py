"""
JWT 令牌处理
============
- 生成 access_token
- 验证 token
- 从 token 中提取用户信息
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from base64 import urlsafe_b64encode
from typing import Any

JWT_SECRET = os.environ.get("JWT_SECRET") or "deepagent_plc_jwt_secret_2026"
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_HOURS = int(os.environ.get("JWT_EXPIRE_HOURS") or 24)


def _b64_encode(data: bytes) -> str:
    return urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign(payload_b64: str) -> str:
    """HMAC-SHA256 签名"""
    mac = hmac.new(
        JWT_SECRET.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    )
    return _b64_encode(mac.digest())


def create_token(user: dict[str, Any], expires_in_hours: int = JWT_EXPIRE_HOURS) -> str:
    """
    创建 JWT token。

    Args:
        user: 用户字典，包含 id, username, role, tenant_id(可选) 等字段
        expires_in_hours: 过期时间（小时）

    Returns:
        JWT 字符串
    """
    header = {"alg": JWT_ALGORITHM, "typ": "JWT"}
    now = int(time.time())
    payload = {
        "sub": str(user["id"]),
        "username": user["username"],
        "role": user.get("role", "operator"),
        "phone": user.get("phone", ""),
        "tenant_id": user.get("tenant_id", "default"),   # 新增：租户ID
        "iat": now,
        "exp": now + expires_in_hours * 3600,
    }

    header_b64 = _b64_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = _sign(f"{header_b64}.{payload_b64}")

    return f"{header_b64}.{payload_b64}.{signature}"


def verify_token(token: str) -> dict[str, Any] | None:
    """
    验证 JWT token。

    Returns:
        解码后的 payload 字典，验证失败返回 None
    """
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None

        header_b64, payload_b64, signature = parts
        expected_sig = _sign(f"{header_b64}.{payload_b64}")
        if not hmac.compare_digest(signature, expected_sig):
            return None

        # 补全 base64 padding
        padding = 4 - len(payload_b64) % 4
        if padding != 4:
            payload_b64 += "=" * padding
        payload_bytes = __import__("base64").urlsafe_b64decode(payload_b64)
        payload = json.loads(payload_bytes)

        # 检查过期
        if payload.get("exp", 0) < time.time():
            return None

        return payload
    except Exception:
        return None


def get_user_from_token(token: str) -> dict[str, Any] | None:
    """从 token 中提取用户信息"""
    payload = verify_token(token)
    if not payload:
        return None
    return {
        "user_id": int(payload["sub"]),
        "username": payload["username"],
        "role": payload["role"],
        "phone": payload.get("phone", ""),
        "tenant_id": payload.get("tenant_id", "default"),  # 新增：租户ID
    }
