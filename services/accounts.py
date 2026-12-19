# -*- coding: utf-8 -*-
"""services.accounts —— 账号开通/审批/有效期、改密、找回与管理员重置。"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any

from core.api_errors import bad_param, conflict, not_found, unauthorized
from core.permissions import ROLES, is_privileged_role, normalize_role
from dao import base as db
from services import auth_crypto as crypto
from services import notifications, password_policy, verification
from services.auth_settings import get_config

logger = logging.getLogger("jac_s800.accounts")


def _auth():
    from services import auth

    return auth


def _now() -> datetime:
    return _auth()._utcnow()


def _fmt(dt: datetime | None) -> str | None:
    return _auth()._fmt(dt)


def _parse(value: Any) -> datetime | None:
    return _auth()._parse_dt(value)


def _row_by_uid(uid: str) -> dict[str, Any] | None:
    return db.query_one(
        f"SELECT {_auth()._USER_COLS} FROM jac_user WHERE user_uid=%s",
        (str(uid or "").strip(),),
    )


def _row_by_id(user_id: int) -> dict[str, Any] | None:
    return _auth()._row_by_id(int(user_id))


def _as_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _contact_channel(user: dict[str, Any], preferred: str | None = None) -> tuple[str, str] | None:
    email = str(user.get("email") or "").strip()
    phone = str(user.get("phone") or "").strip()
    order = [preferred] if preferred in ("email", "sms") else ["email", "sms"]
    if preferred is None:
        order = ["email", "sms"]
    for ch in order:
        if ch == "email" and email and notifications.email_configured():
            return "email", email
        if ch == "sms" and phone and notifications.sms_configured():
            return "sms", phone
    return None


def _invalidate_user(cur, user_id: int, now: datetime) -> None:
    cur.execute(
        "UPDATE jac_user SET session_epoch=session_epoch+1, updated_at=%s WHERE id=%s",
        (_fmt(now), int(user_id)),
    )
    cur.execute(
        "UPDATE jac_auth_session SET revoked_at=%s WHERE user_id=%s AND revoked_at IS NULL",
        (_fmt(now), int(user_id)),
    )
    cur.execute("DELETE FROM jac_auth_remember WHERE user_id=%s", (int(user_id),))


def _insert_user_uid(cur, username: str, username_norm: str, *,
                     password_hash: str, display_name: str, role: str, status: int,
                     now: datetime) -> tuple[int, str]:
    for _ in range(5):
        uid = _auth().new_user_uid()
        try:
            cur.execute(
                "INSERT INTO jac_user (user_uid, username, username_norm, password_hash, "
                "display_name, role, status, session_epoch, failed_attempts, created_at, updated_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,0,0,%s,%s)",
                (uid, username, username_norm, password_hash, display_name, role, status,
                 _fmt(now), _fmt(now)),
            )
            cur.execute("SELECT id FROM jac_user WHERE user_uid=%s", (uid,))
            row = cur.fetchone()
            return int(row["id"]), uid
        except Exception as exc:  # noqa: BLE001
            if "duplicate" in str(exc).lower() and "user_uid" in str(exc).lower():
                continue
            raise
    raise RuntimeError("无法生成唯一用户 ID")


def _audit(event: str, *, actor: dict[str, Any] | None = None,
           target: dict[str, Any] | None = None, detail: str = "",
           changed: list[str] | None = None, outcome: str = "success",
           reason: str | None = None) -> None:
    try:
        from core import audit_log

        audit_log.emit(
            f"account.{event}" if not event.startswith("auth.") else event,
            outcome,
            actor=(actor or {}).get("user_uid") or (actor or {}).get("userUid"),
            target=(target or {}).get("user_uid"),
            details={"changed": changed} if changed else None,
            reason=reason or event,
        )
    except Exception:  # noqa: BLE001
        pass


def _user_dto(row: dict[str, Any]) -> dict[str, Any]:
    dto = _auth().user_dto(row)
    dto["status"] = int(row.get("status") or 0)
    return dto


# ============================================================
# 管理员：开通 / 查询 / 更新 / 解锁 / 重置
# ============================================================
def list_users(*, keyword: str | None = None, role: str | None = None,
               status: int | None = None, page: int = 1, page_size: int = 50) -> dict[str, Any]:
    where = ["1=1"]
    params: list[Any] = []
    if keyword:
        where.append("(username LIKE %s OR display_name LIKE %s OR email LIKE %s OR phone LIKE %s)")
        k = f"%{keyword}%"
        params.extend([k, k, k, k])
    if role:
        where.append("role=%s")
        params.append(normalize_role(role))
    if status is not None:
        where.append("status=%s")
        params.append(int(status))
    clause = " AND ".join(where)
    total = int(db.scalar(f"SELECT COUNT(*) AS n FROM jac_user WHERE {clause}", params, 0) or 0)
    page = max(1, int(page or 1))
    size = max(1, min(int(page_size or 50), 200))
    rows = db.query(
        f"SELECT {_auth()._USER_COLS} FROM jac_user WHERE {clause} "
        "ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        params + [size, (page - 1) * size],
    )
    return {"items": [_user_dto(r) for r in rows], "total": total, "page": page, "pageSize": size}


def get_account(uid: str) -> dict[str, Any]:
    row = _row_by_uid(uid)
    if not row:
        raise not_found("账号不存在")
    return _user_dto(row)


def create_account(*, username: str, display_name: str, role: str,
                   account_expires_at: Any, email: str | None, phone: str | None,
                   birthday: Any, actor: dict[str, Any]) -> dict[str, Any]:
    a = _auth()
    username = a.validate_username(username)
    role = normalize_role(role)
    if role not in ROLES:
        raise bad_param("无效的角色")
    expires = _as_dt(account_expires_at)
    now = _now()
    if not expires or expires <= now:
        raise bad_param("必须设置晚于当前时间的账号有效期")
    if a._row_by_username(username):
        raise conflict("用户名已存在")
    display = str(display_name or "").strip()[:64] or username
    contact = {"username": username, "display_name": display, "email": email or "",
               "phone": phone or "", "birthday": birthday}
    temp = password_policy.generate_temp_password(role)
    cfg = get_config()
    temp_exp = now + timedelta(seconds=int(cfg["temp_password_ttl_seconds"]))
    pw_exp = password_policy.expiry_at(now, role)
    with db.transaction() as cur:
        user_id, uid = _insert_user_uid(
            cur, username, a._norm_username(username),
            password_hash=a.hash_password(temp), display_name=display,
            role=role, status=1, now=now,
        )
        cur.execute(
            "UPDATE jac_user SET account_expires_at=%s, must_change_password=1, "
            "temp_password_expires_at=%s, password_changed_at=%s, password_expires_at=%s, "
            "email=%s, phone=%s, birthday=%s, updated_at=%s WHERE id=%s",
            (_fmt(expires), _fmt(temp_exp), _fmt(now), _fmt(pw_exp),
             str(email or "").strip() or None, str(phone or "").strip() or None,
             _fmt(_as_dt(birthday))[:10] if birthday else None, _fmt(now), user_id),
        )
    row = _row_by_id(user_id)
    sent = None
    channel = _contact_channel(row or {})
    if channel:
        try:
            hours = max(1, int(cfg["temp_password_ttl_seconds"]) // 3600)
            notifications.send_temp_password(channel[0], channel[1], temp, role=role,
                                             expires_in_hours=hours)
            sent = {"channel": channel[0], "destination": notifications.mask_destination(channel[0], channel[1])}
        except notifications.NotificationError:
            sent = None
    _audit("account_created", actor=actor, target=row,
           changed=["username", "role", "account_expires_at"])
    result = {"user": _user_dto(row or {}), "mustChangePassword": True,
              "delivery": sent}
    if not sent:
        # 未配置通知通道时，只向系统管理员返回一次随机初始密码
        result["initialPassword"] = temp
    return result


def update_account(uid: str, payload: dict[str, Any], *, actor: dict[str, Any]) -> dict[str, Any]:
    row = _row_by_uid(uid)
    if not row:
        raise not_found("账号不存在")
    now = _now()
    new_role = normalize_role(payload.get("role")) if payload.get("role") else normalize_role(row.get("role"))
    if new_role not in ROLES:
        raise bad_param("无效的角色")
    new_status = int(payload.get("status")) if payload.get("status") is not None else int(row.get("status") or 1)
    if new_status not in (0, 1, 2):
        raise bad_param("无效的账号状态")
    expires = _as_dt(payload.get("accountExpiresAt")) if "accountExpiresAt" in payload else _parse(row.get("account_expires_at"))
    if new_status == 1 and (not expires or expires <= now):
        raise bad_param("启用账号必须设置晚于当前时间的有效期")
    username = str(payload.get("username") or row.get("username") or "").strip()
    if username != row.get("username"):
        username = _auth().validate_username(username)
        other = _auth()._row_by_username(username)
        if other and int(other["id"]) != int(row["id"]):
            raise conflict("用户名已存在")
    role_changed = new_role != normalize_role(row.get("role"))
    status_changed = new_status != int(row.get("status") or 0)
    expiry_changed = _parse(row.get("account_expires_at")) != expires
    fields = {
        "username": username, "username_norm": _auth()._norm_username(username),
        "display_name": str(payload.get("displayName") or row.get("display_name") or username)[:64],
        "role": new_role, "status": new_status, "account_expires_at": _fmt(expires),
        "email": (payload.get("email") if "email" in payload else row.get("email")) or None,
        "phone": (payload.get("phone") if "phone" in payload else row.get("phone")) or None,
        "birthday": (_fmt(_as_dt(payload.get("birthday")))[:10]
                     if payload.get("birthday") else (_fmt(_parse(row.get("birthday")))[:10]
                     if row.get("birthday") else None)),
        "updated_at": _fmt(now),
    }
    extra_must = 0
    if role_changed and is_privileged_role(new_role):
        extra_must = 1  # 不知道旧密码明文，强制下一次登录设置符合特权策略的新密码
    with db.transaction() as cur:
        cur.execute(
            "UPDATE jac_user SET username=%s, username_norm=%s, display_name=%s, role=%s, "
            "status=%s, account_expires_at=%s, email=%s, phone=%s, birthday=%s, "
            "must_change_password=CASE WHEN %s=1 THEN 1 ELSE must_change_password END, "
            "password_expires_at=%s, updated_at=%s WHERE id=%s",
            (fields["username"], fields["username_norm"], fields["display_name"], fields["role"],
             fields["status"], fields["account_expires_at"], fields["email"], fields["phone"],
             fields["birthday"], extra_must,
             _fmt(password_policy.expiry_at(now, new_role)), _fmt(now), int(row["id"])),
        )
        if role_changed or status_changed or expiry_changed or "username" in payload:
            _invalidate_user(cur, int(row["id"]), now)
    updated = _row_by_id(int(row["id"]))
    allowed = {"role", "status", "accountExpiresAt", "displayName", "email", "phone",
               "birthday", "username"}
    _audit("account_updated", actor=actor, target=updated,
           changed=sorted(k for k in payload if k in allowed))
    return _user_dto(updated or row)


def unlock_account(uid: str, *, actor: dict[str, Any]) -> dict[str, Any]:
    row = _row_by_uid(uid)
    if not row:
        raise not_found("账号不存在")
    now = _now()
    with db.transaction() as cur:
        cur.execute("UPDATE jac_user SET failed_attempts=0, locked_until=NULL, updated_at=%s WHERE id=%s",
                    (_fmt(now), int(row["id"])))
        cur.execute("DELETE FROM jac_auth_throttle WHERE key_hash=%s",
                    (crypto.throttle_key("user", row.get("username_norm") or ""),))
    _audit("account_unlocked", actor=actor, target=row)
    return {"ok": True}


def admin_reset_password(uid: str, *, admin_password: str, reason: str,
                         actor: dict[str, Any]) -> dict[str, Any]:
    a = _auth()
    row = _row_by_uid(uid)
    if not row:
        raise not_found("账号不存在")
    actor_row = _row_by_id(int(actor.get("id") or 0))
    if not actor_row or not a.verify_password(admin_password, str(actor_row.get("password_hash") or "")):
        _audit("password_admin_reset", actor=actor_row, target=row, outcome="failure",
               reason="admin_reauth_failed")
        raise bad_param("管理员密码验证失败")
    if not str(reason or "").strip():
        raise bad_param("请填写重置原因或工单号")
    channel = _contact_channel(row)
    if not channel:
        raise bad_param("该账号未绑定可用联系方式或通知通道未配置")
    role = normalize_role(row.get("role"))
    temp = password_policy.generate_temp_password(role)
    cfg = get_config()
    now = _now()
    temp_exp = now + timedelta(seconds=int(cfg["temp_password_ttl_seconds"]))
    new_hash = a.hash_password(temp)
    with db.transaction() as cur:
        cur.execute(
            "UPDATE jac_user SET password_hash=%s, must_change_password=1, "
            "temp_password_expires_at=%s, password_changed_at=%s, password_expires_at=%s, "
            "failed_attempts=0, locked_until=NULL, updated_at=%s WHERE id=%s",
            (new_hash, _fmt(temp_exp), _fmt(now), _fmt(password_policy.expiry_at(now, role)),
             _fmt(now), int(row["id"])),
        )
        password_policy.record_history(int(row["id"]), str(row.get("password_hash") or ""), now)
        _invalidate_user(cur, int(row["id"]), now)
        notifications.send_temp_password(
            channel[0], channel[1], temp, role=role,
            expires_in_hours=max(1, int(cfg["temp_password_ttl_seconds"]) // 3600),
        )
    _audit("password_admin_reset", actor=actor_row, target=row,
           changed=["password"], reason="admin_reset")
    return {"ok": True, "sent": True, "channel": channel[0],
            "destination": notifications.mask_destination(channel[0], channel[1])}


# ============================================================
# 自助改密 / 找回
# ============================================================
def _apply_new_password(user: dict[str, Any], new_password: str, *, audit_event: str,
                        actor: dict[str, Any] | None = None, reason: str = "") -> dict[str, Any]:
    a = _auth()
    role = normalize_role(user.get("role"))
    password_policy.validate_password(new_password, user, role)
    if password_policy.history_conflict(int(user["id"]), str(user.get("password_hash") or ""), new_password):
        raise bad_param("新密码不能与当前密码或近期使用过的密码相同")
    now = _now()
    new_hash = a.hash_password(new_password)
    exp = password_policy.expiry_at(now, role)
    with db.transaction() as cur:
        cur.execute(
            "UPDATE jac_user SET password_hash=%s, must_change_password=0, "
            "temp_password_expires_at=NULL, password_changed_at=%s, password_expires_at=%s, "
            "updated_at=%s WHERE id=%s",
            (new_hash, _fmt(now), _fmt(exp), _fmt(now), int(user["id"])),
        )
        password_policy.record_history(int(user["id"]), str(user.get("password_hash") or ""), now)
        _invalidate_user(cur, int(user["id"]), now)
    _audit(audit_event, actor=actor or user, target=user, detail=reason)
    return {"ok": True, "reloginRequired": True}


def change_password(user_id: int, current_password: str, new_password: str,
                    *, confirm_password: str | None = None) -> dict[str, Any]:
    a = _auth()
    if confirm_password is not None and confirm_password != new_password:
        raise bad_param("两次输入的新密码不一致")
    user = _row_by_id(int(user_id))
    if not user:
        raise not_found("账号不存在")
    if not a.verify_password(current_password, str(user.get("password_hash") or "")):
        _audit("auth.password_changed", actor={"id": int(user["id"]), "user_uid": user.get("user_uid")},
               target=user, outcome="failure", reason="wrong_current_password")
        raise bad_param("当前密码错误")
    temp_exp = _parse(user.get("temp_password_expires_at"))
    if int(user.get("must_change_password") or 0) == 1 and temp_exp and temp_exp <= _now():
        raise bad_param("临时密码已过期，请联系管理员重置")
    return _apply_new_password(user, new_password, audit_event="password_changed")


def request_password_reset(username: str, *, ip: str = "") -> dict[str, Any]:
    if not (notifications.email_configured() or notifications.sms_configured()):
        raise notifications.NotificationError("邮件/短信通道均未配置，无法自助找回密码")
    username = str(username or "").strip()
    user = _auth()._row_by_username(username)
    channel_info = _contact_channel(user or {})
    if user and int(user.get("status") or 0) == 1 and channel_info:
        res = verification.request_code(
            purpose="reset_password", channel=channel_info[0], destination=channel_info[1],
            user_id=int(user["id"]), context={"kind": "reset"}, ip=ip,
        )
        return {"otpId": res["otpId"], "expiresIn": res["expiresIn"],
                "message": "如果账号存在且已绑定联系方式，验证码将发送到绑定邮箱或手机"}
    # 账号不存在/无联系方式/不可用时仍返回同样结构，避免枚举
    channel = "email" if notifications.email_configured() else "sms"
    res = verification.request_code(
        purpose="reset_password", channel=channel,
        destination=f"invalid-{crypto.hmac_hex('dummy', username)[:16]}@invalid.local"
        if channel == "email" else "00000000000",
        user_id=None, context={"kind": "dummy"}, ip=ip, send=False,
    )
    return {"otpId": res["otpId"], "expiresIn": res["expiresIn"],
            "message": "如果账号存在且已绑定联系方式，验证码将发送到绑定邮箱或手机"}


def verify_reset_code(otp_id: str, code: str) -> dict[str, Any]:
    res = verification.verify_code(otp_id, code, purpose="reset_password")
    if not res.get("user_id") or (res.get("context") or {}).get("kind") == "dummy":
        raise bad_param("验证码无效或已过期")
    token = verification.issue_action_token(
        purpose="reset_password", user_id=int(res["user_id"]), ttl_seconds=600,
    )
    return {"resetToken": token, "expiresIn": 600}


def reset_password(reset_token: str, new_password: str,
                   *, confirm_password: str | None = None) -> dict[str, Any]:
    if confirm_password is not None and confirm_password != new_password:
        raise bad_param("两次输入的新密码不一致")
    consumed = verification.consume_action_token(reset_token, purpose="reset_password")
    if not consumed or not consumed.get("user_id"):
        _audit("auth.password_self_reset", outcome="failure", reason="invalid_reset_token")
        raise bad_param("重置令牌无效或已过期")
    user = _row_by_id(int(consumed["user_id"]))
    if not user:
        raise bad_param("重置令牌无效或已过期")
    return _apply_new_password(user, new_password, audit_event="password_self_reset")


# ============================================================
# 注册：联系方式验证后待审批
# ============================================================
def request_registration(*, username: str, password: str, display_name: str,
                         email: str, phone: str, ip: str = "",
                         captcha_id: str = "", captcha_code: str = "") -> dict[str, Any]:
    a = _auth()
    if captcha_id or captcha_code:
        a._consume_captcha(captcha_id, captcha_code, account=username or "register", ip=ip)
    username = a.validate_username(username)
    display = str(display_name or "").strip()[:64] or username
    contact = {"username": username, "display_name": display, "email": email or "",
               "phone": phone or ""}
    password_policy.validate_password(password, contact, "supplier")
    email = str(email or "").strip()
    phone = str(phone or "").strip()
    if not email and not phone:
        raise bad_param("注册必须绑定邮箱或手机号")
    if a._row_by_username(username):
        raise conflict("用户名已存在")
    channel = None
    if email and notifications.email_configured():
        channel = ("email", email)
    elif phone and notifications.sms_configured():
        channel = ("sms", phone)
    if not channel:
        raise notifications.NotificationError("绑定联系方式对应的通知通道未配置")
    context = {**contact, "password_hash": a.hash_password(password)}
    res = verification.request_code(
        purpose="register", channel=channel[0], destination=channel[1],
        user_id=None, context=context, ip=ip,
    )
    return {"otpId": res["otpId"], "expiresIn": res["expiresIn"], "channel": channel[0]}


def verify_registration(otp_id: str, code: str) -> dict[str, Any]:
    a = _auth()
    res = verification.verify_code(otp_id, code, purpose="register")
    ctx = res.get("context") or {}
    username = str(ctx.get("username") or "").strip()
    password_hash = str(ctx.get("password_hash") or "")
    if not username or not password_hash:
        raise bad_param("注册验证失败，请重新申请")
    if a._row_by_username(username):
        raise conflict("用户名已存在")
    now = _now()
    display = str(ctx.get("display_name") or username)[:64]
    email = str(ctx.get("email") or "").strip() or None
    phone = str(ctx.get("phone") or "").strip() or None
    try:
        with db.transaction() as cur:
            user_id, uid = _insert_user_uid(
                cur, username, a._norm_username(username), password_hash=password_hash,
                display_name=display, role="supplier", status=2, now=now,
            )
            cur.execute(
                "UPDATE jac_user SET email=%s, phone=%s, password_changed_at=%s, "
                "password_expires_at=%s, updated_at=%s WHERE id=%s",
                (email, phone, _fmt(now), _fmt(password_policy.expiry_at(now, "supplier")),
                 _fmt(now), user_id),
            )
    except Exception as exc:  # noqa: BLE001
        if "duplicate" in str(exc).lower():
            raise conflict("用户名已存在") from exc
        raise
    _audit("registration_pending", target={"id": user_id, "username": username, "user_uid": uid},
           changed=["registration"])
    return {"ok": True, "pendingApproval": True, "username": username,
            "message": "注册信息已提交，需管理员审批并设置角色和账号有效期后启用"}


# ============================================================
# 默认账号清理
# ============================================================
def disable_legacy_defaults() -> dict[str, Any]:
    names = ("admin_demo", "123")
    now = _now()
    changed = 0
    for name in names:
        row = _auth()._row_by_username(name)
        if not row:
            continue
        if int(row.get("status") or 0) != 0:
            with db.transaction() as cur:
                cur.execute(
                    "UPDATE jac_user SET status=0, must_change_password=1, "
                    "account_expires_at=%s, updated_at=%s WHERE id=%s",
                    (_fmt(now - timedelta(seconds=1)), _fmt(now), int(row["id"])),
                )
                _invalidate_user(cur, int(row["id"]), now)
            _audit("legacy_default_disabled", target=row, changed=["status"])
            changed += 1
    return {"ok": True, "disabled": changed}
