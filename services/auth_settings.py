# -*- coding: utf-8 -*-
"""services.auth_settings —— 认证配置、Cookie 名称与可信代理判断。

认证配置保持“文件默认值 + 环境变量覆盖”，缓存一次；测试或运维需要
动态调整时调用 :func:`clear_config_cache`。生产环境必须显式提供
``JAC_AUTH_SECRET``，否则摘要与验证码密钥在每个进程各不相同。
"""
from __future__ import annotations

import json
import logging
import os
from functools import lru_cache
from typing import Any

logger = logging.getLogger("jac_s800.auth_settings")

COOKIE_SESSION = "__Host-jac_session"
COOKIE_REMEMBER = "__Host-jac_remember"
COOKIE_PENDING = "__Host-jac_pending"
# HTTP 明文访问使用非 __Host- 前缀、非 Secure 的独立 Cookie 名称，
# 与 HTTPS Cookie 隔离，避免浏览器在 HTTP 下拒绝 __Host-/Secure Cookie。
COOKIE_SESSION_HTTP = "jac_session_http"
COOKIE_REMEMBER_HTTP = "jac_remember_http"

_DEFAULTS: dict[str, Any] = {
    "pbkdf2_iterations": 200000,
    "captcha_ttl_seconds": 600,
    "captcha_length": 5,
    "captcha_max_failures": 5,
    "captcha_failure_window_seconds": 300,
    "captcha_lock_seconds": 900,
    "password_min_length": 8,
    "privileged_password_min_length": 12,
    "password_history": 5,
    "password_expire_days": 180,
    "privileged_password_expire_days": 90,
    "temp_password_ttl_seconds": 86400,
    "otp_ttl_seconds": 600,
    "otp_length": 6,
    "otp_max_attempts": 5,
    "otp_rate_max": 5,
    "otp_rate_window_seconds": 300,
    "idle_ttl_seconds": 1800,
    "absolute_ttl_seconds": 8 * 3600,
    "pending_ttl_seconds": 300,
    "remember_ttl_seconds": 30 * 24 * 3600,
    "idle_warning_seconds": 60,
    "activity_window_seconds": 60,
    "max_sessions_per_account": 1,
    "max_total_sessions": 200,
    "max_failed_attempts": 5,
    "lock_seconds": 600,
    "lock_max_seconds": 3600,
    "timestamp_skew_seconds": 120,
    "nonce_ttl_seconds": 300,
    "require_https": False,
    "role_after_first": "quality",
    "trusted_proxies": "127.0.0.1,::1",
    "public_origin": "",
}

_ENV_MAP = {
    "pbkdf2_iterations": "JAC_AUTH_PBKDF2_ITERATIONS",
    "captcha_ttl_seconds": "JAC_AUTH_CAPTCHA_TTL_SECONDS",
    "captcha_length": "JAC_AUTH_CAPTCHA_LENGTH",
    "captcha_max_failures": "JAC_AUTH_CAPTCHA_MAX_FAILURES",
    "captcha_failure_window_seconds": "JAC_AUTH_CAPTCHA_FAILURE_WINDOW_SECONDS",
    "captcha_lock_seconds": "JAC_AUTH_CAPTCHA_LOCK_SECONDS",
    "password_min_length": "JAC_AUTH_PASSWORD_MIN_LENGTH",
    "privileged_password_min_length": "JAC_AUTH_PRIVILEGED_PASSWORD_MIN_LENGTH",
    "password_history": "JAC_AUTH_PASSWORD_HISTORY",
    "password_expire_days": "JAC_AUTH_PASSWORD_EXPIRE_DAYS",
    "privileged_password_expire_days": "JAC_AUTH_PRIVILEGED_PASSWORD_EXPIRE_DAYS",
    "temp_password_ttl_seconds": "JAC_AUTH_TEMP_PASSWORD_TTL_SECONDS",
    "otp_ttl_seconds": "JAC_AUTH_OTP_TTL_SECONDS",
    "otp_length": "JAC_AUTH_OTP_LENGTH",
    "otp_max_attempts": "JAC_AUTH_OTP_MAX_ATTEMPTS",
    "otp_rate_max": "JAC_AUTH_OTP_RATE_MAX",
    "otp_rate_window_seconds": "JAC_AUTH_OTP_RATE_WINDOW_SECONDS",
    "idle_ttl_seconds": "JAC_AUTH_IDLE_TTL_SECONDS",
    "session_ttl_seconds": "JAC_AUTH_SESSION_TTL_SECONDS",
    "absolute_ttl_seconds": "JAC_AUTH_ABSOLUTE_TTL_SECONDS",
    "pending_ttl_seconds": "JAC_AUTH_PENDING_TTL_SECONDS",
    "remember_ttl_seconds": "JAC_AUTH_REMEMBER_TTL_SECONDS",
    "idle_warning_seconds": "JAC_AUTH_IDLE_WARNING_SECONDS",
    "activity_window_seconds": "JAC_AUTH_ACTIVITY_WINDOW_SECONDS",
    "max_sessions_per_account": "JAC_AUTH_MAX_SESSIONS_PER_ACCOUNT",
    "max_total_sessions": "JAC_AUTH_MAX_TOTAL_SESSIONS",
    "max_failed_attempts": "JAC_AUTH_MAX_FAILED_ATTEMPTS",
    "lock_seconds": "JAC_AUTH_LOCK_SECONDS",
    "lock_max_seconds": "JAC_AUTH_LOCK_MAX_SECONDS",
    "timestamp_skew_seconds": "JAC_AUTH_TIMESTAMP_SKEW_SECONDS",
    "nonce_ttl_seconds": "JAC_AUTH_NONCE_TTL_SECONDS",
    "trusted_proxies": "JAC_AUTH_TRUSTED_PROXIES",
    "public_origin": "JAC_AUTH_PUBLIC_ORIGIN",
}


def _config_path() -> str:
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "config", "auth_config.json",
    )


@lru_cache(maxsize=1)
def get_config() -> dict[str, Any]:
    cfg = dict(_DEFAULTS)
    try:
        with open(_config_path(), "r", encoding="utf-8") as fh:
            file_cfg = json.load(fh) or {}
        for key in cfg:
            if key in file_cfg and file_cfg[key] is not None:
                cfg[key] = file_cfg[key]
    except FileNotFoundError:
        pass
    except Exception:  # noqa: BLE001
        logger.warning("读取 auth_config.json 失败，使用默认认证配置", exc_info=True)

    for key, env_name in _ENV_MAP.items():
        raw = os.environ.get(env_name)
        if raw in (None, ""):
            continue
        default = cfg.get(key)
        if isinstance(default, bool):
            cfg[key] = str(raw).strip().lower() not in ("0", "false", "no", "off")
        elif isinstance(default, int):
            try:
                cfg[key] = int(raw)
            except ValueError:
                logger.warning("环境变量 %s=%r 不是整数，已忽略", env_name, raw)
        else:
            cfg[key] = str(raw).strip()

    # 旧变量只作为闲置时长的别名，避免老部署升级后仍保留 7 天会话。
    legacy = os.environ.get("JAC_AUTH_SESSION_TTL_SECONDS")
    if legacy and not os.environ.get("JAC_AUTH_IDLE_TTL_SECONDS"):
        try:
            cfg["idle_ttl_seconds"] = int(legacy)
        except ValueError:
            pass
    # 验证码参数的硬边界：误配不能把验证码变成永久有效或可无限尝试。
    cfg["captcha_ttl_seconds"] = min(600, max(60, int(cfg["captcha_ttl_seconds"])))
    cfg["captcha_length"] = min(8, max(4, int(cfg["captcha_length"])))
    cfg["captcha_max_failures"] = min(20, max(1, int(cfg["captcha_max_failures"])))
    cfg["captcha_failure_window_seconds"] = min(
        3600, max(60, int(cfg["captcha_failure_window_seconds"]))
    )
    cfg["captcha_lock_seconds"] = min(86400, max(60, int(cfg["captcha_lock_seconds"])))
    role = (os.environ.get("JAC_AUTH_DEFAULT_ROLE") or "").strip().lower()
    if role in ("admin", "quality", "process", "engineer", "supplier"):
        cfg["role_after_first"] = role
    cfg["password_min_length"] = min(64, max(8, int(cfg["password_min_length"])))
    cfg["privileged_password_min_length"] = min(
        64, max(12, int(cfg["privileged_password_min_length"]))
    )
    cfg["password_history"] = min(20, max(1, int(cfg["password_history"])))
    cfg["password_expire_days"] = min(3650, max(1, int(cfg["password_expire_days"])))
    cfg["privileged_password_expire_days"] = min(
        3650, max(1, int(cfg["privileged_password_expire_days"]))
    )
    cfg["temp_password_ttl_seconds"] = min(
        604800, max(300, int(cfg["temp_password_ttl_seconds"]))
    )
    cfg["otp_ttl_seconds"] = min(1800, max(60, int(cfg["otp_ttl_seconds"])))
    cfg["otp_length"] = min(8, max(6, int(cfg["otp_length"])))
    cfg["otp_max_attempts"] = min(10, max(1, int(cfg["otp_max_attempts"])))
    cfg["otp_rate_max"] = min(50, max(1, int(cfg["otp_rate_max"])))
    cfg["otp_rate_window_seconds"] = min(
        3600, max(60, int(cfg["otp_rate_window_seconds"]))
    )
    # 会话与资源边界：避免误配导致永不过期或无限并发。
    cfg["idle_ttl_seconds"] = min(86400, max(60, int(cfg["idle_ttl_seconds"])))
    cfg["absolute_ttl_seconds"] = min(604800, max(60, int(cfg["absolute_ttl_seconds"])))
    if int(cfg["idle_ttl_seconds"]) > int(cfg["absolute_ttl_seconds"]):
        cfg["idle_ttl_seconds"] = int(cfg["absolute_ttl_seconds"])
    cfg["pending_ttl_seconds"] = min(3600, max(30, int(cfg["pending_ttl_seconds"])))
    cfg["remember_ttl_seconds"] = min(
        90 * 24 * 3600, max(300, int(cfg["remember_ttl_seconds"]))
    )
    cfg["idle_warning_seconds"] = min(
        600, max(0, int(cfg["idle_warning_seconds"])),
        max(0, int(cfg["idle_ttl_seconds"]) - 1),
    )
    cfg["activity_window_seconds"] = min(
        600, max(5, int(cfg["activity_window_seconds"]))
    )
    cfg["max_sessions_per_account"] = min(
        10, max(1, int(cfg["max_sessions_per_account"]))
    )
    cfg["max_total_sessions"] = min(
        100000, max(1, int(cfg["max_total_sessions"]))
    )
    if int(cfg["max_total_sessions"]) < int(cfg["max_sessions_per_account"]):
        cfg["max_total_sessions"] = int(cfg["max_sessions_per_account"])
    return cfg


def session_policy() -> dict[str, Any]:
    """返回给前端的安全会话策略（不含内部容量与密钥）。"""
    cfg = get_config()
    return {
        "idleTtlSeconds": int(cfg["idle_ttl_seconds"]),
        "absoluteTtlSeconds": int(cfg["absolute_ttl_seconds"]),
        "warningSeconds": int(cfg["idle_warning_seconds"]),
        "activityWindowSeconds": int(cfg["activity_window_seconds"]),
        "maxSessionsPerAccount": int(cfg["max_sessions_per_account"]),
    }


def clear_config_cache() -> None:
    get_config.cache_clear()
    auth_secret.cache_clear()
    try:
        from services import resource_control  # noqa: PLC0415

        resource_control.clear_config_cache()
    except Exception:  # noqa: BLE001
        pass


@lru_cache(maxsize=1)
def auth_secret() -> str:
    """服务端密钥：验证码摘要、限流伪名等。生产环境缺失时拒绝启动。"""
    explicit = (os.environ.get("JAC_AUTH_SECRET") or "").strip()
    if explicit:
        if len(explicit) < 16 and is_production():
            raise RuntimeError("JAC_AUTH_SECRET 生产环境至少需要 16 个字符")
        return explicit
    if is_production():
        raise RuntimeError("生产环境必须配置 JAC_AUTH_SECRET")
    logger.warning("未配置 JAC_AUTH_SECRET，开发环境使用固定占位密钥；不得用于生产")
    return "jac-auth-development-only-secret"


def is_production() -> bool:
    return (os.environ.get("JAC_ENV") or "").strip().lower() in ("prod", "production")


def trusted_proxies() -> set[str]:
    raw = str(get_config().get("trusted_proxies") or "")
    return {item.strip() for item in raw.split(",") if item.strip()}


def _peer(request: Any) -> str:
    try:
        return str(request.client.host or "") if request.client else ""
    except Exception:  # noqa: BLE001
        return ""


def request_scheme(request: Any) -> str:
    """仅当直连方是受信代理时才采信 X-Forwarded-Proto。"""
    direct = str(getattr(request.url, "scheme", "http") or "http").lower()
    if _peer(request) in trusted_proxies():
        forwarded = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if forwarded in ("http", "https"):
            return forwarded
    return direct


def client_ip(request: Any) -> str:
    peer = _peer(request)
    if peer in trusted_proxies():
        forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        if forwarded:
            return forwarded[:64]
        real = (request.headers.get("x-real-ip") or "").strip()
        if real:
            return real[:64]
    return peer[:64]
