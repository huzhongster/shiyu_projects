# -*- coding: utf-8 -*-
"""services.password_policy —— 密码复杂度、历史、有效期与临时密码。"""
from __future__ import annotations

import re
import secrets
import string
from datetime import datetime, timedelta
from typing import Any

from core.api_errors import bad_param
from core.permissions import is_privileged_role, normalize_role
from services.auth_settings import get_config

_COMMON = {
    "password", "password1", "password123", "CHANGE_ME78", "CHANGE_ME789",
    "qwerty123", "admin123", "abc12345", "11111111", "88888888",
}
_SPECIAL = "@#$%^&*!+-_=?"
_AMBIGUOUS_SAFE = True


def min_length_for(role: Any) -> int:
    cfg = get_config()
    return int(cfg["privileged_password_min_length"] if is_privileged_role(role)
               else cfg["password_min_length"])


def expire_days_for(role: Any) -> int:
    cfg = get_config()
    return int(cfg["privileged_password_expire_days"] if is_privileged_role(role)
               else cfg["password_expire_days"])


def expiry_at(changed_at: datetime, role: Any) -> datetime:
    return changed_at + timedelta(days=expire_days_for(role))


def _birthday_tokens(value: Any) -> list[str]:
    if value is None:
        return []
    try:
        if hasattr(value, "strftime"):
            dt = value
        else:
            text = str(value).strip().replace("/", "-")
            dt = datetime.strptime(text[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return []
    return [
        dt.strftime("%Y%m%d"), dt.strftime("%Y-%m-%d"),
        dt.strftime("%m%d"), dt.strftime("%m-%d"),
        dt.strftime("%d%m"), dt.strftime("%d-%m"),
    ]


def _personal_tokens(user: dict[str, Any]) -> list[str]:
    tokens: list[str] = []
    username = str(user.get("username") or "").strip().lower()
    display = str(user.get("display_name") or user.get("displayName") or "").strip().lower()
    email = str(user.get("email") or "").strip().lower()
    phone = re.sub(r"\D", "", str(user.get("phone") or ""))
    if username:
        tokens.append(username)
    if display and len(display) >= 2:
        tokens.append(display)
    if "@" in email:
        local = email.split("@", 1)[0]
        if len(local) >= 3:
            tokens.append(local)
    if len(phone) >= 8:
        tokens.append(phone)
    tokens.extend(t for t in _birthday_tokens(user.get("birthday")) if len(t) >= 4)
    return tokens


def validate_password(password: str, user: dict[str, Any] | None, role: Any = None,
                      *, field: str = "密码") -> str:
    """按角色和个人信息校验证码；不满足时抛 400 ApiError。"""
    pwd = str(password or "")
    if len(pwd) > 128:
        raise bad_param(f"{field}长度不能超过 128 位")
    effective_role = role or (user or {}).get("role")
    least = min_length_for(effective_role)
    if len(pwd) < least:
        kind = "特权账号" if is_privileged_role(effective_role) else "账号"
        raise bad_param(f"{kind}{field}至少需要 {least} 位")
    classes = sum([
        any(ch.isupper() for ch in pwd),
        any(ch.islower() for ch in pwd),
        any(ch.isdigit() for ch in pwd),
        any(not ch.isalnum() for ch in pwd),
    ])
    if classes < 2:
        raise bad_param(f"{field}至少包含大写字母、小写字母、数字、特殊字符中的两种")
    low = pwd.lower()
    if low in _COMMON:
        raise bad_param(f"{field}过于常见，请更换")
    if user:
        for token in _personal_tokens(user):
            if token and (token in low or low in token):
                raise bad_param(f"{field}不能包含用户名、显示名、邮箱、手机号或生日等个人信息")
    return pwd


def generate_temp_password(role: Any) -> str:
    """生成满足该角色策略的高熵临时密码。"""
    length = max(16, min_length_for(role))
    alphabet = string.ascii_letters + string.digits + _SPECIAL
    while True:
        pwd = "".join(secrets.choice(alphabet) for _ in range(length))
        try:
            validate_password(pwd, None, role, field="临时密码")
            return pwd
        except Exception:
            continue


def history_conflict(user_id: int, current_hash: str, new_password: str) -> bool:
    from services import auth as auth_service  # 延迟导入，避免循环

    if current_hash and auth_service.verify_password(new_password, current_hash):
        return True
    cfg = get_config()
    limit = int(cfg["password_history"])
    from dao import base as db

    items = db.query(
        "SELECT password_hash FROM jac_user_password_history WHERE user_id=%s "
        "ORDER BY changed_at DESC, id DESC LIMIT %s",
        (int(user_id), limit),
    )
    return any(auth_service.verify_password(new_password, str(r.get("password_hash") or ""))
               for r in items)


def record_history(user_id: int, old_hash: str, when: datetime) -> None:
    if not old_hash:
        return
    from dao import base as db

    db.execute(
        "INSERT INTO jac_user_password_history (user_id, password_hash, changed_at) "
        "VALUES (%s, %s, %s)",
        (int(user_id), old_hash, when.strftime("%Y-%m-%d %H:%M:%S")),
    )


def password_requires_change(user: dict[str, Any], now: datetime) -> tuple[bool, str]:
    if int(user.get("must_change_password") or 0) == 1:
        temp_exp = user.get("temp_password_expires_at")
        if hasattr(temp_exp, "year") and temp_exp and temp_exp <= now:
            return True, "temp_password_expired"
        return True, "must_change_password"
    expires = user.get("password_expires_at")
    if expires is None or (hasattr(expires, "year") and expires <= now):
        return True, "password_expired"
    return False, ""
