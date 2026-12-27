# -*- coding: utf-8 -*-
"""services.notify_settings —— 短信 / 邮件 / Webhook 配置加载（JSON + 环境变量）。

配置来源与优先级（与 ``services.auth_settings`` 一致）：

1. ``config/sms_config.json`` / ``config/notify_config.json`` 为底；
2. ``config/env/{env}/*.json``（由 ``core.config_env.load_config_json`` 自动深合并）；
3. 进程环境变量覆盖（``JAC_ALIBABA_*`` / ``JAC_SMS_*`` / ``JAC_NOTIFY_*``，并兼容
   deepagent_plc 的旧名 ``ALIBABA_*`` / ``SMTP_PASSWORD`` 作别名）。

**凭据不落盘**：SMTP 密码只从环境变量读取；阿里云 AK/SK 在 JSON 里默认留空，
生产用环境变量或 ``config/env/prod/sms_config.json`` 注入。

本模块只负责「读配置 + 归一 + 脱敏展示」，不发消息；发送在 ``services.sms`` /
``services.mailer``，统一门面在 ``services.notify_service``。
"""
from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from core.config_env import current_env, load_config_json
from services.notify_common import (
    VALID_CHANNELS,
    VALID_LEVELS,
    as_bool,
    as_int,
    env_bool,
    env_int,
    env_str,
    mask_email,
    mask_phone,
    mask_secret,
)

logger = logging.getLogger("jac_s800.notify_settings")

__all__ = [
    "SMS_CONFIG_FILE",
    "NOTIFY_CONFIG_FILE",
    "get_sms_settings",
    "get_notify_settings",
    "resolve_email_settings",
    "resolve_sms_channel_settings",
    "resolve_account_sms_settings",
    "resolve_webhook_settings",
    "channel_status",
    "clear_settings_cache",
    "reload_settings",
]

SMS_CONFIG_FILE = "sms_config.json"
NOTIFY_CONFIG_FILE = "notify_config.json"

SMS_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "provider": "aliyun",
    "endpoint": "dysmsapi.aliyuncs.com",
    "access_key_id": "",
    "access_key_secret": "",
    "sign_name": "",
    # 顶层 template_code / template_param_key 仅作账号类模板 "otp" 的回退，
    # 真正的模板选择见 templates.otp / templates.temp_password。
    "template_code": "",
    "template_param_key": "code",
    "templates": {
        "otp": {"template_code": "", "param_key": "code"},
        "temp_password": {"template_code": "", "param_key": "password", "hours_key": "hours"},
    },
    "use_credential_client": False,
    "timeout_seconds": 10,
    "mock": False,
    "mock_when_unconfigured": True,
}

NOTIFY_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "channels": {
        "email": {
            "enabled": False,
            "smtp_host": "",
            "smtp_port": 465,
            "use_ssl": True,
            "use_starttls": False,
            "sender": "",
            "sender_name": "江淮涂装质量平台",
            "username": "",
            "timeout_seconds": 10,
        },
        "sms": {
            "enabled": False,
            "sign_name": "",
            "template_code": "",
            "template_params": ["code"],
        },
        "webhook": {
            "enabled": False,
            "url": "",
            "type": "dingtalk",
            "timeout_seconds": 10,
        },
    },
    "recipients": {},
    "routing": {},
    "throttle_seconds": 1800,
    "mock": False,
    "mock_when_unconfigured": True,
}

_MIN_TIMEOUT = 1
_MAX_TIMEOUT = 120
_MIN_PORT = 1
_MAX_PORT = 65535
_MAX_THROTTLE = 7 * 24 * 3600


# ============================================================
# 内部工具
# ============================================================
def _merge(defaults: Any, overlay: Any) -> Any:
    """递归合并：dict 逐键，其余类型 overlay 覆盖 defaults（None 视为缺省）。"""
    if isinstance(defaults, dict) and isinstance(overlay, dict):
        out = dict(defaults)
        for key, value in overlay.items():
            if isinstance(key, str) and key.startswith("_"):
                continue
            out[key] = _merge(defaults.get(key), value) if key in defaults else value
        return out
    return defaults if overlay is None else overlay


def _as_str_list(value: Any) -> list[str]:
    """把配置里的列表字段归一成去空白/去重保序的字符串列表。"""
    if isinstance(value, str):
        items = [part.strip() for part in value.split(",")]
    elif isinstance(value, (list, tuple, set)):
        items = [str(part).strip() for part in value]
    else:
        items = []
    out: list[str] = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out


def _clean_display(value: Any) -> str:
    return str(value or "").strip()


def _mask_url(url: str) -> str:
    """Webhook URL 只暴露 scheme + host，路径与令牌一律打码。"""
    text = str(url or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return mask_secret(text)
    if not parts.scheme or not parts.netloc:
        return mask_secret(text)
    return f"{parts.scheme}://{parts.netloc}/***"


# ============================================================
# 短信配置
# ============================================================
def _load_sms_file() -> dict[str, Any]:
    try:
        raw = load_config_json(SMS_CONFIG_FILE)
    except Exception:  # noqa: BLE001 - 配置损坏不能让服务起不来
        logger.warning("读取 %s 失败，使用内置默认短信配置", SMS_CONFIG_FILE, exc_info=True)
        raw = {}
    return raw if isinstance(raw, dict) else {}


#: 账号类短信模板的用途键（与 ``services.notifications`` 的 purpose 对齐）。
ACCOUNT_SMS_PURPOSES: tuple[str, ...] = ("otp", "temp_password")


def normalize_sms_purpose(purpose: Any) -> str:
    """把外部传入的 purpose 归一到 ``otp`` / ``temp_password``。"""
    text = str(purpose or "").strip().lower()
    if text in ("temp_password", "temp-password", "temppassword", "temp"):
        return "temp_password"
    return "otp"


def _normalize_sms_templates(raw: Any, cfg: dict[str, Any]) -> dict[str, dict[str, str]]:
    """归一 ``templates.otp`` / ``templates.temp_password`` 并应用环境变量覆盖。

    ``otp`` 缺省回退顶层 ``template_code`` / ``template_param_key``（含其环境变量
    别名），``temp_password`` 不回退（两类短信模板内容不同，必须分别配置）。
    """
    source = raw if isinstance(raw, dict) else {}
    otp_raw = source.get("otp") if isinstance(source.get("otp"), dict) else {}
    temp_raw = source.get("temp_password") if isinstance(source.get("temp_password"), dict) else {}

    otp_code = env_str(
        "JAC_ALIBABA_OTP_TEMPLATE_CODE",
        default=_clean_display(otp_raw.get("template_code"))
        or _clean_display(cfg.get("template_code")),
    )
    otp_key = env_str(
        "JAC_ALIBABA_OTP_PARAM_KEY",
        default=_clean_display(otp_raw.get("param_key"))
        or _clean_display(cfg.get("template_param_key"))
        or "code",
    )
    temp_code = env_str(
        "JAC_ALIBABA_TEMP_PASSWORD_TEMPLATE_CODE",
        default=_clean_display(temp_raw.get("template_code")),
    )
    temp_key = env_str(
        "JAC_ALIBABA_TEMP_PASSWORD_PARAM_KEY",
        default=_clean_display(temp_raw.get("param_key")) or "password",
    )
    temp_hours_key = env_str(
        "JAC_ALIBABA_TEMP_PASSWORD_HOURS_KEY",
        default=_clean_display(temp_raw.get("hours_key")) or "hours",
    )
    return {
        "otp": {"template_code": otp_code, "param_key": otp_key or "code"},
        "temp_password": {
            "template_code": temp_code,
            "param_key": temp_key or "password",
            "hours_key": temp_hours_key or "hours",
        },
    }


@lru_cache(maxsize=1)
def get_sms_settings() -> dict[str, Any]:
    """短信配置（JSON + 环境变量覆盖后的有效值）。返回新 dict，调用方可改。"""
    file_cfg = _load_sms_file()
    cfg = _merge(SMS_DEFAULTS, {k: v for k, v in file_cfg.items() if k != "description"})

    cfg["enabled"] = env_bool("JAC_SMS_ENABLED", as_bool(cfg.get("enabled"), False))
    cfg["provider"] = env_str("JAC_SMS_PROVIDER", default=_clean_display(cfg.get("provider")) or "aliyun")
    cfg["endpoint"] = env_str(
        "JAC_ALIBABA_ENDPOINT", "JAC_SMS_ENDPOINT_ALIYUN", "ALIBABA_ENDPOINT",
        default=_clean_display(cfg.get("endpoint")) or "dysmsapi.aliyuncs.com",
    )
    cfg["access_key_id"] = env_str(
        "JAC_ALIBABA_ACCESS_KEY_ID", "ALIBABA_ACCESS_KEY_ID",
        default=_clean_display(cfg.get("access_key_id")),
    )
    cfg["access_key_secret"] = env_str(
        "JAC_ALIBABA_ACCESS_KEY_SECRET", "ALIBABA_ACCESS_KEY_SECRET",
        default=_clean_display(cfg.get("access_key_secret")),
    )
    cfg["sign_name"] = env_str(
        "JAC_ALIBABA_SIGN_NAME", "ALIBABA_SIGN_NAME",
        default=_clean_display(cfg.get("sign_name")),
    )
    cfg["template_code"] = env_str(
        "JAC_ALIBABA_TEMPLATE_CODE", "ALIBABA_TEMPLATE_CODE",
        default=_clean_display(cfg.get("template_code")),
    )
    cfg["template_param_key"] = env_str(
        "JAC_ALIBABA_TEMPLATE_PARAM_KEY", "ALIBABA_TEMPLATE_PARAM_KEY",
        default=_clean_display(cfg.get("template_param_key")) or "code",
    )
    cfg["use_credential_client"] = env_bool(
        "JAC_ALIBABA_USE_CREDENTIAL_CLIENT",
        as_bool(cfg.get("use_credential_client"), False),
    )
    if "ALIBABA_USE_CREDENTIAL_CLIENT" in os.environ:
        cfg["use_credential_client"] = env_bool(
            "ALIBABA_USE_CREDENTIAL_CLIENT", cfg["use_credential_client"]
        )
    cfg["timeout_seconds"] = env_int(
        "JAC_SMS_TIMEOUT_SECONDS",
        as_int(cfg.get("timeout_seconds"), 10, minimum=_MIN_TIMEOUT, maximum=_MAX_TIMEOUT),
    )
    cfg["timeout_seconds"] = as_int(cfg["timeout_seconds"], 10, minimum=_MIN_TIMEOUT, maximum=_MAX_TIMEOUT)
    cfg["mock"] = env_bool("JAC_SMS_MOCK", as_bool(cfg.get("mock"), False)) or env_bool("JAC_NOTIFY_MOCK", False)
    cfg["mock_when_unconfigured"] = env_bool(
        "JAC_SMS_MOCK_WHEN_UNCONFIGURED", as_bool(cfg.get("mock_when_unconfigured"), True)
    )
    cfg["templates"] = _normalize_sms_templates(cfg.get("templates"), cfg)
    return cfg


# ============================================================
# 通知配置
# ============================================================
def _load_notify_file() -> dict[str, Any]:
    try:
        raw = load_config_json(NOTIFY_CONFIG_FILE)
    except Exception:  # noqa: BLE001
        logger.warning("读取 %s 失败，使用内置默认通知配置", NOTIFY_CONFIG_FILE, exc_info=True)
        raw = {}
    return raw if isinstance(raw, dict) else {}


def _normalize_recipients(raw: Any) -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, list[str]]] = {}
    if not isinstance(raw, dict):
        return out
    for group, entry in raw.items():
        name = str(group or "").strip()
        if not name or name.startswith("_") or not isinstance(entry, dict):
            continue
        out[name] = {
            "emails": _as_str_list(entry.get("emails")),
            "phones": _as_str_list(entry.get("phones")),
        }
    return out


def _normalize_routing(raw: Any) -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, list[str]]] = {}
    if not isinstance(raw, dict):
        return out
    for level, entry in raw.items():
        name = str(level or "").strip().lower()
        if name not in VALID_LEVELS or not isinstance(entry, dict):
            continue
        channels = [ch for ch in _as_str_list(entry.get("channels")) if ch in VALID_CHANNELS]
        out[name] = {"channels": channels, "groups": _as_str_list(entry.get("groups"))}
    return out


@lru_cache(maxsize=1)
def get_notify_settings() -> dict[str, Any]:
    """通知配置（JSON + 环境变量覆盖后的有效值）。返回新 dict，调用方可改。"""
    file_cfg = _load_notify_file()
    cfg = _merge(NOTIFY_DEFAULTS, {k: v for k, v in file_cfg.items() if k != "description"})

    cfg["enabled"] = env_bool("JAC_NOTIFY_ENABLED", as_bool(cfg.get("enabled"), True))
    cfg["throttle_seconds"] = env_int(
        "JAC_NOTIFY_THROTTLE_SECONDS",
        as_int(cfg.get("throttle_seconds"), 1800, minimum=0, maximum=_MAX_THROTTLE),
    )
    cfg["throttle_seconds"] = as_int(cfg["throttle_seconds"], 1800, minimum=0, maximum=_MAX_THROTTLE)
    cfg["mock"] = env_bool("JAC_NOTIFY_MOCK", as_bool(cfg.get("mock"), False))
    cfg["mock_when_unconfigured"] = env_bool(
        "JAC_NOTIFY_MOCK_WHEN_UNCONFIGURED", as_bool(cfg.get("mock_when_unconfigured"), True)
    )
    cfg["recipients"] = _normalize_recipients(cfg.get("recipients"))
    cfg["routing"] = _normalize_routing(cfg.get("routing"))

    channels = cfg.get("channels") if isinstance(cfg.get("channels"), dict) else {}
    cfg["channels"] = channels
    return cfg


def resolve_email_settings(notify: dict[str, Any] | None = None) -> dict[str, Any]:
    """邮件渠道的有效配置（密码只来自环境变量）。"""
    cfg = notify if notify is not None else get_notify_settings()
    ch = (cfg.get("channels") or {}).get("email") or {}

    return {
        "enabled": env_bool("JAC_NOTIFY_EMAIL_ENABLED", as_bool(ch.get("enabled"), False)),
        "smtp_host": env_str("JAC_NOTIFY_SMTP_HOST", default=_clean_display(ch.get("smtp_host"))),
        "smtp_port": as_int(
            env_int("JAC_NOTIFY_SMTP_PORT", as_int(ch.get("smtp_port"), 465)),
            465, minimum=_MIN_PORT, maximum=_MAX_PORT,
        ),
        "use_ssl": env_bool("JAC_NOTIFY_SMTP_USE_SSL", as_bool(ch.get("use_ssl"), True)),
        "use_starttls": env_bool(
            "JAC_NOTIFY_SMTP_USE_STARTTLS", as_bool(ch.get("use_starttls"), False)
        ),
        "sender": env_str("JAC_NOTIFY_SMTP_SENDER", default=_clean_display(ch.get("sender"))),
        "sender_name": env_str(
            "JAC_NOTIFY_SMTP_SENDER_NAME", default=_clean_display(ch.get("sender_name")) or "江淮涂装质量平台"
        ),
        "username": env_str("JAC_NOTIFY_SMTP_USERNAME", default=_clean_display(ch.get("username"))),
        # 口令只认环境变量：JAC_NOTIFY_SMTP_PASSWORD，别名 SMTP_PASSWORD（deepagent_plc 旧名）
        "password": env_str("JAC_NOTIFY_SMTP_PASSWORD", "SMTP_PASSWORD"),
        "timeout_seconds": as_int(
            env_int("JAC_NOTIFY_SMTP_TIMEOUT_SECONDS", as_int(ch.get("timeout_seconds"), 10)),
            10, minimum=_MIN_TIMEOUT, maximum=_MAX_TIMEOUT,
        ),
        "mock": as_bool(cfg.get("mock"), False),
        "mock_when_unconfigured": as_bool(cfg.get("mock_when_unconfigured"), True),
    }


def resolve_sms_channel_settings(
    notify: dict[str, Any] | None = None,
    sms: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """短信渠道的有效配置：``notify_config.channels.sms`` 缺省时回退 ``sms_config``。"""
    cfg = notify if notify is not None else get_notify_settings()
    base = sms if sms is not None else get_sms_settings()
    ch = (cfg.get("channels") or {}).get("sms") or {}

    sign_name = env_str(
        "JAC_NOTIFY_SMS_SIGN_NAME",
        default=_clean_display(ch.get("sign_name")) or _clean_display(base.get("sign_name")),
    )
    template_code = env_str(
        "JAC_NOTIFY_SMS_TEMPLATE_CODE",
        default=_clean_display(ch.get("template_code")) or _clean_display(base.get("template_code")),
    )
    raw_params = ch.get("template_params")
    if isinstance(raw_params, str) and raw_params.strip():
        template_params = _as_str_list(raw_params)
    else:
        template_params = _as_str_list(raw_params)
    if "JAC_NOTIFY_SMS_TEMPLATE_PARAMS" in os.environ:
        template_params = _as_str_list(env_str("JAC_NOTIFY_SMS_TEMPLATE_PARAMS"))
    if not template_params:
        template_params = [_clean_display(base.get("template_param_key")) or "code"]

    return {
        "enabled": env_bool("JAC_NOTIFY_SMS_ENABLED", as_bool(ch.get("enabled"), False)),
        "sign_name": sign_name,
        "template_code": template_code,
        "template_params": template_params,
        "mock": as_bool(cfg.get("mock"), False) or as_bool(base.get("mock"), False),
        "mock_when_unconfigured": as_bool(cfg.get("mock_when_unconfigured"), True),
    }


def resolve_account_sms_settings(
    purpose: str = "otp",
    *,
    notify: dict[str, Any] | None = None,
    sms: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """账号类（验证码 / 临时密码）短信的有效配置，可直接交给 ``services.sms``。

    与告警短信的差异：只看 ``sms_config.enabled``（短信服务总开关），不看
    ``notify_config.channels.sms.enabled``（告警渠道开关）；模板按 ``purpose``
    取 ``templates.otp`` / ``templates.temp_password``；签名与 ``sms_config``
    的签名/凭据共用（``channels.sms.sign_name`` 可作为签名来源）。
    """
    base = sms if sms is not None else get_sms_settings()
    channel = resolve_sms_channel_settings(notify, base)
    key = normalize_sms_purpose(purpose)
    templates = base.get("templates") if isinstance(base.get("templates"), dict) else {}
    tpl = templates.get(key) if isinstance(templates.get(key), dict) else {}
    # 模板只认 templates.<purpose>（otp 已在 _normalize_sms_templates 里回退顶层
    # template_code，temp_password 不回退）；刻意不取 notify_config.channels.sms
    # 的告警模板，避免告警模板误用于验证码/临时密码。
    template_code = _clean_display(tpl.get("template_code"))
    param_key = _clean_display(tpl.get("param_key")) or ("code" if key == "otp" else "password")
    hours_key = _clean_display(tpl.get("hours_key")) or "hours"
    return {
        **base,
        "purpose": key,
        "enabled": as_bool(base.get("enabled"), False),
        "sign_name": _clean_display(channel.get("sign_name")),
        "template_code": template_code,
        "template_param_key": param_key,
        "hours_param_key": hours_key,
    }


def resolve_webhook_settings(notify: dict[str, Any] | None = None) -> dict[str, Any]:
    """Webhook 渠道的有效配置（钉钉 / 飞书机器人）。"""
    cfg = notify if notify is not None else get_notify_settings()
    ch = (cfg.get("channels") or {}).get("webhook") or {}
    hook_type = env_str("JAC_NOTIFY_WEBHOOK_TYPE", default=_clean_display(ch.get("type")) or "dingtalk").lower()
    if hook_type not in ("dingtalk", "feishu"):
        hook_type = "dingtalk"
    return {
        "enabled": env_bool("JAC_NOTIFY_WEBHOOK_ENABLED", as_bool(ch.get("enabled"), False)),
        "url": env_str("JAC_NOTIFY_WEBHOOK_URL", default=_clean_display(ch.get("url"))),
        "type": hook_type,
        "timeout_seconds": as_int(
            env_int("JAC_NOTIFY_WEBHOOK_TIMEOUT_SECONDS", as_int(ch.get("timeout_seconds"), 10)),
            10, minimum=_MIN_TIMEOUT, maximum=_MAX_TIMEOUT,
        ),
        "mock": as_bool(cfg.get("mock"), False),
        "mock_when_unconfigured": as_bool(cfg.get("mock_when_unconfigured"), True),
    }


# ============================================================
# 脱敏状态（GET /api/v1/notify/channels）
# ============================================================
def _sms_template_status(sms_cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """账号类短信模板的脱敏状态（模板编号非密钥，可直接展示）。"""
    templates = sms_cfg.get("templates") if isinstance(sms_cfg.get("templates"), dict) else {}
    out: dict[str, dict[str, Any]] = {}
    for name in ACCOUNT_SMS_PURPOSES:
        tpl = templates.get(name) if isinstance(templates.get(name), dict) else {}
        code = _clean_display(tpl.get("template_code"))
        entry: dict[str, Any] = {
            "template_code": code,
            "param_key": _clean_display(tpl.get("param_key")),
            "configured": bool(code),
        }
        if name == "temp_password":
            entry["hours_key"] = _clean_display(tpl.get("hours_key")) or "hours"
        out[name] = entry
    return out


def channel_status() -> dict[str, Any]:
    """返回各渠道的脱敏状态（不含口令、验证码与完整收件人）。"""
    sms_cfg = get_sms_settings()
    notify_cfg = get_notify_settings()
    email = resolve_email_settings(notify_cfg)
    sms_ch = resolve_sms_channel_settings(notify_cfg, sms_cfg)
    hook = resolve_webhook_settings(notify_cfg)

    sdk_available = False
    try:  # 只探测包是否安装，不建连、不发消息
        import importlib.util

        sdk_available = all(
            importlib.util.find_spec(mod) is not None
            for mod in ("alibabacloud_dysmsapi20170525", "alibabacloud_tea_openapi", "alibabacloud_tea_util")
        )
    except Exception:  # noqa: BLE001
        sdk_available = False

    credential_mode = "none"
    if sms_cfg.get("use_credential_client"):
        credential_mode = "credential_client"
    elif sms_cfg.get("access_key_id") and sms_cfg.get("access_key_secret"):
        credential_mode = "ak"

    recipients = {
        group: {
            "emails": [mask_email(v) for v in values.get("emails", [])],
            "phones": [mask_phone(v) for v in values.get("phones", [])],
        }
        for group, values in (notify_cfg.get("recipients") or {}).items()
    }

    return {
        "env": current_env(),
        "enabled": bool(notify_cfg.get("enabled")),
        "mock": bool(notify_cfg.get("mock")),
        "throttle_seconds": int(notify_cfg.get("throttle_seconds") or 0),
        "channels": {
            "email": {
                "enabled": bool(email["enabled"]),
                "configured": bool(email["smtp_host"] and email["sender"] and email["password"]),
                "mock": bool(email["mock"]) or bool(email["mock_when_unconfigured"]),
                "smtp_host": email["smtp_host"],
                "smtp_port": int(email["smtp_port"]),
                "use_ssl": bool(email["use_ssl"]),
                "use_starttls": bool(email["use_starttls"]),
                "sender": mask_email(email["sender"]) if email["sender"] else "",
                "sender_name": email["sender_name"],
                "username": mask_email(email["username"]) if email["username"] else "",
                "password_configured": bool(email["password"]),
                "timeout_seconds": int(email["timeout_seconds"]),
            },
            "sms": {
                "enabled": bool(sms_ch["enabled"]),
                "service_enabled": bool(sms_cfg.get("enabled")),
                "provider": _clean_display(sms_cfg.get("provider")) or "aliyun",
                "configured": bool(sms_ch["sign_name"] and sms_ch["template_code"])
                and credential_mode != "none",
                "credential_mode": credential_mode,
                "sdk_available": sdk_available,
                "mock": bool(sms_ch["mock"]) or bool(sms_ch["mock_when_unconfigured"]),
                "endpoint": _clean_display(sms_cfg.get("endpoint")),
                "sign_name": sms_ch["sign_name"],
                "template_code": sms_ch["template_code"],
                "template_params": list(sms_ch["template_params"]),
                "templates": _sms_template_status(sms_cfg),
                "access_key_id": mask_secret(sms_cfg.get("access_key_id")),
                "timeout_seconds": int(sms_cfg.get("timeout_seconds") or 10),
            },
            "webhook": {
                "enabled": bool(hook["enabled"]),
                "configured": bool(hook["url"]),
                "mock": bool(hook["mock"]) or bool(hook["mock_when_unconfigured"]),
                "type": hook["type"],
                "url": _mask_url(hook["url"]),
                "timeout_seconds": int(hook["timeout_seconds"]),
            },
        },
        "recipients": recipients,
        "routing": {
            level: {
                "channels": list(route.get("channels", [])),
                "groups": list(route.get("groups", [])),
            }
            for level, route in (notify_cfg.get("routing") or {}).items()
        },
    }


# ============================================================
# 缓存
# ============================================================
def clear_settings_cache() -> None:
    """清空配置缓存（测试或 ``POST /api/v1/notify/reload`` 调用）。"""
    get_sms_settings.cache_clear()
    get_notify_settings.cache_clear()


def reload_settings() -> dict[str, Any]:
    """清缓存后重新读取配置，返回最新的脱敏状态。"""
    clear_settings_cache()
    return channel_status()
