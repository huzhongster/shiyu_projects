# -*- coding: utf-8 -*-
"""services.auth —— 服务端 Cookie 会话、设备签名与登录防护。

安全边界：

* 密码只在服务端校验；会话标识是随机值，Cookie 为 HttpOnly + Secure +
  SameSite=Strict，数据库仅存 SHA-256；
* 每个账号只有一个有效会话代次，新登录递增代次并删除旧会话/自动登录令牌；
* 所有已认证请求都由浏览器设备私钥签名，服务端校验时间戳与一次性序号；
* 登录失败按账号伪名和来源 IP 独立限流，对外统一使用模糊提示；
* 自动登录令牌每次使用都轮换，重复使用会吊销整个令牌族。

旧的 Bearer Token 表不再读取。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from core.api_errors import ApiError, bad_param, conflict, internal, rate_limited, unauthorized
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time
from services import auth_crypto as crypto
from services import password_policy
from core.permissions import normalize_role, permissions_for
from services.auth_settings import (
    COOKIE_PENDING,
    COOKIE_REMEMBER,
    COOKIE_SESSION,
    get_config as _config,
    client_ip,
    request_scheme,
    session_policy,
)

logger = logging.getLogger("jac_s800.services.auth")

__all__ = [
    "hash_password", "verify_password", "get_captcha", "login",
    "activate_device", "authenticate_request", "auto_login", "logout",
    "get_user", "ensure_bootstrap_admin", "user_dto", "session_still_valid",
    "sweep_expired_sessions", "session_policy", "AuthContext",
]

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,32}$")
_DEVICE_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_CAPTCHA_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_ROLES = ("admin", "quality", "process", "engineer", "supplier")
_EMPTY_BODY_SHA = crypto.b64url_encode(hashlib.sha256(b"").digest())
_CLEANUP_COUNTER = 0
_HTTP_DEVICE_ID = "http-insecure"
_HTTP_PUBLIC_KEY = "{}"


# ============================================================
# 时间与数据库小工具
# ============================================================
def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _fmt(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:26], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _q1(sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
    return dao_base.query_one(sql, params)


def _is_dup(exc: Exception) -> bool:
    return "duplicate" in str(exc).lower() or "unique" in str(exc).lower()


# ============================================================
# 密码与输入校验
# ============================================================
def hash_password(password: str, *, iterations: int | None = None) -> str:
    password = str(password or "")
    iters = int(iterations if iterations is not None else _config()["pbkdf2_iterations"])
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return (
        f"pbkdf2_sha256${iters}$"
        f"{base64.b64encode(salt).decode('ascii')}$"
        f"{base64.b64encode(dk).decode('ascii')}"
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters_s, salt_b64, hash_b64 = str(stored or "").split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        dk = hashlib.pbkdf2_hmac(
            "sha256", str(password or "").encode("utf-8"), salt, int(iters_s)
        )
        return hmac.compare_digest(dk, expected)
    except Exception:  # noqa: BLE001
        return False


_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("JacDummyPassword!2026")
    return _DUMMY_HASH


def _norm_username(username: str) -> str:
    return str(username or "").strip().lower()


def validate_username(username: str) -> str:
    text = str(username or "").strip()
    if not _USERNAME_RE.match(text):
        raise bad_param("用户名需为 3–32 位字母、数字或下划线", hint="例如 zhangsan_01")
    return text


def validate_password(password: str) -> str:
    text = str(password or "")
    if len(text) < 6 or len(text) > 64:
        raise bad_param("密码长度需为 6–64 位", hint="请使用更长的密码并妥善保管")
    return text


# ============================================================
# 审计
# ============================================================
def _audit(event: str, *, user_id: int | None = None, username: str = "",
           ip: str = "", detail: str = "") -> None:
    """向防篡改安全日志写事件；不记录用户名、IP、设备/会话标识或自由文本。"""
    try:
        from core import audit_log
        from core.trace import new_trace_id

        uid = None
        if user_id:
            row = dao_base.query_one("SELECT user_uid FROM jac_user WHERE id=%s", (int(user_id),))
            uid = str((row or {}).get("user_uid") or "") or None
        success = {
            "login_pending", "login_success", "device_activated", "auto_login",
            "logout", "bootstrap_admin_created", "password_changed",
            "password_self_reset", "password_admin_reset", "account_created",
            "account_updated", "account_unlocked", "registration_pending",
        }
        blocked = {"login_blocked", "captcha_locked", "legacy_default_disabled"}
        outcome = "success" if event in success else ("blocked" if event in blocked else "failure")
        reason = event
        text = str(detail or "").strip()
        if re.fullmatch(r"[a-z0-9_]{1,40}", text):
            reason = text
        audit_log.emit(
            f"auth.{event}", outcome, actor=uid, target=uid,
            request_id=new_trace_id(), reason=reason,
        )
    except Exception:  # noqa: BLE001 - 审计失败不阻断主流程
        logger.debug("写入认证审计失败", exc_info=False)


# ============================================================
# 图形验证码
# ============================================================
def _cleanup_captcha(now: datetime) -> None:
    try:
        dao_base.execute(
            "DELETE FROM jac_auth_captcha WHERE expires_at < %s OR "
            "(used_at IS NOT NULL AND used_at < %s)",
            (_fmt(now - timedelta(hours=1)), _fmt(now - timedelta(hours=1))),
        )
    except Exception:  # noqa: BLE001
        logger.debug("清理过期验证码失败", exc_info=True)


def get_captcha(ip: str = "") -> dict[str, Any]:
    cfg = _config()
    now = _utcnow()
    if ip:
        wait = _throttle_get([crypto.throttle_key("captcha", ip)], now)
        if wait:
            raise rate_limited("验证码获取过于频繁，请稍后重试",
                               detail={"reason": "throttled", "retryAfter": wait})
        locked, wait = _throttle_record(
            "captcha", ip, now, max_failures=120, lock_seconds=60,
        )
        if locked:
            raise rate_limited("验证码获取过于频繁，请稍后重试",
                               detail={"reason": "throttled", "retryAfter": wait})
    ttl = int(cfg["captcha_ttl_seconds"])
    length = int(cfg["captcha_length"])
    code = crypto.generate_captcha_code(length)
    captcha_id = uuid.uuid4().hex
    expires_at = now + timedelta(seconds=ttl)
    dao_base.execute(
        "INSERT INTO jac_auth_captcha (id, code_hash, expires_at, used_at, created_at) "
        "VALUES (%s, %s, %s, NULL, %s)",
        (captcha_id, crypto.captcha_digest(captcha_id, code), _fmt(expires_at), _fmt(now)),
    )
    _cleanup_captcha(now)
    png = crypto.make_captcha_png(code)
    image = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    return {"captchaId": captcha_id, "image": image, "expiresIn": ttl, "length": length}


def _captcha_failure_value(account: str, ip: str) -> str:
    return f"{_norm_username(account)}\x00{str(ip or '-')}"


def _consume_captcha(captcha_id: str, code: str, *, account: str, ip: str) -> None:
    """服务端校验并立即消耗验证码；失败按“账号 + 来源 IP”独立限流。"""
    captcha_id = str(captcha_id or "").strip()
    raw_code = str(code or "").strip()
    if not captcha_id or not raw_code:
        raise bad_param("请填写验证码", hint="点击验证码图片可刷新")

    cfg = _config()
    now = _utcnow()
    failure_value = _captcha_failure_value(account, ip)
    failure_key = crypto.throttle_key("captcha_login", failure_value)
    wait = _throttle_get([failure_key], now)
    if wait:
        _audit("captcha_locked", username=account, ip=ip, detail="locked")
        raise rate_limited(
            "验证码失败次数过多，请稍后重试",
            detail={"reason": "captcha_locked", "retryAfter": wait},
        )

    normalized = crypto.normalize_captcha_code(raw_code)
    format_ok = crypto.captcha_format_valid(normalized, int(cfg["captcha_length"]))
    id_ok = bool(_CAPTCHA_ID_RE.match(captcha_id))
    valid = False
    found = False
    if id_ok:
        with dao_base.transaction() as cur:
            cur.execute(
                "SELECT id, code_hash, expires_at, used_at FROM jac_auth_captcha "
                "WHERE id = %s FOR UPDATE",
                (captcha_id,),
            )
            row = cur.fetchone()
            if row and row.get("used_at") is None:
                expires_at = _parse_dt(row.get("expires_at"))
                if expires_at and expires_at > now:
                    found = True
                    cur.execute(
                        "UPDATE jac_auth_captcha SET used_at = %s "
                        "WHERE id = %s AND used_at IS NULL",
                        (_fmt(now), captcha_id),
                    )
                    valid = bool(format_ok) and hmac.compare_digest(
                        str(row.get("code_hash") or ""),
                        crypto.captcha_digest(captcha_id, normalized),
                    )
    if not found:
        _audit("captcha_failed", username=account, ip=ip, detail="invalid_or_expired")
        raise bad_param("验证码已失效，请刷新后重试")
    if not valid:
        locked, wait = _throttle_record(
            "captcha_login", failure_value, now,
            max_failures=int(cfg["captcha_max_failures"]),
            lock_seconds=int(cfg["captcha_lock_seconds"]),
            window_seconds=int(cfg["captcha_failure_window_seconds"]),
            escalate=False,
        )
        if locked:
            _audit("captcha_locked", username=_norm_username(account), ip=ip,
                   detail="locked")
            raise rate_limited(
                "验证码失败次数过多，请稍后重试",
                detail={"reason": "captcha_locked", "retryAfter": wait},
            )
        _audit("captcha_failed", username=account, ip=ip, detail="wrong_code")
        raise bad_param("验证码错误，请重新输入")
    _throttle_clear("captcha_login", failure_value)


# ============================================================
# 登录限流
# ============================================================
def _throttle_get(keys: list[str], now: datetime) -> int:
    """返回还需等待的秒数；0 表示未锁定。"""
    if not keys:
        return 0
    placeholders = ",".join(["%s"] * len(keys))
    rows = dao_base.query(
        f"SELECT key_hash, locked_until FROM jac_auth_throttle "
        f"WHERE key_hash IN ({placeholders})",
        keys,
    )
    wait = 0
    for row in rows:
        until = _parse_dt(row.get("locked_until"))
        if until and until > now:
            wait = max(wait, int((until - now).total_seconds()) + 1)
    return wait


def _throttle_record(scope: str, value: str, now: datetime, *,
                     max_failures: int | None = None,
                     lock_seconds: int | None = None,
                     window_seconds: int | None = None,
                     escalate: bool = True) -> tuple[bool, int]:
    """记录一次失败。返回 ``(是否已锁定, 等待秒数)``。"""
    cfg = _config()
    limit = int(max_failures or cfg["max_failed_attempts"])
    base_lock = int(lock_seconds or cfg["lock_seconds"])
    max_lock = int(cfg.get("lock_max_seconds") or base_lock)
    key = crypto.throttle_key(scope, value)
    locked = False
    wait = 0
    try:
        with dao_base.transaction() as cur:
            cur.execute(
                "SELECT failures, lock_count, locked_until, first_failed_at "
                "FROM jac_auth_throttle WHERE key_hash = %s FOR UPDATE",
                (key,),
            )
            row = cur.fetchone()
            if not row:
                cur.execute(
                    "INSERT INTO jac_auth_throttle "
                    "(key_hash, scope, failures, lock_count, first_failed_at, locked_until, updated_at) "
                    "VALUES (%s, %s, 1, 0, %s, NULL, %s)",
                    (key, scope, _fmt(now), _fmt(now)),
                )
                if limit <= 1:
                    locked = True
                    wait = base_lock
                    cur.execute(
                        "UPDATE jac_auth_throttle SET failures=0, lock_count=1, "
                        "first_failed_at=%s, locked_until=%s, updated_at=%s WHERE key_hash=%s",
                        (_fmt(now), _fmt(now + timedelta(seconds=wait)), _fmt(now), key),
                    )
            else:
                until = _parse_dt(row.get("locked_until"))
                if until and until > now:
                    locked = True
                    wait = int((until - now).total_seconds()) + 1
                else:
                    first = _parse_dt(row.get("first_failed_at"))
                    failures = int(row.get("failures") or 0)
                    if window_seconds and (first is None or
                                           first + timedelta(seconds=int(window_seconds)) <= now):
                        failures = 0
                        first = now
                    failures += 1
                    lock_count = int(row.get("lock_count") or 0)
                    if failures >= limit:
                        lock_count += 1
                        if escalate:
                            wait = min(base_lock * (2 ** max(0, lock_count - 1)), max_lock)
                        else:
                            wait = base_lock
                        locked = True
                        cur.execute(
                            "UPDATE jac_auth_throttle SET failures=0, lock_count=%s, "
                            "first_failed_at=%s, locked_until=%s, updated_at=%s "
                            "WHERE key_hash=%s",
                            (lock_count, _fmt(now), _fmt(now + timedelta(seconds=wait)),
                             _fmt(now), key),
                        )
                    else:
                        cur.execute(
                            "UPDATE jac_auth_throttle SET failures=%s, first_failed_at=%s, "
                            "updated_at=%s WHERE key_hash=%s",
                            (failures, _fmt(first or now), _fmt(now), key),
                        )
    except Exception as exc:  # noqa: BLE001 - 并发首次插入冲突时重试一次
        if _is_dup(exc):
            return _throttle_record(
                scope, value, now, max_failures=limit, lock_seconds=base_lock,
                window_seconds=window_seconds, escalate=escalate,
            )
        raise
    return locked, wait


def _throttle_clear(scope: str, value: str) -> None:
    try:
        dao_base.execute(
            "DELETE FROM jac_auth_throttle WHERE key_hash = %s",
            (crypto.throttle_key(scope, value),),
        )
    except Exception:  # noqa: BLE001
        logger.debug("清理限流记录失败", exc_info=True)


# ============================================================
# 用户与设备
# ============================================================
_USER_COLS = (
    "id, user_uid, username, username_norm, password_hash, display_name, role, status, "
    "account_expires_at, must_change_password, temp_password_expires_at, "
    "password_changed_at, password_expires_at, email, phone, feishu_open_id, dept_name, "
    "birthday, session_epoch, failed_attempts, locked_until, last_login_at, "
    "created_at, updated_at"
)


def new_user_uid() -> str:
    return "usr_" + secrets.token_urlsafe(32)


def user_dto(row: dict[str, Any]) -> dict[str, Any]:
    now = _utcnow()
    role = normalize_role(row.get("role"))
    must_change, change_reason = password_policy.password_requires_change(row, now)
    return {
        "id": str(row.get("user_uid") or ""),
        "userUid": str(row.get("user_uid") or ""),
        "username": row.get("username") or "",
        "displayName": row.get("display_name") or row.get("username") or "",
        "role": role,
        "permissions": permissions_for(role),
        "email": row.get("email") or "",
        "phone": row.get("phone") or "",
        "feishuOpenId": row.get("feishu_open_id") or "",
        "deptName": row.get("dept_name") or "",
        "birthday": fmt_time(row.get("birthday")),
        "lastLoginAt": fmt_time(row.get("last_login_at")),
        "createdAt": fmt_time(row.get("created_at")),
        "accountExpiresAt": fmt_time(row.get("account_expires_at")),
        "passwordExpiresAt": fmt_time(row.get("password_expires_at")),
        "mustChangePassword": bool(int(row.get("must_change_password") or 0)),
        "passwordChangeRequired": bool(must_change),
        "passwordChangeReason": change_reason or None,
        "status": int(row.get("status") or 0),
    }


def _row_by_username(username: str) -> dict[str, Any] | None:
    return _q1(
        f"SELECT {_USER_COLS} FROM jac_user WHERE username_norm = %s",
        (_norm_username(username),),
    )


def _row_by_id(user_id: int) -> dict[str, Any] | None:
    return _q1(
        f"SELECT {_USER_COLS} FROM jac_user WHERE id = %s",
        (int(user_id),),
    )


def _validate_device(device_id: str, public_key: Any) -> tuple[str, str]:
    device_id = str(device_id or "").strip()
    if not _DEVICE_RE.match(device_id):
        raise bad_param("设备标识格式不正确")
    try:
        clean = crypto.validate_public_jwk(public_key)
    except ValueError as exc:
        raise bad_param("设备公钥格式不正确") from exc
    return device_id, json.dumps(clean, separators=(",", ":"), ensure_ascii=False)


def _device_row(user_id: int, device_id: str) -> dict[str, Any] | None:
    return _q1(
        "SELECT id, device_id, user_id, public_key, status, revoked_at, activated_at "
        "FROM jac_auth_device WHERE user_id = %s AND device_id = %s",
        (int(user_id), str(device_id)),
    )


def _device_jwk(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("public_key")
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(str(raw or "{}"))
    except ValueError as exc:
        raise ValueError("stored public key invalid") from exc


# ============================================================
# 会话、自动登录令牌
# ============================================================
def _new_session_row(cur, *, user_id: int, device_id: str, epoch: int,
                     activated: bool, remember_flag: bool, scheme: str,
                     ip: str, ua: str, now: datetime, ttl: int,
                     absolute_ttl: int | None = None) -> tuple[str, int]:
    raw = crypto.new_token()
    th = crypto.token_hash(raw)
    idle = now + timedelta(seconds=ttl)
    absolute = now + timedelta(seconds=int(absolute_ttl or ttl))
    cur.execute(
        "INSERT INTO jac_auth_session "
        "(session_hash, user_id, device_id, epoch, activated_at, remember_requested, "
        "scheme, idle_expires_at, absolute_expires_at, revoked_at, ip, user_agent, "
        "created_at, last_seen_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, %s, %s)",
        (th, int(user_id), device_id, int(epoch),
         _fmt(now) if activated else None, 1 if remember_flag else 0,
         scheme, _fmt(idle), _fmt(absolute), str(ip or "")[:64],
         str(ua or "")[:255], _fmt(now), _fmt(now)),
    )
    cur.execute("SELECT id FROM jac_auth_session WHERE session_hash = %s", (th,))
    row = cur.fetchone()
    return raw, int(row["id"]) if row else 0


def _new_remember_row(cur, *, user_id: int, device_id: str, family_id: str,
                      expires_at: datetime, now: datetime) -> str:
    raw = crypto.new_token()
    cur.execute(
        "INSERT INTO jac_auth_remember "
        "(token_hash, family_id, user_id, device_id, expires_at, used_at, revoked_at, "
        "replaced_by_hash, created_at) VALUES (%s, %s, %s, %s, %s, NULL, NULL, NULL, %s)",
        (crypto.token_hash(raw), family_id, int(user_id), device_id,
         _fmt(expires_at), _fmt(now)),
    )
    return raw


class _SessionLimitExceeded(Exception):
    def __init__(self, limit: int, active: int) -> None:
        super().__init__(f"global session limit {limit}")
        self.limit = int(limit)
        self.active = int(active)


def _max_sessions_for_user(user_id: int) -> int:
    """单账号并发会话上限：优先使用账号资源配额，回退全局配置。"""
    try:
        from services.resource_control import effective_policy  # noqa: PLC0415

        policy = effective_policy(int(user_id))
        value = int(policy.get("max_sessions") or 0)
        if value > 0:
            return value
    except Exception:  # noqa: BLE001
        pass
    return int(_config()["max_sessions_per_account"])


def _audit_session_limit(reason: str, limit: int, active: int) -> None:
    try:
        from core import audit_log  # noqa: PLC0415

        audit_log.emit(
            "auth.session_limit_rejected", "blocked", reason=reason,
            details={"resource": "sessions", "limit": int(limit), "active": int(active)},
        )
    except Exception:  # noqa: BLE001
        logger.debug("写入会话容量审计失败", exc_info=False)


def _lock_global_session_guard(cur, now: datetime) -> None:
    """串行化全局会话容量检查；兼容 MySQL / GaussDB 的行锁。"""
    cur.execute("SELECT id FROM jac_auth_global_lock WHERE id=1 FOR UPDATE")
    if cur.fetchone():
        return
    try:
        cur.execute(
            "INSERT INTO jac_auth_global_lock (id, updated_at) VALUES (1,%s)",
            (_fmt(now),),
        )
    except Exception as exc:  # noqa: BLE001
        if not _is_dup(exc):
            raise
        cur.execute("SELECT id FROM jac_auth_global_lock WHERE id=1 FOR UPDATE")


def _count_live_sessions(cur, now: datetime) -> int:
    cur.execute(
        "SELECT COUNT(*) AS c FROM jac_auth_session s "
        "JOIN jac_user u ON u.id = s.user_id "
        "WHERE s.revoked_at IS NULL AND s.idle_expires_at > %s "
        "AND s.absolute_expires_at > %s AND u.status = 1",
        (_fmt(now), _fmt(now)),
    )
    row = cur.fetchone() or {}
    return int(row.get("c") or 0)


def _plan_session_revocations(cur, *, user_id: int, device_id: str,
                              max_sessions: int, now: datetime
                              ) -> tuple[list[dict[str, Any]], list[str]]:
    """计算为满足单账号并发上限需要吊销的旧会话，返回 (待吊销行, 保留设备)。"""
    cur.execute(
        "SELECT id, device_id, epoch, activated_at, created_at FROM jac_auth_session "
        "WHERE user_id=%s AND revoked_at IS NULL AND idle_expires_at > %s "
        "AND absolute_expires_at > %s "
        "ORDER BY COALESCE(activated_at, created_at) ASC, id ASC FOR UPDATE",
        (int(user_id), _fmt(now), _fmt(now)),
    )
    rows = list(cur.fetchall() or [])
    keep_other = max(0, int(max_sessions) - 1)
    revoke: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []
    for row in rows:
        if str(row.get("device_id") or "") == str(device_id):
            revoke.append(row)
        else:
            remaining.append(row)
    if len(remaining) > keep_other:
        revoke.extend(remaining[: len(remaining) - keep_other])
    revoke_ids = {int(r["id"]) for r in revoke}
    kept_devices = [
        str(r.get("device_id") or "") for r in rows if int(r["id"]) not in revoke_ids
    ]
    return revoke, kept_devices


def _apply_session_revocations(cur, revoke_rows: list[dict[str, Any]], now: datetime) -> None:
    for row in revoke_rows:
        cur.execute(
            "UPDATE jac_auth_session SET revoked_at=%s, revoke_reason='session_replaced' "
            "WHERE id=%s AND revoked_at IS NULL",
            (_fmt(now), int(row["id"])),
        )


def _cleanup_remember_for_login(cur, *, user_id: int, device_id: str,
                                keep_device_ids: list[str]) -> None:
    """只保留仍有效会话所属设备的自动登录令牌，避免多会话配置误删。"""
    keep = sorted({
        str(d) for d in keep_device_ids
        if d and str(d) != str(device_id)
    })
    cur.execute(
        "DELETE FROM jac_auth_remember WHERE user_id=%s AND device_id=%s",
        (int(user_id), str(device_id)),
    )
    if keep:
        placeholders = ",".join(["%s"] * len(keep))
        cur.execute(
            f"DELETE FROM jac_auth_remember WHERE user_id=%s AND device_id NOT IN ({placeholders})",
            [int(user_id), *keep],
        )
    else:
        cur.execute("DELETE FROM jac_auth_remember WHERE user_id=%s", (int(user_id),))


def _create_pending_session(user: dict[str, Any], *, device_id: str, public_key: Any,
                            remember: bool, ip: str, ua: str, scheme: str) -> dict[str, Any]:
    device_id, key_json = _validate_device(device_id, public_key)
    cfg = _config()
    now = _utcnow()
    ttl = int(cfg["pending_ttl_seconds"])
    uid = int(user["id"])
    try:
        with dao_base.transaction() as cur:
            _lock_global_session_guard(cur, now)
            cur.execute(
                "SELECT id, status, session_epoch, account_expires_at, "
                "must_change_password, temp_password_expires_at FROM jac_user "
                "WHERE id = %s FOR UPDATE",
                (uid,),
            )
            u = cur.fetchone()
            if not u or int(u.get("status") or 0) != 1:
                raise unauthorized("用户名或密码错误", detail={"reason": "generic"})
            acc_exp = _parse_dt(u.get("account_expires_at"))
            if acc_exp and acc_exp <= now:
                raise unauthorized("账号已过期，请联系管理员",
                                   detail={"reason": "account_expired"})
            temp_exp = _parse_dt(u.get("temp_password_expires_at"))
            if int(u.get("must_change_password") or 0) == 1 and temp_exp and temp_exp <= now:
                raise unauthorized("临时密码已过期，请联系管理员重置",
                                   detail={"reason": "temp_password_expired"})

            max_sessions = _max_sessions_for_user(uid)
            revoke_rows, kept_devices = _plan_session_revocations(
                cur, user_id=uid, device_id=device_id,
                max_sessions=max_sessions, now=now,
            )
            global_limit = int(cfg["max_total_sessions"])
            global_active = _count_live_sessions(cur, now)
            if global_active - len(revoke_rows) + 1 > global_limit:
                raise _SessionLimitExceeded(global_limit, global_active)

            epoch = int(u.get("session_epoch") or 0)
            cur.execute(
                "UPDATE jac_user SET failed_attempts=0, locked_until=NULL, "
                "last_login_at=%s, updated_at=%s WHERE id=%s",
                (_fmt(now), _fmt(now), uid),
            )
            _apply_session_revocations(cur, revoke_rows, now)
            _cleanup_remember_for_login(
                cur, user_id=uid, device_id=device_id, keep_device_ids=kept_devices,
            )
            cur.execute(
                "SELECT id, public_key, status FROM jac_auth_device "
                "WHERE user_id=%s AND device_id=%s FOR UPDATE",
                (uid, device_id),
            )
            dev = cur.fetchone()
            if dev:
                cur.execute(
                    "UPDATE jac_auth_device SET public_key=%s, status='pending', "
                    "activated_at=NULL, revoked_at=NULL WHERE id=%s",
                    (key_json, int(dev["id"])),
                )
            else:
                cur.execute(
                    "INSERT INTO jac_auth_device "
                    "(device_id, user_id, public_key, status, label, created_at) "
                    "VALUES (%s, %s, %s, 'pending', '', %s)",
                    (device_id, uid, key_json, _fmt(now)),
                )
            raw, _ = _new_session_row(
                cur, user_id=uid, device_id=device_id, epoch=epoch,
                activated=False, remember_flag=remember, scheme=scheme,
                ip=ip, ua=ua, now=now, ttl=ttl,
            )
    except _SessionLimitExceeded as exc:
        _audit_session_limit("global_session_limit", exc.limit, exc.active)
        raise rate_limited("当前系统登录会话已达上限，请稍后重试",
                           detail={"reason": "global_session_limit"}) from exc
    _audit("login_pending", user_id=uid, username=user.get("username") or "",
           ip=ip, detail=f"device={device_id[:16]}")
    return {
        "activationRequired": True,
        "user": user_dto(user),
        "expiresIn": ttl,
        "sessionPolicy": session_policy(),
        "sessionCookie": raw,
    }


def _create_http_session(user: dict[str, Any], *, remember: bool, ip: str,
                         ua: str) -> dict[str, Any]:
    """HTTP 明文访问直接创建已激活会话（不使用设备私钥签名）。"""
    cfg = _config()
    now = _utcnow()
    uid = int(user["id"])
    remember_token = ""
    try:
        with dao_base.transaction() as cur:
            _lock_global_session_guard(cur, now)
            cur.execute(
                "SELECT id, status, session_epoch, account_expires_at, "
                "must_change_password, temp_password_expires_at FROM jac_user "
                "WHERE id = %s FOR UPDATE",
                (uid,),
            )
            u = cur.fetchone()
            if not u or int(u.get("status") or 0) != 1:
                raise unauthorized("用户名或密码错误", detail={"reason": "generic"})
            acc_exp = _parse_dt(u.get("account_expires_at"))
            if acc_exp and acc_exp <= now:
                raise unauthorized("账号已过期，请联系管理员",
                                   detail={"reason": "account_expired"})
            temp_exp = _parse_dt(u.get("temp_password_expires_at"))
            if int(u.get("must_change_password") or 0) == 1 and temp_exp and temp_exp <= now:
                raise unauthorized("临时密码已过期，请联系管理员重置",
                                   detail={"reason": "temp_password_expired"})

            max_sessions = _max_sessions_for_user(uid)
            revoke_rows, kept_devices = _plan_session_revocations(
                cur, user_id=uid, device_id=_HTTP_DEVICE_ID,
                max_sessions=max_sessions, now=now,
            )
            global_limit = int(cfg["max_total_sessions"])
            global_active = _count_live_sessions(cur, now)
            if global_active - len(revoke_rows) + 1 > global_limit:
                raise _SessionLimitExceeded(global_limit, global_active)

            epoch = int(u.get("session_epoch") or 0)
            cur.execute(
                "UPDATE jac_user SET failed_attempts=0, locked_until=NULL, "
                "last_login_at=%s, updated_at=%s WHERE id=%s",
                (_fmt(now), _fmt(now), uid),
            )
            _apply_session_revocations(cur, revoke_rows, now)
            _cleanup_remember_for_login(
                cur, user_id=uid, device_id=_HTTP_DEVICE_ID, keep_device_ids=kept_devices,
            )
            cur.execute(
                "SELECT id, public_key, status FROM jac_auth_device "
                "WHERE user_id=%s AND device_id=%s FOR UPDATE",
                (uid, _HTTP_DEVICE_ID),
            )
            dev = cur.fetchone()
            if dev:
                cur.execute(
                    "UPDATE jac_auth_device SET public_key=%s, status='active', "
                    "activated_at=COALESCE(activated_at,%s), revoked_at=NULL, "
                    "last_seen_at=%s WHERE id=%s",
                    (_HTTP_PUBLIC_KEY, _fmt(now), _fmt(now), int(dev["id"])),
                )
            else:
                cur.execute(
                    "INSERT INTO jac_auth_device "
                    "(device_id, user_id, public_key, status, label, created_at, "
                    "activated_at, last_seen_at) "
                    "VALUES (%s, %s, %s, 'active', %s, %s, %s, %s)",
                    (_HTTP_DEVICE_ID, uid, _HTTP_PUBLIC_KEY, "HTTP 明文登录",
                     _fmt(now), _fmt(now), _fmt(now)),
                )
            raw, _ = _new_session_row(
                cur, user_id=uid, device_id=_HTTP_DEVICE_ID, epoch=epoch,
                activated=True, remember_flag=remember, scheme="http",
                ip=ip, ua=ua, now=now, ttl=int(cfg["idle_ttl_seconds"]),
                absolute_ttl=int(cfg["absolute_ttl_seconds"]),
            )
            if remember:
                remember_token = _issue_remember(
                    cur, user_id=uid, device_id=_HTTP_DEVICE_ID, now=now,
                )
    except _SessionLimitExceeded as exc:
        _audit_session_limit("global_session_limit", exc.limit, exc.active)
        raise rate_limited("当前系统登录会话已达上限，请稍后重试",
                           detail={"reason": "global_session_limit"}) from exc
    _audit("login_success", user_id=uid, username=user.get("username") or "",
           ip=ip, detail="password_http")
    return {
        "activationRequired": False,
        "user": user_dto(user),
        "sessionCookie": raw,
        "rememberToken": remember_token,
        "sessionPolicy": session_policy(),
        "expiresAt": fmt_time(now + timedelta(seconds=int(cfg["absolute_ttl_seconds"]))),
    }


def _issue_remember(cur, *, user_id: int, device_id: str, now: datetime) -> str:
    cfg = _config()
    expires_at = now + timedelta(seconds=int(cfg["remember_ttl_seconds"]))
    family_id = uuid.uuid4().hex
    return _new_remember_row(
        cur, user_id=user_id, device_id=device_id, family_id=family_id,
        expires_at=expires_at, now=now,
    )


# ============================================================
# 公开入口：注册 / 登录
# ============================================================
def login(
    username: str, password: str, *,
    captcha_id: str, captcha_code: str,
    device_id: str = "", public_key: Any = None, remember: bool = False,
    ip: str = "", user_agent: str = "", scheme: str = "https",
) -> dict[str, Any]:
    username = str(username or "").strip()
    if not username or not str(password or ""):
        raise bad_param("请输入用户名和密码")
    _consume_captcha(captcha_id, captcha_code, account=username, ip=ip)

    cfg = _config()
    now = _utcnow()
    row = _row_by_username(username)
    user_key = crypto.throttle_key("user", _norm_username(username))
    ip_key = crypto.throttle_key("ip", ip)
    wait = _throttle_get([user_key, ip_key], now)

    # 即使账号不存在/已锁定也执行一次等成本的 PBKDF2，避免时序枚举。
    password_ok = verify_password(password, str(row.get("password_hash") or "") if row else _dummy_hash())
    active = bool(row and int(row.get("status") or 0) == 1)
    if row:
        # 兼容既有字段：管理员可直接查看锁定时间；实际门禁仍由限流表负责。
        legacy_locked = _parse_dt(row.get("locked_until"))
        if legacy_locked and legacy_locked > now and not wait:
            wait = int((legacy_locked - now).total_seconds()) + 1

    if wait:
        _audit("login_blocked", user_id=int(row["id"]) if row else None,
               username=username, ip=ip, detail="throttled")
        raise rate_limited("暂时无法登录，请稍后重试",
                           detail={"reason": "throttled", "retryAfter": wait})

    if password_ok and row and not active:
        status = int(row.get("status") or 0)
        _audit("login_failed", user_id=int(row["id"]), username=username,
               detail="account_not_active")
        if status == 2:
            raise unauthorized("账号待管理员审批", detail={"reason": "pending_approval"})
        raise unauthorized("账号已被禁用，请联系管理员",
                           detail={"reason": "user_disabled"})
    if password_ok and active and row:
        acc_exp = _parse_dt(row.get("account_expires_at"))
        if acc_exp and acc_exp <= now:
            _audit("login_denied", user_id=int(row["id"]), username=username,
                   ip=ip, detail="account_expired")
            raise unauthorized("账号已过期，请联系管理员",
                               detail={"reason": "account_expired"})
        temp_exp = _parse_dt(row.get("temp_password_expires_at"))
        if int(row.get("must_change_password") or 0) == 1 and temp_exp and temp_exp <= now:
            _audit("login_denied", user_id=int(row["id"]), username=username,
                   detail="temp_password_expired")
            raise unauthorized("临时密码已过期，请联系管理员重置",
                               detail={"reason": "temp_password_expired"})

    if not (password_ok and active):
        locked_u, wait_u = _throttle_record("user", _norm_username(username), now)
        locked_i, wait_i = _throttle_record(
            "ip", ip, now,
            max_failures=max(int(cfg["max_failed_attempts"]) * 4,
                             int(cfg["max_failed_attempts"]) + 1),
            lock_seconds=int(cfg["lock_seconds"]),
        )
        if row:
            # 只更新真实账号的展示字段；这不是鉴权门禁，避免账号存在性影响响应。
            if locked_u:
                cur_wait = wait_u
                try:
                    dao_base.execute(
                        "UPDATE jac_user SET failed_attempts=0, locked_until=%s, updated_at=%s "
                        "WHERE id=%s",
                        (_fmt(now + timedelta(seconds=cur_wait)), _fmt(now), int(row["id"])),
                    )
                except Exception:  # noqa: BLE001
                    logger.debug("更新账号锁定字段失败", exc_info=True)
            else:
                try:
                    dao_base.execute(
                        "UPDATE jac_user SET failed_attempts=failed_attempts+1, updated_at=%s "
                        "WHERE id=%s",
                        (_fmt(now), int(row["id"])),
                    )
                except Exception:  # noqa: BLE001
                    logger.debug("更新失败计数失败", exc_info=True)
        _audit("login_failed", user_id=int(row["id"]) if row else None,
               username=username, ip=ip, detail="generic")
        if locked_u or locked_i:
            raise rate_limited("暂时无法登录，请稍后重试",
                               detail={"reason": "throttled",
                                       "retryAfter": max(wait_u, wait_i)})
        raise unauthorized("用户名或密码错误", hint="请检查用户名与密码，或先注册账号",
                           detail={"reason": "generic"})

    _throttle_clear("user", _norm_username(username))
    if str(scheme or "").strip().lower() == "http":
        return _create_http_session(
            row, remember=remember, ip=ip, ua=user_agent,
        )
    if not str(device_id or "").strip() or public_key is None:
        raise bad_param("HTTPS 登录必须提供设备公钥")
    result = _create_pending_session(
        row, device_id=device_id, public_key=public_key, remember=remember,
        ip=ip, ua=user_agent, scheme=scheme,
    )
    _audit("login_success", user_id=int(row["id"]), username=username, ip=ip,
           detail="password")
    return result


# ============================================================
# 设备激活
# ============================================================
def activate_device(session_id: int, *, device_id: str, scheme: str,
                    ip: str = "") -> dict[str, Any]:
    cfg = _config()
    now = _utcnow()
    new_cookie: str | None = None
    remember_token: str | None = None
    user_row: dict[str, Any] | None = None
    try:
        with dao_base.transaction() as cur:
            cur.execute(
                "SELECT id, session_hash, user_id, device_id, epoch, activated_at, "
                "remember_requested, revoked_at, revoke_reason, idle_expires_at, absolute_expires_at "
                "FROM jac_auth_session WHERE id=%s FOR UPDATE",
                (int(session_id),),
            )
            sess = cur.fetchone()
            if not sess:
                raise unauthorized("会话已失效，请重新登录",
                                   detail={"reason": "session_expired"})
            if str(sess["device_id"]) != str(device_id):
                raise unauthorized("设备校验失败", detail={"reason": "device_mismatch"})
            cur.execute(
                f"SELECT {_USER_COLS} FROM jac_user WHERE id=%s FOR UPDATE",
                (int(sess["user_id"]),),
            )
            user = cur.fetchone()
            if not user or int(user.get("status") or 0) != 1:
                raise unauthorized("会话已失效，请重新登录",
                                   detail={"reason": "user_disabled"})
            if int(user.get("session_epoch") or 0) != int(sess.get("epoch") or 0):
                raise unauthorized("账号已在其他设备登录", detail={"reason": "session_replaced"})
            if sess.get("revoked_at") is not None:
                if str(sess.get("revoke_reason") or "") == "session_replaced":
                    raise unauthorized("账号已在其他设备登录",
                                       detail={"reason": "session_replaced"})
                raise unauthorized("会话已失效，请重新登录",
                                   detail={"reason": "session_expired"})
            cur.execute(
                "SELECT id, status FROM jac_auth_device "
                "WHERE user_id=%s AND device_id=%s FOR UPDATE",
                (int(user["id"]), str(device_id)),
            )
            dev = cur.fetchone()
            if not dev:
                raise unauthorized("设备校验失败", detail={"reason": "device_missing"})
            already = sess.get("activated_at") is not None
            if already:
                user_row = user
            else:
                idle = now + timedelta(seconds=int(cfg["idle_ttl_seconds"]))
                absolute = now + timedelta(seconds=int(cfg["absolute_ttl_seconds"]))
                new_cookie = crypto.new_token()
                cur.execute(
                    "UPDATE jac_auth_device SET status='active', activated_at=%s, "
                    "revoked_at=NULL, last_seen_at=%s WHERE id=%s",
                    (_fmt(now), _fmt(now), int(dev["id"])),
                )
                cur.execute(
                    "UPDATE jac_auth_session SET session_hash=%s, activated_at=%s, "
                    "scheme=%s, idle_expires_at=%s, absolute_expires_at=%s, "
                    "last_seen_at=%s, ip=%s WHERE id=%s",
                    (crypto.token_hash(new_cookie), _fmt(now), scheme,
                     _fmt(idle), _fmt(absolute), _fmt(now), str(ip or "")[:64],
                     int(sess["id"])),
                )
                if int(sess.get("remember_requested") or 0) == 1:
                    cur.execute(
                        "SELECT id FROM jac_auth_remember WHERE user_id=%s AND device_id=%s "
                        "AND used_at IS NULL AND revoked_at IS NULL FOR UPDATE",
                        (int(user["id"]), str(device_id)),
                    )
                    if not cur.fetchone():
                        remember_token = _issue_remember(
                            cur, user_id=int(user["id"]), device_id=str(device_id), now=now,
                        )
                user_row = user
    except ApiError:
        raise
    if new_cookie:
        _audit("device_activated", user_id=int(user_row["id"]) if user_row else None,
               username=str(user_row.get("username") or "") if user_row else "",
               ip=ip, detail=f"device={device_id[:16]}")
    return {
        "ok": True,
        "user": user_dto(user_row or {}),
        "activationRequired": False,
        "sessionCookie": new_cookie,
        "rememberToken": remember_token,
        "sessionPolicy": session_policy(),
        "expiresAt": fmt_time((now + timedelta(seconds=int(cfg["absolute_ttl_seconds"])))),
    }


# ============================================================
# 签名校验与请求认证
# ============================================================
class AuthContext:
    __slots__ = (
        "user", "user_id", "session_id", "session_hash", "device_id", "epoch",
        "pending", "rotated_session", "remember_requested",
        "password_change_required", "password_change_reason",
    )

    def __init__(self, **kwargs: Any) -> None:
        for name in self.__slots__:
            setattr(self, name, kwargs.get(name))


class ProofError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _header(headers: Any, name: str) -> str:
    return str(headers.get(name) or "").strip()


def _user_active_header(headers: Any) -> bool:
    """前端活动提示；缺失时保持兼容（视为活跃），明确为 0 时不续期。"""
    raw = _header(headers, "x-jac-user-active").lower()
    if not raw:
        return True
    return raw not in ("0", "false", "no", "off")


def _verify_signed_request(device_row: dict[str, Any], *, method: str, path: str,
                           query: str, headers: Any, now: datetime,
                           allow_pending: bool = False) -> None:
    cfg = _config()
    timestamp = _header(headers, "x-jac-timestamp")
    nonce = _header(headers, "x-jac-nonce")
    signature = _header(headers, "x-jac-signature")
    body_sha = _header(headers, "x-jac-body-sha256")
    device_header = _header(headers, "x-jac-device")
    if not (timestamp and nonce and signature and body_sha and device_header):
        raise ProofError("signature_missing")
    if device_header != str(device_row.get("device_id") or ""):
        raise ProofError("device_mismatch")
    if not (16 <= len(nonce) <= 128) or not re.fullmatch(r"[A-Za-z0-9_-]+", nonce):
        raise ProofError("nonce_invalid")
    if not re.fullmatch(r"[A-Za-z0-9_-]{40,64}", body_sha):
        raise ProofError("body_hash_invalid")
    try:
        ts_ms = int(timestamp)
    except ValueError as exc:
        raise ProofError("timestamp_invalid") from exc
    now_ms = int(now.replace(tzinfo=timezone.utc).timestamp() * 1000)
    skew_ms = int(cfg["timestamp_skew_seconds"]) * 1000
    if abs(now_ms - ts_ms) > skew_ms:
        raise ProofError("timestamp_expired")
    status = str(device_row.get("status") or "")
    if status != "active" and not (allow_pending and status == "pending"):
        raise ProofError("device_inactive")
    try:
        jwk = _device_jwk(device_row)
    except ValueError as exc:
        raise ProofError("device_invalid") from exc
    message = crypto.canonical_request(method, path, query, timestamp, nonce, body_sha)
    if not crypto.verify_request_signature(jwk, message, signature):
        raise ProofError("signature_invalid")
    # 验签通过后再消耗序号，避免伪造请求把合法序号表撑大。
    expires = now + timedelta(
        seconds=max(int(cfg["nonce_ttl_seconds"]), int(cfg["timestamp_skew_seconds"]) * 2)
    )
    try:
        dao_base.execute(
            "INSERT INTO jac_auth_nonce (device_id, nonce, expires_at) VALUES (%s, %s, %s)",
            (str(device_row["device_id"]), nonce, _fmt(expires)),
        )
    except Exception as exc:  # noqa: BLE001
        if _is_dup(exc):
            raise ProofError("replay") from exc
        raise
    global _CLEANUP_COUNTER
    _CLEANUP_COUNTER += 1
    if _CLEANUP_COUNTER % 128 == 0:
        try:
            dao_base.execute("DELETE FROM jac_auth_nonce WHERE expires_at < %s", (_fmt(now),))
        except Exception:  # noqa: BLE001
            logger.debug("清理过期请求序号失败", exc_info=True)


def _lookup_session(raw_session: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    th = crypto.token_hash(raw_session)
    sess = _q1(
        "SELECT id, session_hash, user_id, device_id, epoch, activated_at, "
        "remember_requested, scheme, idle_expires_at, absolute_expires_at, revoked_at, "
        "revoke_reason FROM jac_auth_session WHERE session_hash=%s",
        (th,),
    )
    if not sess:
        return None, None
    user = _row_by_id(int(sess["user_id"]))
    return sess, user


def _authenticate_request_impl(
    raw_session: str, *, method: str, path: str, query: str, headers: Any,
    scheme: str, ip: str = "",
) -> AuthContext:
    if not raw_session:
        raise unauthorized("请先登录", detail={"reason": "missing"})
    sess, user = _lookup_session(raw_session)
    if not sess:
        raise unauthorized("会话已失效，请重新登录", detail={"reason": "session_expired"})
    if not user:
        raise unauthorized("会话已失效，请重新登录", detail={"reason": "session_expired"})

    pending = sess.get("activated_at") is None
    user_active = _user_active_header(headers)
    session_scheme = str(sess.get("scheme") or "https").strip().lower()
    is_http = str(scheme or "").strip().lower() == "http"
    if is_http:
        # HTTP 明文模式不校验设备私钥签名；HTTPS 会话不允许降级到 HTTP 使用。
        if session_scheme != "http":
            raise unauthorized("请使用 HTTPS 访问该会话",
                               detail={"reason": "scheme_mismatch"})
    else:
        # HTTPS 请求保持原有设备签名校验；HTTP 登录产生的会话不能直接升级到 HTTPS。
        if session_scheme == "http":
            raise unauthorized("请重新登录", detail={"reason": "session_expired"})
        device = _device_row(int(user["id"]), str(sess["device_id"]))
        if not device:
            raise unauthorized("设备校验失败", detail={"reason": "device_mismatch"})

        try:
            _verify_signed_request(
                device, method=method, path=path, query=query, headers=headers,
                now=_utcnow(), allow_pending=pending,
            )
        except ProofError as exc:
            _audit("request_rejected", user_id=int(user["id"]),
                   username=str(user.get("username") or ""), ip=ip, detail=exc.reason)
            msg = "请求校验失败，请刷新页面后重试" if exc.reason != "replay" else "请求已失效，请勿重复提交"
            raise unauthorized(msg, detail={"reason": exc.reason}) from exc

    now = _utcnow()
    # 先判账号状态/有效期：管理员禁用或修改有效期时会吊销会话并递增 session_epoch，
    # 若先比较 epoch 会把真实原因（user_disabled / account_expired）吞成 session_replaced。
    if int(user.get("status") or 0) != 1:
        raise unauthorized("账号已被禁用，请联系管理员", detail={"reason": "user_disabled"})
    acc_exp = _parse_dt(user.get("account_expires_at"))
    if acc_exp and acc_exp <= now:
        raise unauthorized("账号已过期，请联系管理员", detail={"reason": "account_expired"})
    change_required, change_reason = password_policy.password_requires_change(user, now)
    if change_reason == "temp_password_expired":
        raise unauthorized("临时密码已过期，请联系管理员重置",
                           detail={"reason": "temp_password_expired"})
    if int(user.get("session_epoch") or 0) != int(sess.get("epoch") or 0):
        raise unauthorized("账号已在其他设备登录，当前会话已失效",
                           detail={"reason": "session_replaced"})
    if sess.get("revoked_at") is not None:
        if str(sess.get("revoke_reason") or "") == "session_replaced":
            raise unauthorized("账号已在其他设备登录，当前会话已失效",
                               detail={"reason": "session_replaced"})
        raise unauthorized("会话已失效，请重新登录", detail={"reason": "session_expired"})
    absolute = _parse_dt(sess.get("absolute_expires_at"))
    idle = _parse_dt(sess.get("idle_expires_at"))
    if not absolute or not idle or absolute <= now or idle <= now:
        revoke_reason = "absolute_timeout" if (absolute and absolute <= now) else "idle_timeout"
        try:
            dao_base.execute(
                "UPDATE jac_auth_session SET revoked_at=%s, revoke_reason=%s "
                "WHERE id=%s AND revoked_at IS NULL",
                (_fmt(now), revoke_reason, int(sess["id"])),
            )
        except Exception:  # noqa: BLE001
            logger.debug("标记过期会话失败", exc_info=True)
        raise unauthorized("会话已超时，请重新登录", detail={"reason": "session_expired"})

    rotated: str | None = None
    if not pending:
        cfg = _config()
        new_idle = _fmt(min(
            now + timedelta(seconds=int(cfg["idle_ttl_seconds"])), absolute,
        ))
        # 通道升级（例如开发环境从 HTTP 切到 HTTPS）时重新生成会话标识。
        new_scheme = str(sess.get("scheme") or "https")
        if scheme == "https" and new_scheme != "https":
            rotated = crypto.new_token()
            if user_active:
                dao_base.execute(
                    "UPDATE jac_auth_session SET session_hash=%s, scheme='https', "
                    "last_seen_at=%s, idle_expires_at=%s WHERE id=%s AND revoked_at IS NULL",
                    (crypto.token_hash(rotated), _fmt(now), new_idle, int(sess["id"])),
                )
            else:
                dao_base.execute(
                    "UPDATE jac_auth_session SET session_hash=%s, scheme='https' "
                    "WHERE id=%s AND revoked_at IS NULL",
                    (crypto.token_hash(rotated), int(sess["id"])),
                )
        elif user_active:
            try:
                dao_base.execute(
                    "UPDATE jac_auth_session SET last_seen_at=%s, idle_expires_at=%s "
                    "WHERE id=%s AND revoked_at IS NULL",
                    (_fmt(now), new_idle, int(sess["id"])),
                )
            except Exception:  # noqa: BLE001
                logger.debug("更新会话活跃时间失败", exc_info=True)

    return AuthContext(
        user=user_dto(user), user_id=int(user["id"]), session_id=int(sess["id"]),
        session_hash=str(sess["session_hash"]), device_id=str(sess["device_id"]),
        epoch=int(sess["epoch"]), pending=pending, rotated_session=rotated,
        remember_requested=bool(sess.get("remember_requested")),
        password_change_required=bool(change_required),
        password_change_reason=change_reason,
    )


def authenticate_request(raw_session: str, *, method: str, path: str, query: str,
                         headers: Any, scheme: str, ip: str = "") -> AuthContext:
    try:
        return _authenticate_request_impl(
            raw_session, method=method, path=path, query=query, headers=headers,
            scheme=scheme, ip=ip,
        )
    except ApiError as exc:
        reason = "denied"
        if isinstance(exc.detail, dict):
            reason = str(exc.detail.get("reason") or reason)
        try:
            from core import audit_log
            from core.trace import new_trace_id

            audit_log.emit(
                "session.denied", "blocked", actor=None,
                request_id=new_trace_id(), route=f"{str(method).upper()} {path}",
                reason=reason,
            )
        except Exception:  # noqa: BLE001
            pass
        raise


# ============================================================
# 自动登录（令牌轮换 + 重用检测）
# ============================================================
def _auto_login_impl(raw_remember: str, *, method: str, path: str, query: str,
               headers: Any, ip: str = "", scheme: str = "https") -> dict[str, Any]:
    if not raw_remember:
        raise unauthorized("自动登录已失效，请重新登录",
                           detail={"reason": "remember_missing"})
    th = crypto.token_hash(raw_remember)
    token = _q1(
        "SELECT id, token_hash, family_id, user_id, device_id, expires_at, used_at, revoked_at "
        "FROM jac_auth_remember WHERE token_hash=%s",
        (th,),
    )
    if not token:
        raise unauthorized("自动登录已失效，请重新登录",
                           detail={"reason": "remember_invalid"})
    user_id = int(token["user_id"])
    if str(scheme or "").strip().lower() != "http":
        device = _device_row(user_id, str(token["device_id"]))
        if not device or str(device.get("status") or "") != "active":
            raise unauthorized("设备未受信任，请重新登录", detail={"reason": "device_inactive"})
        try:
            _verify_signed_request(device, method=method, path=path, query=query,
                                   headers=headers, now=_utcnow())
        except ProofError as exc:
            raise unauthorized("自动登录校验失败，请重新登录",
                               detail={"reason": exc.reason}) from exc

    cfg = _config()
    now = _utcnow()
    reused = False
    out: dict[str, Any] = {}
    try:
        with dao_base.transaction() as cur:
            _lock_global_session_guard(cur, now)
            cur.execute(
                "SELECT id, family_id, user_id, device_id, expires_at, used_at, revoked_at "
                "FROM jac_auth_remember WHERE id=%s FOR UPDATE",
                (int(token["id"]),),
            )
            row = cur.fetchone()
            if not row or row.get("revoked_at") is not None:
                reused = True
                cur.execute(
                    "UPDATE jac_auth_remember SET revoked_at=%s "
                    "WHERE family_id=%s AND revoked_at IS NULL",
                    (_fmt(now), str(token.get("family_id") or "")),
                )
                cur.execute(
                    "UPDATE jac_user SET session_epoch=session_epoch+1, updated_at=%s WHERE id=%s",
                    (_fmt(now), user_id),
                )
                cur.execute(
                    "UPDATE jac_auth_session SET revoked_at=%s, revoke_reason='remember_reuse' "
                    "WHERE user_id=%s AND revoked_at IS NULL",
                    (_fmt(now), user_id),
                )
            elif row.get("used_at") is not None:
                reused = True
                cur.execute(
                    "UPDATE jac_auth_remember SET revoked_at=%s "
                    "WHERE family_id=%s AND revoked_at IS NULL",
                    (_fmt(now), str(row["family_id"])),
                )
                cur.execute(
                    "UPDATE jac_user SET session_epoch=session_epoch+1, updated_at=%s WHERE id=%s",
                    (_fmt(now), user_id),
                )
                cur.execute(
                    "UPDATE jac_auth_session SET revoked_at=%s, revoke_reason='remember_reuse' "
                    "WHERE user_id=%s AND revoked_at IS NULL",
                    (_fmt(now), user_id),
                )
            else:
                expires_at = _parse_dt(row.get("expires_at"))
                if not expires_at or expires_at <= now:
                    raise unauthorized("自动登录已过期，请重新登录",
                                       detail={"reason": "remember_expired"})
                cur.execute(
                    f"SELECT {_USER_COLS} FROM jac_user WHERE id=%s FOR UPDATE",
                    (user_id,),
                )
                user = cur.fetchone()
                if not user or int(user.get("status") or 0) != 1:
                    raise unauthorized("账号不可用，请联系管理员",
                                       detail={"reason": "user_disabled"})
                acc_exp = _parse_dt(user.get("account_expires_at"))
                if acc_exp and acc_exp <= now:
                    raise unauthorized("账号已过期，请联系管理员",
                                       detail={"reason": "account_expired"})
                temp_exp = _parse_dt(user.get("temp_password_expires_at"))
                if int(user.get("must_change_password") or 0) == 1 and temp_exp and temp_exp <= now:
                    raise unauthorized("临时密码已过期，请联系管理员重置",
                                       detail={"reason": "temp_password_expired"})
                device_id = str(row["device_id"])
                max_sessions = _max_sessions_for_user(user_id)
                revoke_rows, kept_devices = _plan_session_revocations(
                    cur, user_id=user_id, device_id=device_id,
                    max_sessions=max_sessions, now=now,
                )
                global_limit = int(cfg["max_total_sessions"])
                global_active = _count_live_sessions(cur, now)
                if global_active - len(revoke_rows) + 1 > global_limit:
                    raise _SessionLimitExceeded(global_limit, global_active)
                epoch = int(user.get("session_epoch") or 0)
                cur.execute(
                    "UPDATE jac_user SET last_login_at=%s, updated_at=%s WHERE id=%s",
                    (_fmt(now), _fmt(now), user_id),
                )
                _apply_session_revocations(cur, revoke_rows, now)
                revoked_devices = {
                    str(r.get("device_id") or "") for r in revoke_rows
                    if str(r.get("device_id") or "") != device_id
                }
                for dev_id in revoked_devices:
                    cur.execute(
                        "DELETE FROM jac_auth_remember WHERE user_id=%s AND device_id=%s",
                        (user_id, dev_id),
                    )
                cur.execute(
                    "UPDATE jac_auth_remember SET used_at=%s WHERE id=%s",
                    (_fmt(now), int(row["id"])),
                )
                new_remember = _new_remember_row(
                    cur, user_id=user_id, device_id=device_id,
                    family_id=str(row["family_id"]), expires_at=expires_at, now=now,
                )
                new_session, _ = _new_session_row(
                    cur, user_id=user_id, device_id=device_id, epoch=epoch,
                    activated=True, remember_flag=True, scheme=scheme,
                    ip=ip, ua=_header(headers, "user-agent"), now=now,
                    ttl=int(cfg["idle_ttl_seconds"]),
                    absolute_ttl=int(cfg["absolute_ttl_seconds"]),
                )
                cur.execute(
                    "UPDATE jac_auth_remember SET replaced_by_hash=%s WHERE id=%s",
                    (crypto.token_hash(new_remember), int(row["id"])),
                )
                out = {
                    "user": user_dto(user), "sessionCookie": new_session,
                    "rememberCookie": new_remember,
                    "sessionPolicy": session_policy(),
                    "expiresAt": fmt_time(now + timedelta(seconds=int(cfg["absolute_ttl_seconds"]))),
                }
    except _SessionLimitExceeded as exc:
        _audit_session_limit("global_session_limit", exc.limit, exc.active)
        raise rate_limited("当前系统登录会话已达上限，请稍后重试",
                           detail={"reason": "global_session_limit"}) from exc
    if reused:
        _audit("remember_reuse", user_id=user_id, ip=ip, detail="family revoked")
        raise unauthorized("自动登录已失效，请重新登录",
                           detail={"reason": "remember_reuse"})
    _audit("auto_login", user_id=user_id, ip=ip, detail="rotated")
    return out


def auto_login(raw_remember: str, *, method: str, path: str, query: str,
               headers: Any, ip: str = "", scheme: str = "https") -> dict[str, Any]:
    try:
        return _auto_login_impl(
            raw_remember, method=method, path=path, query=query,
            headers=headers, ip=ip, scheme=scheme,
        )
    except ApiError as exc:
        reason = "denied"
        if isinstance(exc.detail, dict):
            reason = str(exc.detail.get("reason") or reason)
        try:
            from core import audit_log

            audit_log.emit("auth.auto_login", "failure", actor=None,
                           route=f"{str(method).upper()} {path}", reason=reason)
        except Exception:  # noqa: BLE001
            pass
        raise


# ============================================================
# 退出
# ============================================================
def logout(raw_session: str = "", raw_remember: str = "", *, ip: str = "",
           keep_remember: bool = False) -> bool:
    """退出当前登录。

    ``keep_remember=True`` 用于闲置超时等会话结束场景：只吊销会话并保留
    30 天自动登录令牌；主动退出保持默认值，连同自动登录令牌一起删除。
    """
    now = _utcnow()
    removed = False
    session_hash = crypto.token_hash(raw_session) if raw_session else ""
    remember_hash = crypto.token_hash(raw_remember) if raw_remember else ""
    with dao_base.transaction() as cur:
        uid = None
        if session_hash:
            cur.execute(
                "SELECT user_id FROM jac_auth_session WHERE session_hash=%s FOR UPDATE",
                (session_hash,),
            )
            row = cur.fetchone()
            if row:
                uid = int(row["user_id"])
        if uid is None and remember_hash:
            cur.execute(
                "SELECT user_id FROM jac_auth_remember WHERE token_hash=%s FOR UPDATE",
                (remember_hash,),
            )
            row = cur.fetchone()
            if row:
                uid = int(row["user_id"])
        if uid is not None:
            cur.execute("UPDATE jac_user SET session_epoch=session_epoch+1, updated_at=%s "
                        "WHERE id=%s", (_fmt(now), uid))
            cur.execute("DELETE FROM jac_auth_session WHERE user_id=%s", (uid,))
            if not keep_remember:
                cur.execute("DELETE FROM jac_auth_remember WHERE user_id=%s", (uid,))
            removed = True
        else:
            if session_hash:
                cur.execute("DELETE FROM jac_auth_session WHERE session_hash=%s", (session_hash,))
            if remember_hash and not keep_remember:
                cur.execute("DELETE FROM jac_auth_remember WHERE token_hash=%s", (remember_hash,))
            removed = bool(session_hash or (remember_hash and not keep_remember))
    if removed:
        _audit("logout", user_id=uid, ip=ip)
    return removed


def session_still_valid(session_id: int, epoch: int) -> bool:
    """供长连接/流式响应定期复核；被踢或超时后停止继续输出。"""
    now = _utcnow()
    sess = _q1(
        "SELECT id, user_id, epoch, revoked_at, idle_expires_at, absolute_expires_at "
        "FROM jac_auth_session WHERE id=%s",
        (int(session_id),),
    )
    if not sess or sess.get("revoked_at") is not None:
        return False
    if int(sess.get("epoch") or 0) != int(epoch):
        return False
    idle = _parse_dt(sess.get("idle_expires_at"))
    absolute = _parse_dt(sess.get("absolute_expires_at"))
    if not idle or not absolute or idle <= now or absolute <= now:
        return False
    user = _q1(
        f"SELECT {_USER_COLS} FROM jac_user WHERE id=%s",
        (int(sess["user_id"]),),
    )
    if not user or int(user.get("status") or 0) != 1:
        return False
    if int(user.get("session_epoch") or 0) != int(epoch):
        return False
    acc_exp = _parse_dt(user.get("account_expires_at"))
    if acc_exp and acc_exp <= now:
        return False
    required, reason = password_policy.password_requires_change(user, now)
    if reason == "temp_password_expired":
        return False
    return not required


def sweep_expired_sessions(now: datetime | None = None) -> dict[str, int]:
    """回收已过期的会话/令牌；由周期任务调用，也可在测试中直接调用。"""
    now = now or _utcnow()
    result = {
        "absolute": 0, "idle": 0, "pendingDeleted": 0,
        "rememberDeleted": 0, "nonceDeleted": 0,
    }
    try:
        with dao_base.transaction() as cur:
            cur.execute(
                "UPDATE jac_auth_session SET revoked_at=%s, revoke_reason='absolute_timeout' "
                "WHERE revoked_at IS NULL AND absolute_expires_at <= %s",
                (_fmt(now), _fmt(now)),
            )
            result["absolute"] = max(0, int(getattr(cur, "rowcount", 0) or 0))
            cur.execute(
                "UPDATE jac_auth_session SET revoked_at=%s, revoke_reason='idle_timeout' "
                "WHERE revoked_at IS NULL AND idle_expires_at <= %s",
                (_fmt(now), _fmt(now)),
            )
            result["idle"] = max(0, int(getattr(cur, "rowcount", 0) or 0))
            cur.execute(
                "DELETE FROM jac_auth_session WHERE activated_at IS NULL "
                "AND revoked_at IS NOT NULL AND revoked_at < %s",
                (_fmt(now - timedelta(hours=1)),),
            )
            result["pendingDeleted"] = max(0, int(getattr(cur, "rowcount", 0) or 0))
            cur.execute(
                "DELETE FROM jac_auth_remember WHERE expires_at <= %s "
                "OR (revoked_at IS NOT NULL AND revoked_at < %s)",
                (_fmt(now), _fmt(now - timedelta(days=1))),
            )
            result["rememberDeleted"] = max(0, int(getattr(cur, "rowcount", 0) or 0))
            cur.execute(
                "DELETE FROM jac_auth_nonce WHERE expires_at <= %s",
                (_fmt(now),),
            )
            result["nonceDeleted"] = max(0, int(getattr(cur, "rowcount", 0) or 0))
        total = result["absolute"] + result["idle"]
        if total:
            try:
                from core import audit_log  # noqa: PLC0415

                audit_log.emit("session.expired", "success", details={"count": total})
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        logger.warning("清理过期会话失败", exc_info=False)
    return result


def get_user(user_id: int) -> dict[str, Any] | None:
    row = _row_by_id(user_id)
    return user_dto(row) if row else None


# ============================================================
# 引导管理员
# ============================================================
def ensure_bootstrap_admin() -> dict[str, Any]:
    """按环境变量引导系统管理员（可选，无默认口令/无自动账号）。"""
    username = (os.environ.get("JAC_AUTH_BOOTSTRAP_USER") or "").strip()
    password = os.environ.get("JAC_AUTH_BOOTSTRAP_PASSWORD") or ""
    if not username or not password:
        return {"ok": True, "skipped": True}
    try:
        username = validate_username(username)
        password_policy.validate_password(
            password, {"username": username, "display_name": username}, "sysadmin"
        )
        existing = _row_by_username(username)
        if existing:
            return {"ok": True, "created": False, "username": username}
        now = _utcnow()
        cfg = _config()
        user_uid = new_user_uid()
        password_exp = password_policy.expiry_at(now, "sysadmin")
        temp_exp = now + timedelta(seconds=int(cfg["temp_password_ttl_seconds"]))
        dao_base.execute(
            "INSERT INTO jac_user "
            "(user_uid, username, username_norm, password_hash, display_name, role, status, "
            " account_expires_at, must_change_password, temp_password_expires_at, "
            " password_changed_at, password_expires_at, session_epoch, failed_attempts, "
            " locked_until, last_login_at, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, 'sysadmin', 1, %s, 1, %s, %s, %s, 0, 0, NULL, NULL, %s, %s)",
            (user_uid, username, _norm_username(username), hash_password(password),
             username, _fmt(password_exp), _fmt(temp_exp), _fmt(now), _fmt(password_exp),
             _fmt(now), _fmt(now)),
        )
        _audit("bootstrap_admin_created", username=username, detail=f"uid={user_uid[:12]}")
        logger.info("已创建引导系统管理员账号 | username=%s", username)
        return {"ok": True, "created": True, "username": username}
    except ApiError as exc:
        logger.warning("引导管理员账号配置无效 | %s", exc.message)
        return {"ok": False, "error": exc.message}
    except Exception as exc:  # noqa: BLE001
        logger.warning("引导管理员账号创建失败 | %s: %s", type(exc).__name__, exc)
        return {"ok": False, "error": str(exc)}
