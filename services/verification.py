# -*- coding: utf-8 -*-
"""services.verification —— 邮箱/短信一次性验证码与动作令牌。"""
from __future__ import annotations

import hmac
import json
import logging
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Any

from core.api_errors import bad_param, rate_limited
from dao import base as db
from services import auth_crypto as crypto
from services import notifications
from services.auth_settings import get_config

logger = logging.getLogger("jac_s800.verification")


def _uid(user_id):
    if not user_id:
        return None
    try:
        row = db.query_one("SELECT user_uid FROM jac_user WHERE id=%s", (int(user_id),))
        return (row or {}).get("user_uid")
    except Exception:  # noqa: BLE001
        return None


def _audit(event, outcome, *, user_id=None, reason=None, details=None):
    try:
        from core import audit_log

        audit_log.emit(event, outcome, actor=_uid(user_id), target=_uid(user_id),
                       reason=reason, details=details)
    except Exception:  # noqa: BLE001
        pass


class VerificationError(ValueError):
    pass


def _now() -> datetime:
    from services import auth as auth_service

    return auth_service._utcnow()


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _parse(value: Any) -> datetime | None:
    from services import auth as auth_service

    return auth_service._parse_dt(value)


def destination_hash(channel: str, destination: str) -> str:
    return crypto.hmac_hex("otp-destination", f"{channel}:{str(destination or '').strip().lower()}")


def _code_hash(otp_id: str, code: str) -> str:
    return crypto.hmac_hex("otp-code", f"{otp_id}:{str(code or '').strip()}")


def _rate_limit(channel: str, destination: str, ip: str) -> None:
    from services import auth as auth_service

    cfg = get_config()
    now = _now()
    value = f"{channel}:{destination_hash(channel, destination)}"
    keys = [crypto.throttle_key("otp_send", value)]
    if ip:
        keys.append(crypto.throttle_key("otp_ip", ip))
    wait = auth_service._throttle_get(keys, now)
    if wait:
        _audit("verification.send", "blocked", reason="rate_limited",
               details={"channel": channel, "count": int(cfg["otp_rate_max"])})
        raise rate_limited("验证码发送过于频繁，请稍后再试",
                           detail={"reason": "otp_throttled", "retryAfter": wait})
    locked, wait = auth_service._throttle_record(
        "otp_send", value, now,
        max_failures=int(cfg["otp_rate_max"]) + 1,
        lock_seconds=int(cfg["otp_rate_window_seconds"]),
        window_seconds=int(cfg["otp_rate_window_seconds"]), escalate=False,
    )
    if locked:
        raise rate_limited("验证码发送过于频繁，请稍后再试",
                           detail={"reason": "otp_throttled", "retryAfter": wait})


def request_code(*, purpose: str, channel: str, destination: str,
                 user_id: int | None = None, context: dict[str, Any] | None = None,
                 ip: str = "", send: bool = True) -> dict[str, Any]:
    destination = str(destination or "").strip()
    if not destination:
        raise bad_param("缺少绑定邮箱或手机号")
    if channel not in ("email", "sms"):
        raise bad_param("不支持的通知渠道")
    if send and not notifications.channel_available(channel):
        raise notifications.NotificationError(
            "邮件通道未配置" if channel == "email" else "短信通道未配置"
        )
    _rate_limit(channel, destination, ip)
    cfg = get_config()
    now = _now()
    ttl = int(cfg["otp_ttl_seconds"])
    otp_id = uuid.uuid4().hex
    code = "".join(secrets.choice("0CHANGE_ME789") for _ in range(int(cfg["otp_length"])))
    ctx = json.dumps(context, ensure_ascii=False, separators=(",", ":")) if context else None
    db.execute(
        "INSERT INTO jac_auth_otp "
        "(id, user_id, purpose, channel, destination_hash, code_hash, context, "
        " expires_at, attempts, max_attempts, used_at, created_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, %s, NULL, %s)",
        (otp_id, user_id, purpose, channel, destination_hash(channel, destination),
         _code_hash(otp_id, code), ctx, _fmt(now + timedelta(seconds=ttl)),
         int(cfg["otp_max_attempts"]), _fmt(now)),
    )
    if send:
        try:
            notifications.send_code(channel, destination, code, purpose)
        except Exception:
            db.execute("UPDATE jac_auth_otp SET used_at=%s WHERE id=%s", (_fmt(now), otp_id))
            _audit("verification.send", "failure", user_id=user_id,
                   reason="channel_error", details={"channel": channel})
            raise
    _audit("verification.send", "success", user_id=user_id, reason=purpose,
           details={"channel": channel})
    return {"otpId": otp_id, "expiresIn": ttl, "channel": channel}


def verify_code(otp_id: str, code: str, *, purpose: str) -> dict[str, Any]:
    otp_id = str(otp_id or "").strip()
    code = str(code or "").strip()
    if not otp_id or not code:
        raise bad_param("请输入验证码")
    now = _now()
    ok = False
    row: dict[str, Any] | None = None
    with db.transaction() as cur:
        cur.execute(
            "SELECT id, user_id, purpose, channel, destination_hash, code_hash, context, "
            "expires_at, attempts, max_attempts, used_at FROM jac_auth_otp "
            "WHERE id=%s FOR UPDATE",
            (otp_id,),
        )
        row = cur.fetchone()
        if row and str(row.get("purpose") or "") == purpose and row.get("used_at") is None:
            exp = _parse(row.get("expires_at"))
            attempts = int(row.get("attempts") or 0)
            if exp and exp > now and attempts < int(row.get("max_attempts") or 5):
                ok = hmac.compare_digest(
                    str(row.get("code_hash") or ""), _code_hash(otp_id, code)
                )
                if ok:
                    cur.execute("UPDATE jac_auth_otp SET used_at=%s, attempts=attempts+1 "
                                "WHERE id=%s", (_fmt(now), otp_id))
                else:
                    cur.execute("UPDATE jac_auth_otp SET attempts=attempts+1 WHERE id=%s",
                                (otp_id,))
            elif exp and exp <= now:
                cur.execute("UPDATE jac_auth_otp SET used_at=%s WHERE id=%s", (_fmt(now), otp_id))
    if not ok:
        _audit("verification.code", "failure",
               user_id=(row or {}).get("user_id"), reason="invalid_or_expired",
               details={"channel": (row or {}).get("channel")})
        raise bad_param("验证码无效或已过期")
    ctx: dict[str, Any] = {}
    if row and row.get("context"):
        try:
            ctx = json.loads(str(row["context"]))
        except ValueError:
            ctx = {}
    _audit("verification.code", "success", user_id=(row or {}).get("user_id"),
           reason=purpose, details={"channel": (row or {}).get("channel")})
    return {"otp": row, "context": ctx, "channel": str(row.get("channel") or ""),
            "destination_hash": str(row.get("destination_hash") or ""),
            "user_id": row.get("user_id")}


def issue_action_token(*, purpose: str, user_id: int | None,
                       context: dict[str, Any] | None = None, ttl_seconds: int = 600) -> str:
    now = _now()
    raw = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO jac_auth_action_token "
        "(token_hash, user_id, purpose, context, expires_at, used_at, created_at) "
        "VALUES (%s, %s, %s, %s, %s, NULL, %s)",
        (crypto.token_hash(raw), user_id, purpose,
         json.dumps(context or {}, ensure_ascii=False) if context else None,
         _fmt(now + timedelta(seconds=int(ttl_seconds))), _fmt(now)),
    )
    return raw


def consume_action_token(raw: str, *, purpose: str) -> dict[str, Any] | None:
    token = str(raw or "").strip()
    if not token:
        return None
    now = _now()
    with db.transaction() as cur:
        cur.execute(
            "SELECT token_hash, user_id, purpose, context, expires_at, used_at "
            "FROM jac_auth_action_token WHERE token_hash=%s FOR UPDATE",
            (crypto.token_hash(token),),
        )
        row = cur.fetchone()
        if not row or str(row.get("purpose") or "") != purpose or row.get("used_at") is not None:
            return None
        exp = _parse(row.get("expires_at"))
        if not exp or exp <= now:
            return None
        cur.execute("UPDATE jac_auth_action_token SET used_at=%s WHERE token_hash=%s",
                    (_fmt(now), row["token_hash"]))
    ctx = {}
    if row.get("context"):
        try:
            ctx = json.loads(str(row["context"]))
        except ValueError:
            ctx = {}
    return {"user_id": row.get("user_id"), "context": ctx}
