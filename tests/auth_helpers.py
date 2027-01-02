# -*- coding: utf-8 -*-
"""测试用设备签名客户端：模拟浏览器的 WebCrypto Cookie 会话。"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi.testclient import TestClient

from dao import base as db
from services import auth_crypto as crypto


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


class DeviceSigner:
    def __init__(self) -> None:
        self.private = ec.generate_private_key(ec.SECP256R1())
        nums = self.private.public_key().public_numbers()
        self.device_id = "dev" + secrets.token_hex(12)
        self.public_jwk = {
            "kty": "EC",
            "crv": "P-256",
            "x": _b64(nums.x.to_bytes(32, "big")),
            "y": _b64(nums.y.to_bytes(32, "big")),
        }

    def headers(self, method: str, url: str, body: bytes = b"") -> dict[str, str]:
        target = url.split("://", 1)[-1]
        if "/" in target:
            path_query = "/" + target.split("/", 1)[1]
        else:
            path_query = "/"
        path, _, query = path_query.partition("?")
        body_hash = crypto.b64url_encode(hashlib.sha256(body or b"").digest())
        ts = str(int(time.time() * 1000))
        nonce = crypto.new_nonce()
        msg = crypto.canonical_request(method, path, query, ts, nonce, body_hash)
        der = self.private.sign(msg, ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        return {
            "X-JAC-Device": self.device_id,
            "X-JAC-Timestamp": ts,
            "X-JAC-Nonce": nonce,
            "X-JAC-Body-SHA256": body_hash,
            "X-JAC-Signature": crypto.b64url_encode(raw),
        }


class SignedTestClient(TestClient):
    """TestClient + 自动签名 + https 基地址（Secure Cookie 可正常回传）。"""

    def __init__(self, app, *, base_url: str = "https://testserver") -> None:
        super().__init__(app, base_url=base_url)
        self.signer = DeviceSigner()

    def get(self, url, **kwargs):  # type: ignore[override]
        return self.request("GET", url, **kwargs)

    def post(self, url, **kwargs):  # type: ignore[override]
        return self.request("POST", url, **kwargs)

    def put(self, url, **kwargs):  # type: ignore[override]
        return self.request("PUT", url, **kwargs)

    def patch(self, url, **kwargs):  # type: ignore[override]
        return self.request("PATCH", url, **kwargs)

    def delete(self, url, **kwargs):  # type: ignore[override]
        return self.request("DELETE", url, **kwargs)

    def request(self, method, url, **kwargs):  # type: ignore[override]
        signed = kwargs.pop("signed", True)
        params = kwargs.pop("params", None)
        if params:
            clean = [(k, v) for k, v in dict(params).items() if v is not None]
            url = f"{url}?{urlencode(clean, doseq=True)}"
        headers = dict(kwargs.pop("headers", {}) or {})
        body = b""
        if "json" in kwargs:
            body = json.dumps(kwargs.pop("json"), ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8")
            kwargs["content"] = body
            headers.setdefault("Content-Type", "application/json")
        elif "content" in kwargs and kwargs["content"] is not None:
            content = kwargs["content"]
            body = content.encode() if isinstance(content, str) else bytes(content)
        if signed:
            headers.update(self.signer.headers(method.upper(), url, body))
        kwargs["headers"] = headers
        return super().request(method, url, **kwargs)


def insert_known_captcha(code: str = "2A3B4", ttl_seconds: int = 600) -> tuple[str, str]:
    from dao import base as db  # noqa: PLC0415

    cid = uuid.uuid4().hex
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.execute(
        "INSERT INTO jac_auth_captcha (id, code_hash, expires_at, used_at, created_at) "
        "VALUES (%s, %s, %s, NULL, %s)",
        (cid, crypto.captcha_digest(cid, code),
         (now + timedelta(seconds=int(ttl_seconds))).strftime("%Y-%m-%d %H:%M:%S"),
         now.strftime("%Y-%m-%d %H:%M:%S")),
    )
    return cid, code


def username(prefix: str = "auth") -> str:
    return f"{prefix}_{secrets.token_hex(4)}"


def create_active_user(name: str, password: str = "AuthTest@123", *,
                       role: str = "quality") -> int:
    """直接建一个已启用测试账号（绕过管理员审批，专供认证链路测试）。"""
    from services import auth as auth_service  # noqa: PLC0415
    from services import password_policy  # noqa: PLC0415

    existing = db.query_one(
        "SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),)
    )
    if existing:
        return int(existing["id"])
    now = auth_service._utcnow()
    exp = password_policy.expiry_at(now, role)
    acc_exp = now + timedelta(days=180)
    db.execute(
        "INSERT INTO jac_user (user_uid, username, username_norm, password_hash, display_name, "
        "role, status, account_expires_at, must_change_password, password_changed_at, "
        "password_expires_at, email, phone, session_epoch, failed_attempts, created_at, updated_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,1,%s,0,%s,%s,%s,%s,0,0,%s,%s)",
        (auth_service.new_user_uid(), name, name.lower(), auth_service.hash_password(password),
         name, role, acc_exp.strftime("%Y-%m-%d %H:%M:%S"),
         now.strftime("%Y-%m-%d %H:%M:%S"), exp.strftime("%Y-%m-%d %H:%M:%S"),
         f"{name}@example.test", "13800000000",
         now.strftime("%Y-%m-%d %H:%M:%S"), now.strftime("%Y-%m-%d %H:%M:%S")),
    )
    row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
    return int(row["id"])


def login_and_activate(client: SignedTestClient, name: str, password: str = "AuthTest@123",
                       *, remember: bool = True, role: str = "quality"):
    create_active_user(name, password, role=role)
    cid, code = insert_known_captcha()
    signer = client.signer
    resp = client.post("/api/v1/auth/login", json={
        "username": name, "password": password, "captchaId": cid, "captchaCode": code,
        "deviceId": signer.device_id, "publicKey": signer.public_jwk,
        "remember": remember,
    })
    if resp.status_code != 200:
        return resp
    return client.post("/api/v1/auth/device/activate")


# 兼容旧测试调用名
def register_and_activate(client: SignedTestClient, name: str, password: str = "AuthTest@123",
                          *, remember: bool = True):
    return login_and_activate(client, name, password, remember=remember)

def activate_device_headers(client: SignedTestClient) -> None:
    """兼容辅助：签名由客户端自动附加。"""
    return None


def cleanup_user(name: str) -> None:
    from dao import base as db  # noqa: PLC0415

    row = db.query_one("SELECT id FROM jac_user WHERE username_norm=%s", (name.lower(),))
    if not row:
        return
    uid = int(row["id"])
    devices = db.query("SELECT device_id FROM jac_auth_device WHERE user_id=%s", (uid,))
    for table in ("jac_auth_session", "jac_auth_remember", "jac_auth_device", "jac_auth_audit"):
        db.execute(f"DELETE FROM {table} WHERE user_id=%s", (uid,))
    for dev in devices:
        db.execute("DELETE FROM jac_auth_nonce WHERE device_id=%s", (dev["device_id"],))
    db.execute("DELETE FROM jac_user WHERE id=%s", (uid,))
