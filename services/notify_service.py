# -*- coding: utf-8 -*-
"""services.notify_service —— 统一通知门面（事件/告警 → 邮件 / 短信 / Webhook）。

供后续业务流（异常检测、巡检、整改超期等）调用的通用入口，与 deepagent_plc
``tools/notify_service.py::send_alert`` 对齐的能力面：

* **配置驱动**：``config/notify_config.json`` 定义渠道开关、收件人分组、级别路由；
* **凭据安全**：SMTP 口令走环境变量；阿里云凭据在 ``config/sms_config.json``
  （支持 CredentialClient / AK 两种方式）；日志只出现脱敏目标；
* **降级容错**：渠道未配置或 SDK 缺失时按配置降级 Mock（日志记录，不抛异常）；
* **节流去重**：同一 ``dedup_key`` 在窗口内只发一次（进程内 TTL 字典 + 锁 ——
  本项目是单进程、无 Redis，见 ``core/cache.py`` 的同款取舍）；
* **失败隔离**：单渠道异常不影响其它渠道，返回 per-channel 状态。

用法::

    from services.notify_service import send_alert

    send_alert({
        "level": "major",              # warning / major / severe / critical
        "title": "ST03 停线 105% 节拍",
        "message": "产线 L1 工位 ST03 停机 63s，达节拍 105%。",
        "dedup_key": "L1:ST03:major",  # 可选，默认 title
    })
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

import httpx

from services import mailer, sms
from services.notify_common import (
    VALID_CHANNELS,
    VALID_LEVELS,
    as_int,
    mask_phone,
)
from services.notify_settings import (
    channel_status,
    clear_settings_cache,
    get_notify_settings,
    get_sms_settings,
    resolve_email_settings,
    resolve_sms_channel_settings,
    resolve_webhook_settings,
)

logger = logging.getLogger("jac_s800.notify_service")

__all__ = [
    "VALID_LEVELS",
    "VALID_CHANNELS",
    "collect_recipients",
    "check_throttle",
    "clear_throttle",
    "send_alert",
    "test_channels",
    "channel_status",
    "reload_config",
]

_MAX_THROTTLE = 7 * 24 * 3600


# ============================================================
# 节流去重（进程内 TTL 字典）
# ============================================================
_THROTTLE_LOCK = threading.RLock()
#: dedup_key -> 过期时刻（time.monotonic）
_THROTTLE: dict[str, float] = {}


def _prune_locked(now: float) -> None:
    for key in [k for k, exp in _THROTTLE.items() if exp <= now]:
        _THROTTLE.pop(key, None)


def check_throttle(dedup_key: str, window_sec: int) -> bool:
    """返回 ``True`` 表示允许发送；窗口内已发过则 ``False``。

    ``window_sec <= 0`` 视为不节流（每次放行且不记录状态）。
    """
    window = int(window_sec or 0)
    if window <= 0:
        return True
    key = str(dedup_key or "").strip()
    if not key:
        return True
    now = time.monotonic()
    with _THROTTLE_LOCK:
        _prune_locked(now)
        expire_at = _THROTTLE.get(key)
        if expire_at is not None and expire_at > now:
            return False
        _THROTTLE[key] = now + window
        return True


def clear_throttle() -> None:
    """清空节流状态（测试或运维重发用）。"""
    with _THROTTLE_LOCK:
        _THROTTLE.clear()


# ============================================================
# 内部工具
# ============================================================
def _as_channel_list(value: Any) -> list[str]:
    """渠道列表归一：只保留已知渠道、去重保序。"""
    if isinstance(value, str):
        items = [part.strip() for part in value.split(",")]
    elif isinstance(value, (list, tuple, set)):
        items = [str(part).strip() for part in value]
    else:
        return []
    out: list[str] = []
    for item in items:
        if item in VALID_CHANNELS and item not in out:
            out.append(item)
    return out


def collect_recipients(
    config: dict[str, Any],
    groups: list[str] | tuple[str, ...] | None,
) -> tuple[list[str], list[str]]:
    """按分组收集收件人，返回 ``(emails, phones)``，均去重保序。"""
    emails: list[str] = []
    phones: list[str] = []
    all_groups = config.get("recipients") or {}
    if not isinstance(all_groups, dict):
        return emails, phones
    for group in groups or ():
        entry = all_groups.get(str(group)) or {}
        if not isinstance(entry, dict):
            continue
        for address in entry.get("emails") or []:
            text = str(address or "").strip()
            if text and text not in emails:
                emails.append(text)
        for phone in entry.get("phones") or []:
            text = str(phone or "").strip()
            if text and text not in phones:
                phones.append(text)
    return emails, phones


def _send_webhook(
    title: str,
    message: str,
    settings: dict[str, Any],
) -> dict[str, Any]:
    """钉钉 / 飞书 机器人文本推送。"""
    if settings.get("mock"):
        logger.info("[notify] Mock Webhook 已记录 | title=%s", title)
        return {"success": True, "mock": True, "message": "Mock Webhook 已记录日志"}

    url = str(settings.get("url") or "").strip()
    if not settings.get("enabled"):
        if settings.get("mock_when_unconfigured"):
            logger.info("[notify] Mock Webhook 已记录（渠道未启用） | title=%s", title)
            return {"success": True, "mock": True, "message": "Mock Webhook 已记录日志（渠道未启用）"}
        return {"success": False, "error": "Webhook 渠道未启用"}
    if not url:
        if settings.get("mock_when_unconfigured"):
            logger.info("[notify] Mock Webhook 已记录（URL 未配置） | title=%s", title)
            return {"success": True, "mock": True, "message": "Mock Webhook 已记录日志（URL 未配置）"}
        return {"success": False, "error": "Webhook URL 未配置"}

    hook_type = str(settings.get("type") or "dingtalk").lower()
    text = f"{title}\n{message}".strip()
    if hook_type == "feishu":
        body: dict[str, Any] = {"msg_type": "text", "content": {"text": text}}
    else:
        body = {"msgtype": "text", "text": {"content": text}}

    try:
        response = httpx.post(url, json=body, timeout=int(settings.get("timeout_seconds") or 10))
        response.raise_for_status()
        logger.info("[notify] Webhook 推送成功 | type=%s status=%s title=%s",
                    hook_type, response.status_code, title)
        return {"success": True, "status_code": response.status_code}
    except Exception as exc:  # noqa: BLE001
        logger.error("[notify] Webhook 推送失败 | type=%s error=%s", hook_type, exc)
        return {"success": False, "error": str(exc)}


# ============================================================
# 单渠道分发（失败隔离边界）
# ============================================================
def _dispatch_channel(
    channel: str,
    config: dict[str, Any],
    emails: list[str],
    phones: list[str],
    event: dict[str, Any],
    title: str,
    message: str,
) -> dict[str, Any]:
    """按渠道类型发送一条消息；异常在内部兜底，返回 per-channel 结果。"""
    if channel not in VALID_CHANNELS:
        return {"success": False, "error": f"未知渠道 {channel}"}
    try:
        if channel == "email":
            ch_cfg = resolve_email_settings(config)
            if not ch_cfg.get("enabled"):
                return {"success": False, "skipped": True, "error": "渠道未启用"}
            if not emails:
                return {"success": False, "error": "无收件人邮箱"}
            return mailer.send_email(emails, title, message, settings=ch_cfg)

        if channel == "sms":
            ch_cfg = resolve_sms_channel_settings(config)
            if not ch_cfg.get("enabled"):
                return {"success": False, "skipped": True, "error": "渠道未启用"}
            if not phones:
                return {"success": False, "error": "无收件手机号"}
            base = get_sms_settings()
            effective = {
                **base,
                "mock": bool(base.get("mock")) or bool(ch_cfg.get("mock")),
            }
            param_keys = list(ch_cfg.get("template_params") or [])
            template_params = {key: event.get(key) for key in param_keys}
            result = sms.send_sms_batch(
                phones,
                template_params,
                template_code=str(ch_cfg.get("template_code") or ""),
                sign_name=str(ch_cfg.get("sign_name") or ""),
                settings=effective,
            )
            if not result.get("success") and result.get("results"):
                result["error"] = result.get("error") or "短信全部发送失败"
            return result

        # webhook
        ch_cfg = resolve_webhook_settings(config)
        if not ch_cfg.get("enabled"):
            if not ch_cfg.get("mock") and not ch_cfg.get("mock_when_unconfigured"):
                return {"success": False, "skipped": True, "error": "渠道未启用"}
        return _send_webhook(title, message, ch_cfg)
    except Exception as exc:  # noqa: BLE001 - 单渠道异常不影响整体
        logger.exception("[notify] 渠道 %s 异常 | error=%s", channel, exc)
        return {"success": False, "error": str(exc)}


# ============================================================
# 统一门面
# ============================================================
def send_alert(event: dict[str, Any]) -> dict[str, Any]:
    """发送一条告警事件到按级别路由的所有渠道。

    Args:
        event: {
            "level":     告警级别 warning/major/severe/critical（缺省 warning）；
            "title":     标题（必填）；
            "message":   正文；
            "dedup_key": 节流去重键（可选，默认 title）；
            # 事件级覆盖（可选，缺省按 notify_config 的级别路由）
            "channels":         ["email", "sms", "webhook"]；
            "groups":           ["ops", "oncall"]；
            "throttle_seconds": 300；
            # 其余字段可作为短信模板参数（如 line / level / count）。
        }

    Returns:
        ``{"sent": bool, "throttled": bool, "channels": {channel: result}}``；
        通知总开关关闭时额外带 ``"disabled": True``。
    """
    config = get_notify_settings()
    level = str(event.get("level") or "warning").strip().lower()
    if level not in VALID_LEVELS:
        level = "warning"
    title = str(event.get("title") or "系统通知").strip() or "系统通知"
    message = str(event.get("message") or "")

    if not config.get("enabled"):
        logger.info("[notify] 通知总开关关闭，跳过 | level=%s title=%s", level, title)
        return {"sent": False, "throttled": False, "disabled": True, "channels": {}}

    # 1) 节流去重（支持事件级覆盖窗口）
    dedup_key = str(event.get("dedup_key") or title)
    window = as_int(
        event.get("throttle_seconds"),
        int(config.get("throttle_seconds") or 0),
        minimum=0, maximum=_MAX_THROTTLE,
    )
    if not check_throttle(dedup_key, window):
        logger.info("[notify] 告警节流跳过 | dedup_key=%s window=%ds", dedup_key, window)
        return {"sent": False, "throttled": True, "channels": {}}

    # 2) 按级别路由（支持事件级覆盖渠道与分组）
    route = (config.get("routing") or {}).get(level) or {}
    channels = _as_channel_list(event.get("channels")) or _as_channel_list(route.get("channels"))
    if not channels:
        channels = ["email"]
    groups = event.get("groups") if event.get("groups") is not None else route.get("groups") or []
    emails, phones = collect_recipients(config, list(groups or []))
    # 事件级定向收件人（如预警工单负责人）：与分组收件人合并去重，不影响旧调用。
    for address in event.get("emails") or []:
        text = str(address or "").strip()
        if text and text not in emails:
            emails.append(text)
    for phone in event.get("phones") or []:
        text = str(phone or "").strip()
        if text and text not in phones:
            phones.append(text)

    # 3) 各渠道发送（失败隔离）
    results: dict[str, Any] = {}
    sms_event = {**event, "level": level, "title": title, "message": message}
    for channel in channels:
        results[channel] = _dispatch_channel(
            channel, config, emails, phones, sms_event, title, message
        )

    sent = any(bool(r.get("success")) for r in results.values())
    logger.info(
        "[notify] 告警通知完成 | level=%s title=%s sent=%s channels=%s",
        level, title, sent, {k: v.get("success") for k, v in results.items()},
    )
    return {"sent": sent, "throttled": False, "channels": results}


def test_channels(
    channels: list[str] | tuple[str, ...] | str | None = None,
    *,
    groups: list[str] | tuple[str, ...] | str | None = None,
    emails: list[str] | tuple[str, ...] | str | None = None,
    phones: list[str] | tuple[str, ...] | str | None = None,
) -> dict[str, Any]:
    """向指定（缺省全部）渠道发送测试消息，**绕过**节流。

    收件人优先级：显式传入的 ``emails`` / ``phones`` > ``groups`` 分组 > 全部分组。
    渠道未启用的返回 ``{"skipped": True}``；成功/失败与真实发送一致。
    """
    clear_settings_cache()
    sms.reset_client()
    config = get_notify_settings()

    title = "【测试】通知渠道连通性测试"
    message = (
        f"这是一条测试消息，发送时间 {time.strftime('%Y-%m-%d %H:%M:%S')}。"
        "收到即代表该渠道配置正确。"
    )

    selected = _as_channel_list(channels) or list(VALID_CHANNELS)
    group_list = [str(g).strip() for g in (groups or [])] if groups else list((config.get("recipients") or {}).keys())
    group_emails, group_phones = collect_recipients(config, group_list)

    target_emails = [str(v).strip() for v in (emails or []) if str(v).strip()] or group_emails
    target_phones = [str(v).strip() for v in (phones or []) if str(v).strip()] or group_phones

    event = {"title": title, "line": "TEST", "level": "test"}
    results: dict[str, Any] = {}
    for channel in selected:
        results[channel] = _dispatch_channel(
            channel, config, target_emails, target_phones, event, title, message
        )
        if channel == "sms":
            # 结果里只需要脱敏手机号，避免把完整号码回显给前端
            for item in results[channel].get("results", []) or []:
                if "phone" in item:
                    item["phone"] = mask_phone(item["phone"])
    logger.info(
        "[notify] 渠道测试完成 | channels=%s results=%s",
        selected, {k: v.get("success") for k, v in results.items()},
    )
    return results


def reload_config() -> dict[str, Any]:
    """清配置缓存 + 丢弃阿里云客户端，返回最新的脱敏渠道状态。"""
    clear_settings_cache()
    sms.reset_client()
    status = channel_status()
    logger.info("[notify] 通知配置已重新加载 | env=%s", status.get("env"))
    return status
