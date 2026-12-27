# -*- coding: utf-8 -*-
"""services.warning_notify_policy —— 预警工单通知策略与渠道可用性。

策略配置在 ``conf/warning_notify_rules.json``。这里只做“读配置 + 计算”，
不写数据库、不发送消息，便于接口预览和入队逻辑共用同一套判断。
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from services import feishu_client
from services.notify_settings import (
    get_notify_settings,
    resolve_email_settings,
    resolve_sms_channel_settings,
    resolve_webhook_settings,
)

RULES_FILE = Path(__file__).resolve().parents[1] / "conf" / "warning_notify_rules.json"

VALID_CHANNELS = ("feishu", "feishu_chat", "feishu_webhook", "email", "sms", "webhook")


def _text(value: Any) -> str:
    return str(value or "").strip()


@lru_cache(maxsize=1)
def rules() -> dict[str, Any]:
    try:
        with RULES_FILE.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def reload_rules() -> dict[str, Any]:
    rules.cache_clear()
    return rules()


def enabled() -> bool:
    return bool(rules().get("enabled", True))


def level_cfg(level: str) -> dict[str, Any]:
    levels = rules().get("levels") or {}
    if not isinstance(levels, dict):
        return {}
    if level in levels and isinstance(levels[level], dict):
        return levels[level]
    # 兼容异常级别写法
    alias = {"错报": "预警", "严重": "红灯", "一般": "判异"}.get(level, "预警")
    fallback = levels.get(alias) or levels.get("预警") or {}
    return fallback if isinstance(fallback, dict) else {}


def severity(level: str) -> str:
    return _text(level_cfg(level).get("severity")) or "warning"


def channels_for(level: str, event_key: str) -> list[str]:
    cfg = level_cfg(level)
    raw = cfg.get(event_key)
    if not isinstance(raw, (list, tuple)):
        raw = cfg.get("assignment") or []
    out: list[str] = []
    for item in raw:
        name = _text(item)
        if name in VALID_CHANNELS and name not in out:
            out.append(name)
    return out


def fallback_channels(level: str) -> list[str]:
    raw = level_cfg(level).get("fallback")
    if not isinstance(raw, (list, tuple)):
        raw = []
    out: list[str] = []
    for item in raw:
        name = _text(item)
        if name in VALID_CHANNELS and name not in out:
            out.append(name)
    return out


def escalation_thresholds(level: str, kind: str = "unclaimed") -> list[int]:
    key = (
        "dispatchedOverdueEscalationMinutes"
        if kind == "dispatched" else "unclaimedEscalationMinutes"
    )
    raw = (rules().get(key) or {}).get(level)
    if not isinstance(raw, (list, tuple)) or not raw:
        raw = (rules().get(key) or {}).get("预警") or [30, 120]
    out: list[int] = []
    for item in raw:
        try:
            out.append(max(0, int(item)))
        except (TypeError, ValueError):
            continue
    return out or [30, 120]


def due_soon_minutes() -> int:
    try:
        return max(1, int(rules().get("dueSoonMinutes") or 30))
    except (TypeError, ValueError):
        return 30


def max_scan_age_days() -> int:
    try:
        return max(1, int(rules().get("maxScanAgeDays") or 30))
    except (TypeError, ValueError):
        return 30


def group(name: str) -> dict[str, Any]:
    groups = rules().get("groups") or {}
    if not isinstance(groups, dict):
        return {}
    item = groups.get(_text(name))
    return item if isinstance(item, dict) else {}


def default_group_name() -> str:
    return _text(rules().get("defaultGroup")) or "area_ops"


def supervisor_group_name() -> str:
    return _text(rules().get("supervisorGroup")) or "quality_supervisor"


def group_exists(name: str) -> bool:
    return bool(group(name))


def public_base_url() -> str:
    raw = _text(rules().get("publicBaseUrl")) or _text(os.environ.get("JAC_PUBLIC_BASE_URL"))
    if raw:
        return raw.rstrip("/")
    # 沿用拧紧场景已配置的对外地址，避免重复维护一份域名。
    try:
        path = RULES_FILE.parent / "tightening_alert_rules.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        url = _text((data or {}).get("publicBaseUrl"))
        if url:
            return url.rstrip("/")
    except (OSError, ValueError):
        pass
    return ""


def ticket_link(ticket_no: str) -> str:
    path = _text(rules().get("ticketLinkPath")) or "/#/maintenance/warnings?ticket={ticketNo}"
    path = path.replace("{ticketNo}", _text(ticket_no))
    base = public_base_url()
    if not path:
        return base
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return f"{base}{path}" if base else path


def _minutes_of_day(value: Any) -> int | None:
    m = str(value or "").strip().split(":")
    if len(m) < 2:
        return None
    try:
        h, minute = int(m[0]), int(m[1])
    except (TypeError, ValueError):
        return None
    if not (0 <= h < 24 and 0 <= minute < 60):
        return None
    return h * 60 + minute


def in_quiet_hours(now_at) -> bool:
    cfg = rules().get("quietHours") or {}
    start = _minutes_of_day(cfg.get("start"))
    end = _minutes_of_day(cfg.get("end"))
    if start is None or end is None or start == end:
        return False
    current = now_at.hour * 60 + now_at.minute
    if start < end:
        return start <= current < end
    return current >= start or current < end


def bypass_quiet(level: str) -> bool:
    cfg = rules().get("quietHours") or {}
    bypass = {str(x) for x in (cfg.get("bypassLevels") or [])}
    return level in bypass or severity(level) == "critical"


def digest_cfg() -> dict[str, Any]:
    cfg = rules().get("digest") or {}
    return cfg if isinstance(cfg, dict) else {}


def sms_cfg() -> dict[str, Any]:
    cfg = (rules().get("channels") or {}).get("sms") or {}
    return cfg if isinstance(cfg, dict) else {}


def legacy_tightening_kinds() -> set[str]:
    return {_text(x) for x in (rules().get("legacyTighteningKinds") or []) if _text(x)}


def _feishu_available() -> bool:
    mode = _text(os.environ.get("JAC_FEISHU_MODE")).lower()
    return feishu_client.configured() or mode in ("mock", "test", "offline")


def _email_available() -> bool:
    try:
        if not bool(((rules().get("channels") or {}).get("email") or {}).get("enabled", True)):
            return False
        from services import mailer  # noqa: PLC0415

        settings = resolve_email_settings(get_notify_settings())
        if not settings.get("enabled"):
            return False
        return bool(settings.get("mock") or mailer.email_configured(settings))
    except Exception:  # noqa: BLE001
        return False


def _sms_available() -> bool:
    try:
        if not bool(((rules().get("channels") or {}).get("sms") or {}).get("enabled", True)):
            return False
        from services import sms  # noqa: PLC0415
        from services.notify_settings import get_sms_settings  # noqa: PLC0415

        notify = get_notify_settings()
        ch = resolve_sms_channel_settings(notify)
        if not ch.get("enabled"):
            return False
        base = get_sms_settings()
        if not base.get("enabled"):
            return False
        wcfg = sms_cfg()
        tpl = _text(wcfg.get("templateCode")) or _text(ch.get("template_code"))
        sign = _text(wcfg.get("signName")) or _text(ch.get("sign_name"))
        configured = sms.sms_configured(
            base, template_code=tpl or base.get("template_code"),
            sign_name=sign or base.get("sign_name"),
        )
        return bool(base.get("mock") or ch.get("mock") or configured)
    except Exception:  # noqa: BLE001
        return False


def channel_available(channel: str, *, level: str = "", target: Mapping[str, Any] | None = None) -> bool:
    """当前部署是否具备使用该渠道的条件（不含具体收件人地址）。"""
    name = _text(channel)
    t = dict(target or {})
    if name == "feishu":
        if not _feishu_available():
            return False
        return bool(t.get("openId") or t.get("email") or t.get("phone"))
    if name == "feishu_chat":
        return _feishu_available() and bool(_text(t.get("chatId")))
    if name in ("feishu_webhook", "webhook"):
        if name == "feishu_webhook" and not t.get("webhookGroup"):
            return False
        try:
            hook = resolve_webhook_settings(get_notify_settings())
            return bool(hook.get("enabled") and hook.get("url"))
        except Exception:  # noqa: BLE001
            return False
    if name == "email":
        if not _email_available():
            return False
        return bool(_text(t.get("email")))
    if name == "sms":
        if not _sms_available():
            return False
        return bool(_text(t.get("phone")))
    return False
