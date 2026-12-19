#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一告警通知服务 (事件/报警 → 短信 / 邮件 / Webhook)
======================================================
供停线风险监控调度器及其它模块调用的通用通知门面。

设计要点 (镜像 auth/sms_service.py 的既有模式)：
  - 配置驱动：config/notify_config.json 定义渠道开关、收件人分组、级别路由；
  - 凭据安全：SMTP 密码走环境变量 SMTP_PASSWORD；阿里云凭据复用
    config/sms_config.json (支持 CredentialClient / AK 两种方式)；
  - 降级容错：渠道未配置或 SDK 缺失时降级为 Mock (日志输出，不抛异常)；
  - 节流去重：Redis notify:throttle:{key}，窗口内同 key 只发一次，
    Redis 不可用时放行；
  - 失败隔离：单渠道异常不影响其它渠道，返回 per-channel 状态。

用法：
    from tools.notify_service import send_alert

    send_alert({
        "level": "major",            # warning / major / severe / critical
        "title": "ST03 停线 105% 节拍",
        "message": "产线 L1 工位 ST03 停机 63s，达节拍 105%，判定重大停机。",
        "dedup_key": "L1:ST03:major",  # 可选，节流去重键，默认 title
    })
"""

from __future__ import annotations

import json
import logging
import os
import smtplib
import ssl
import time
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr
from pathlib import Path
from typing import Any

logger = logging.getLogger("deepagent_plc.notify")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CONFIG_PATH = _PROJECT_ROOT / "config" / "notify_config.json"

VALID_LEVELS = ("warning", "major", "severe", "critical")


# ─────────────────────────────────────────────
# 配置加载
# ─────────────────────────────────────────────

_notify_config: dict[str, Any] | None = None


def _load_config(force: bool = False) -> dict[str, Any]:
    """加载通知配置，失败返回空字典 (所有渠道降级为 Mock)。"""
    global _notify_config
    if _notify_config is not None and not force:
        return _notify_config
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            _notify_config = json.load(f)
        logger.info("通知配置加载成功: %s", _CONFIG_PATH)
    except Exception as e:
        logger.warning("通知配置加载失败 (%s)，所有渠道降级为 Mock | error=%s", _CONFIG_PATH, e)
        _notify_config = {}
    return _notify_config


def reload_config() -> dict[str, Any]:
    """强制重新加载配置 (供 /notify/test 或运维调用)。"""
    return _load_config(force=True)


# ─────────────────────────────────────────────
# 节流去重 (复用 auth.sms_service 的 Redis 连接)
# ─────────────────────────────────────────────

def _check_throttle(dedup_key: str, window_sec: int) -> bool:
    """返回 True 表示允许发送；窗口内已发送过则 False。Redis 不可用放行。"""
    try:
        from auth.sms_service import _get_redis  # 复用现有连接池
        r = _get_redis()
    except Exception:
        r = None
    if not r:
        return True
    throttle_key = f"notify:throttle:{dedup_key}"
    try:
        if r.ttl(throttle_key) > 0:
            return False
        r.setex(throttle_key, window_sec, "1")
        return True
    except Exception:
        return True


# ─────────────────────────────────────────────
# 邮件渠道 (标准库 smtplib，零新增依赖)
# ─────────────────────────────────────────────

def _env_bool(name: str, default: bool = True) -> bool:
    """读取布尔型环境变量（"1"/"true"/"yes"/"on" 为真，"0"/"false"/"no"/"off" 为假）。"""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _send_email(cfg: dict, recipients: list[str], title: str, message: str) -> dict[str, Any]:
    if not recipients:
        return {"success": False, "error": "无收件人"}

    host = os.environ.get("SMTP_HOST", cfg.get("smtp_host", ""))
    port = int(os.environ.get("SMTP_PORT", cfg.get("smtp_port", 465)))
    use_ssl = _env_bool("SMTP_USE_SSL", cfg.get("use_ssl", True))
    sender = os.environ.get("SMTP_SENDER", cfg.get("sender", ""))
    sender_name = os.environ.get("SMTP_SENDER_NAME", cfg.get("sender_name", "告警通知"))
    username = os.environ.get("SMTP_USERNAME", cfg.get("username") or sender)
    password = os.environ.get("SMTP_PASSWORD", "")

    if not (host and sender and password):
        logger.info("[Mock邮件] to=%s title=%s", recipients, title)
        return {"success": True, "mock": True, "message": f"Mock 邮件已记录日志 (收件人 {len(recipients)})"}

    msg = MIMEText(message, "plain", "utf-8")
    msg["Subject"] = Header(title, "utf-8")
    msg["From"] = formataddr((sender_name, sender))
    msg["To"] = ", ".join(recipients)

    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=10, context=ssl.create_default_context()) as smtp:
                smtp.login(username, password)
                smtp.sendmail(sender, recipients, msg.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=10) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                smtp.login(username, password)
                smtp.sendmail(sender, recipients, msg.as_string())
        logger.info("告警邮件发送成功 | to=%s title=%s", recipients, title)
        return {"success": True, "message": f"邮件已发送至 {len(recipients)} 人"}
    except Exception as e:
        logger.error("告警邮件发送失败 | to=%s error=%s", recipients, e)
        return {"success": False, "error": str(e)}


# ─────────────────────────────────────────────
# 短信渠道 (复用阿里云 SDK 客户端，告警专用模板)
# ─────────────────────────────────────────────

def _send_sms(cfg: dict, phones: list[str], event: dict[str, Any]) -> dict[str, Any]:
    if not phones:
        return {"success": False, "error": "无收件手机号"}

    template_code = cfg.get("template_code", "")
    sign_name = cfg.get("sign_name", "")
    if not template_code:
        masked = [p[:3] + "****" + p[-4:] if len(p) > 7 else p for p in phones]
        logger.info("[Mock短信] to=%s event=%s (告警模板未配置)", masked, event.get("title"))
        return {"success": True, "mock": True, "message": f"Mock 短信已记录日志 (收件人 {len(phones)})"}

    try:
        from auth.sms_service import _get_alibaba_client  # 复用懒加载客户端
        client = _get_alibaba_client()
    except Exception as e:
        return {"success": False, "error": f"短信客户端导入失败: {e}"}
    if client is None:
        return {"success": False, "error": "阿里云短信客户端不可用"}

    try:
        from alibabacloud_dysmsapi20170525 import models as dysmsapi_models
        from alibabacloud_tea_util import models as util_models

        # 按模板参数键从 event 提取值 (模板如 "产线${line}发生${level}级停线告警")；
        # 缺失的键给非空缺省值 (如验证码模板 code)，避免阿里云因空参数拒发
        param_keys = cfg.get("template_params", [])
        template_param = json.dumps(
            {k: (str(event.get(k) or "000000"))[:20] for k in param_keys}, ensure_ascii=False
        )

        results, failed = [], []
        for phone in phones:
            req = dysmsapi_models.SendSmsRequest(
                phone_numbers=phone,
                sign_name=sign_name,
                template_code=template_code,
                template_param=template_param,
            )
            resp = client.send_sms_with_options(req, util_models.RuntimeOptions())
            code = resp.body.code
            if code == "OK":
                results.append(phone)
            else:
                failed.append(f"{phone}:{code}")

        if failed:
            logger.warning("告警短信部分失败 | ok=%d failed=%s", len(results), failed)
            return {"success": bool(results), "sent": len(results), "failed": failed}
        logger.info("告警短信发送成功 | count=%d", len(results))
        return {"success": True, "sent": len(results)}
    except Exception as e:
        logger.error("告警短信发送失败 | error=%s", e)
        return {"success": False, "error": str(e)}


# ─────────────────────────────────────────────
# Webhook 渠道 (钉钉 / 飞书 机器人)
# ─────────────────────────────────────────────

def _send_webhook(cfg: dict, title: str, message: str) -> dict[str, Any]:
    url = cfg.get("url", "")
    if not url:
        logger.info("[MockWebhook] title=%s", title)
        return {"success": True, "mock": True, "message": "Mock Webhook 已记录日志"}

    hook_type = cfg.get("type", "dingtalk")
    if hook_type == "feishu":
        body = {"msg_type": "text", "content": {"text": f"{title}\n{message}"}}
    else:  # dingtalk
        body = {"msgtype": "text", "text": {"content": f"{title}\n{message}"}}

    try:
        import httpx

        resp = httpx.post(url, json=body, timeout=10)
        resp.raise_for_status()
        logger.info("Webhook 告警推送成功 | type=%s title=%s", hook_type, title)
        return {"success": True, "status_code": resp.status_code}
    except Exception as e:
        logger.error("Webhook 告警推送失败 | error=%s", e)
        return {"success": False, "error": str(e)}


# ─────────────────────────────────────────────
# 统一门面
# ─────────────────────────────────────────────

def _collect_recipients(config: dict, groups: list[str]) -> tuple[list[str], list[str]]:
    """按分组收集收件人，返回 (emails, phones)，均去重保序。"""
    emails: list[str] = []
    phones: list[str] = []
    all_groups = config.get("recipients", {})
    for g in groups:
        grp = all_groups.get(g, {})
        for e in grp.get("emails", []):
            if e and e not in emails:
                emails.append(e)
        for p in grp.get("phones", []):
            if p and p not in phones:
                phones.append(p)
    return emails, phones


def send_alert(event: dict[str, Any]) -> dict[str, Any]:
    """发送一条告警事件到按级别路由的所有渠道。

    Args:
        event: {
            "level":     告警级别 warning/major/severe/critical (必填),
            "title":     标题 (必填),
            "message":   正文 (必填),
            "dedup_key": 节流去重键 (可选，默认 title),
            # ── 事件级覆盖（可选，缺省时按 notify_config 级别路由） ──
            "channels":          ["email","sms","webhook"],  覆盖渠道列表
            "groups":            ["ops","line1"],            覆盖收件人分组
            "throttle_seconds":  300,                        覆盖节流窗口
            ...          其它字段可作为短信模板参数 (如 line/level),
        }

    Returns:
        {"sent": bool, "throttled": bool, "channels": {channel: result}}
    """
    config = _load_config()
    level = str(event.get("level", "warning")).lower()
    if level not in VALID_LEVELS:
        level = "warning"
    title = event.get("title", "产线告警")
    message = event.get("message", "")

    # 1. 节流去重（支持事件级覆盖窗口）
    dedup_key = event.get("dedup_key") or title
    window = int(event.get("throttle_seconds") or config.get("throttle_seconds", 1800))
    if not _check_throttle(dedup_key, window):
        logger.info("告警节流跳过 | dedup_key=%s window=%ds", dedup_key, window)
        return {"sent": False, "throttled": True, "channels": {}}

    # 2. 按级别路由（支持事件级覆盖渠道与分组）
    routing = config.get("routing", {}).get(level, {})
    route_channels = event.get("channels") or routing.get("channels", ["email"])
    groups = event.get("groups") or routing.get("groups", [])
    emails, phones = _collect_recipients(config, groups)

    channels_cfg = config.get("channels", {})
    results: dict[str, Any] = {}

    # 3. 各渠道发送 (失败隔离)
    for ch in route_channels:
        ch_cfg = channels_cfg.get(ch, {})
        if not ch_cfg.get("enabled", False):
            results[ch] = {"success": False, "skipped": True, "error": "渠道未启用"}
            continue
        try:
            if ch == "email":
                results[ch] = _send_email(ch_cfg, emails, title, message)
            elif ch == "sms":
                results[ch] = _send_sms(ch_cfg, phones, event)
            elif ch == "webhook":
                results[ch] = _send_webhook(ch_cfg, title, message)
            else:
                results[ch] = {"success": False, "error": f"未知渠道 {ch}"}
        except Exception as e:  # 兜底隔离，不让单渠道异常炸掉整体
            logger.exception("通知渠道 %s 异常 | error=%s", ch, e)
            results[ch] = {"success": False, "error": str(e)}

    sent = any(r.get("success") for r in results.values())
    logger.info(
        "告警通知完成 | level=%s title=%s sent=%s channels=%s",
        level, title, sent, {k: v.get("success") for k, v in results.items()},
    )
    return {"sent": sent, "throttled": False, "channels": results}


def test_channels() -> dict[str, Any]:
    """向所有已启用渠道发送一条测试消息 (绕过节流)，返回 per-channel 状态。"""
    config = reload_config()
    channels_cfg = config.get("channels", {})
    title = "【测试】告警通知渠道连通性测试"
    message = f"这是一条测试消息，发送时间 {time.strftime('%Y-%m-%d %H:%M:%S')}。收到即代表该渠道配置正确。"

    # 测试使用所有分组的收件人
    all_group_names = list(config.get("recipients", {}).keys())
    emails, phones = _collect_recipients(config, all_group_names)

    results: dict[str, Any] = {}
    for ch, ch_cfg in channels_cfg.items():
        if not ch_cfg.get("enabled", False):
            results[ch] = {"success": False, "skipped": True, "error": "渠道未启用"}
            continue
        try:
            if ch == "email":
                results[ch] = _send_email(ch_cfg, emails, title, message)
            elif ch == "sms":
                results[ch] = _send_sms(ch_cfg, phones, {"title": title, "line": "TEST", "level": "test"})
            elif ch == "webhook":
                results[ch] = _send_webhook(ch_cfg, title, message)
        except Exception as e:
            results[ch] = {"success": False, "error": str(e)}
    return results
