# -*- coding: utf-8 -*-
"""巡检告警的通知分发 —— 邮件 / 短信 / Webhook 三通道。

## 职责边界

``inspect_service.run_task`` 判定出「本轮新增了哪些告警」之后，**唯一的对外
动作**就是调 :func:`dispatch`。本模块只做三件事：**选通道 → 渲染文案 → 发出去**，
不参与判定、不写 ``inspect_alarm`` 的业务字段（只碰 ``notify_count`` /
``last_notify_at`` 这两个投递计数）。

## 三条约定的红线

**1. 永不抛异常。**
邮件/短信都是外网依赖，断网、被限流、SMTP 拒登都是常态。``dispatch`` 把每一
个通道的失败都收敛成 ``{"sent": n, "failed": n}`` + 一行 ``notify_failed`` 留痕。
巡检的结论（哪条告警成立）绝不能被「邮件发不出去」污染 —— 台账先落库，通知是
事后动作，发不出去下次再发。

**2. 人已经处理过的不再打扰。**
``已静默`` / ``已闭环`` 直接跳过；``mute_until`` 未到期也跳过；同一条告警在
``dedupe_minutes`` 内只通知一次（按 ``inspect_alarm.last_notify_at`` 判断）。
这三层都在**扇出到通道之前**做，所以不会出现「邮件静默了但短信还在响」。

**3. 通道缺失要能说清楚原因，而不是静默失败。**
``GET /inspect/notify/channels`` 返回每个通道的 ``configured`` / ``reason``
（例如「未配置 SMTP 主机」「未安装阿里云短信 SDK」）。现场最常见的问题是
「配了但没生效」，把原因摆到页面上，比让人去翻日志强。

## 两份配置，分开提交

- ``conf/notify_channels.json`` —— **业务路由**（哪些种类/等级走哪个通道、收件人
  名单、去重窗口）。进仓库，跟 ``conf/inspect_plans.json`` 一起被审阅。
- ``config/notify_config.json`` —— **凭据**（SMTP 口令、短信 AccessKey）。
  ``.gitignore`` 忽略，只提交 ``.example.json``。环境变量优先级最高。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import smtplib
import ssl
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate
from pathlib import Path
from typing import Any

from core import paths, sqlite_store
from services import inspect_service

__all__ = [
    "CHANNEL_NAMES",
    "load_routing",
    "load_credentials",
    "describe_channels",
    "dispatch",
    "send_test",
]

LOGGER = logging.getLogger("huaxiang.inspect.notify")

CHANNEL_NAMES = {"email": "邮件", "sms": "短信", "webhook": "Webhook（企业微信/钉钉）"}

#: ``conf/notify_channels.json`` 缺失时的兜底路由：只发邮件，只发红灯/判异。
DEFAULT_ROUTING: dict[str, Any] = {
    "enabled": True,
    "dedupe_minutes": 60,
    "max_per_run": 20,
    "channels": {
        "email": {"enabled": True, "min_level": "判异", "recipients": [], "cc": []},
        "sms": {"enabled": False, "min_level": "红灯", "recipients": []},
        "webhook": {"enabled": False, "min_level": "判异"},
    },
    "routes": [],
}

#: ``config/notify_config.json`` 缺失时的兜底凭据（全空 = 未配置）。
DEFAULT_CREDENTIALS: dict[str, Any] = {
    "email": {
        "host": "",
        "port": 465,
        "ssl": True,
        "starttls": False,
        "user": "",
        "password": "",
        "from": "",
        "from_name": "华翔例行化巡检",
    },
    "sms": {
        "provider": "aliyun",
        "access_key_id": "",
        "access_key_secret": "",
        "region": "cn-hangzhou",
        "sign_name": "",
        "template_code": "",
        "url": "",
        "method": "POST",
        "token": "",
    },
    "webhook": {"url": "", "token": "", "provider": "wecom"},
}

_LEVEL_RANK = inspect_service.LEVEL_RANK
_SQL_TIME = "%Y-%m-%d %H:%M:%S"


# ------------------------------------------------------------------ 配置
def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _env(*names: str) -> str:
    for name in names:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def _env_bool(*names: str) -> bool | None:
    raw = _env(*names).lower()
    if not raw:
        return None
    return raw not in {"0", "false", "no", "off"}


def _env_int(*names: str) -> int | None:
    raw = _env(*names)
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def load_routing() -> dict[str, Any]:
    """业务路由：``conf/notify_channels.json``（可提交，不含凭据）。"""
    raw = _read_json(paths.CONF_DIR / "notify_channels.json")
    routing = {**DEFAULT_ROUTING, **{k: v for k, v in raw.items() if not k.startswith("_")}}
    channels = {name: dict(spec) for name, spec in DEFAULT_ROUTING["channels"].items()}
    for name, spec in (raw.get("channels") or {}).items():
        if isinstance(spec, dict):
            channels[name] = {**channels.get(name, {}), **spec}
    routing["channels"] = channels
    # 环境变量只允许「关」不允许「强制开」：强制开会让「忘了配收件人」变成静默失败。
    if _env("INSPECT_NOTIFY").lower() in {"0", "false", "no", "off"}:
        routing["enabled"] = False
    return routing


def load_credentials() -> dict[str, Any]:
    """投递凭据：``config/notify_config.json`` → 环境变量覆盖。"""
    raw = _read_json(paths.CONFIG_DIR / "notify_config.json")
    creds: dict[str, Any] = {}
    for name, defaults in DEFAULT_CREDENTIALS.items():
        section = raw.get(name) if isinstance(raw.get(name), dict) else {}
        creds[name] = {**defaults, **{k: v for k, v in section.items() if not k.startswith("_")}}

    email = creds["email"]
    email["host"] = _env("NOTIFY_SMTP_HOST", "SMTP_HOST") or email["host"]
    email["port"] = _env_int("NOTIFY_SMTP_PORT") or int(email.get("port") or 465)
    email["user"] = _env("NOTIFY_SMTP_USER", "SMTP_USER") or email["user"]
    email["password"] = _env("NOTIFY_SMTP_PASSWORD", "SMTP_PASSWORD") or email["password"]
    email["from"] = _env("NOTIFY_SMTP_FROM") or email.get("from") or email["user"]
    if _env_bool("NOTIFY_SMTP_SSL") is not None:
        email["ssl"] = bool(_env_bool("NOTIFY_SMTP_SSL"))
    if _env_bool("NOTIFY_SMTP_STARTTLS") is not None:
        email["starttls"] = bool(_env_bool("NOTIFY_SMTP_STARTTLS"))

    sms = creds["sms"]
    sms["provider"] = _env("NOTIFY_SMS_PROVIDER") or sms.get("provider") or "aliyun"
    sms["access_key_id"] = _env("NOTIFY_SMS_ACCESS_KEY_ID", "ALIYUN_ACCESS_KEY_ID") or sms["access_key_id"]
    sms["access_key_secret"] = (
        _env("NOTIFY_SMS_ACCESS_KEY_SECRET", "ALIYUN_ACCESS_KEY_SECRET") or sms["access_key_secret"]
    )
    sms["region"] = _env("NOTIFY_SMS_REGION") or sms.get("region") or "cn-hangzhou"
    sms["sign_name"] = _env("NOTIFY_SMS_SIGN_NAME") or sms["sign_name"]
    sms["template_code"] = _env("NOTIFY_SMS_TEMPLATE_CODE") or sms["template_code"]
    sms["url"] = _env("NOTIFY_SMS_URL") or sms["url"]
    sms["token"] = _env("NOTIFY_SMS_TOKEN") or sms["token"]

    webhook = creds["webhook"]
    webhook["url"] = _env("NOTIFY_WEBHOOK_URL") or webhook["url"]
    webhook["token"] = _env("NOTIFY_WEBHOOK_TOKEN") or webhook["token"]

    return creds


def _channel_readiness(name: str, routing: dict[str, Any], creds: dict[str, Any]) -> tuple[bool, str]:
    """``(能否发送, 不能发送的原因)``。原因会原样出现在页面上。"""
    spec = routing["channels"].get(name) or {}
    if not spec.get("enabled"):
        return False, "通道未启用（conf/notify_channels.json → channels.%s.enabled）" % name
    if name == "email":
        cfg = creds["email"]
        if not cfg.get("host"):
            return False, "未配置 SMTP 主机（NOTIFY_SMTP_HOST 或 config/notify_config.json）"
        if not (spec.get("recipients") or []):
            return False, "未配置收件人（conf/notify_channels.json → channels.email.recipients）"
        return True, ""
    if name == "sms":
        cfg = creds["sms"]
        if not (spec.get("recipients") or []):
            return False, "未配置短信接收号码（conf/notify_channels.json → channels.sms.recipients）"
        if str(cfg.get("provider") or "aliyun") == "http":
            if not cfg.get("url"):
                return False, "未配置短信网关地址（NOTIFY_SMS_URL）"
            return True, ""
        if not (cfg.get("access_key_id") and cfg.get("access_key_secret")):
            return False, "未配置阿里云 AccessKey（NOTIFY_SMS_ACCESS_KEY_ID / _SECRET）"
        if not (cfg.get("sign_name") and cfg.get("template_code")):
            return False, "未配置短信签名或模板 CODE（NOTIFY_SMS_SIGN_NAME / _TEMPLATE_CODE）"
        try:  # 延迟探测 SDK，缺包时给出可操作的提示
            import alibabacloud_dysmsapi20170525  # noqa: F401
        except ImportError:
            return False, "未安装阿里云短信 SDK（pip install alibabacloud_dysmsapi20170525）"
        return True, ""
    if name == "webhook":
        if not creds["webhook"].get("url"):
            return False, "未配置 Webhook 地址（NOTIFY_WEBHOOK_URL）"
        return True, ""
    return False, f"未知通道：{name}"


def describe_channels() -> dict[str, Any]:
    """``GET /inspect/notify/channels``：通道是否可用 + 不可用的原因。**不含凭据**。"""
    routing = load_routing()
    creds = load_credentials()
    items: list[dict[str, Any]] = []
    for name, label in CHANNEL_NAMES.items():
        spec = routing["channels"].get(name) or {}
        ready, reason = _channel_readiness(name, routing, creds)
        items.append(
            {
                "channel": name,
                "name": label,
                "enabled": bool(spec.get("enabled")),
                "ready": ready,
                "reason": reason,
                "minLevel": spec.get("min_level") or "预警",
                "kinds": list(spec.get("kinds") or []),
                "recipients": list(spec.get("recipients") or []) if name != "webhook" else [],
                "cc": list(spec.get("cc") or []) if name == "email" else [],
            }
        )
    return {
        "enabled": bool(routing.get("enabled", True)),
        "dedupeMinutes": int(routing.get("dedupe_minutes") or 60),
        "maxPerRun": int(routing.get("max_per_run") or 20),
        "channels": items,
        "routes": list(routing.get("routes") or []),
        "ready": any(item["ready"] for item in items),
    }


# ------------------------------------------------------------------ 选目标
def _now() -> dt.datetime:
    return dt.datetime.now(tz=inspect_service.TZ)


def _sql_time(value: dt.datetime | None = None) -> str:
    return (value or _now()).strftime(_SQL_TIME)


def _parse_time(value: Any) -> dt.datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in (_SQL_TIME, "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return dt.datetime.strptime(text[:19], fmt).replace(tzinfo=inspect_service.TZ)
        except ValueError:
            continue
    return None


def _fetch_alarms(alarm_ids: list[str]) -> list[dict[str, Any]]:
    if not alarm_ids:
        return []
    marks = ", ".join("?" for _ in alarm_ids)
    rows = sqlite_store.query(
        "SELECT alarm_id, kind, level, status, subject, title, detail, metric, value, "
        "threshold, unit, rule_code, rule_name, bucket, occur_count, first_seen_at, "
        "last_seen_at, mute_until, last_notify_at, notify_count, rw_no "
        f"FROM inspect_alarm WHERE alarm_id IN ({marks})",
        tuple(alarm_ids),
    )
    order = {alarm_id: index for index, alarm_id in enumerate(alarm_ids)}
    return sorted(rows, key=lambda row: order.get(str(row.get("alarm_id")), 999))


def _kind_threshold(routing: dict[str, Any], kind: str, channel: str, default: str) -> str:
    """``routes`` 里按种类覆盖等级阈值；没写就用通道自己的 ``min_level``。"""
    for route in routing.get("routes") or []:
        if not isinstance(route, dict):
            continue
        if str(route.get("kind") or "") != kind:
            continue
        if channel not in (route.get("channels") or []):
            continue
        return str(route.get("min_level") or default)
    return default


def _eligible(
    alarm: dict[str, Any],
    routing: dict[str, Any],
    creds: dict[str, Any],
    *,
    channel: str,
    now: dt.datetime,
) -> tuple[bool, str]:
    """``(是否可发, 抑制原因)``。"""
    status = str(alarm.get("status") or "")
    if status in {"已静默", "已闭环"}:
        return False, f"已是{status}"
    mute_until = _parse_time(alarm.get("mute_until"))
    if mute_until is not None and mute_until > now:
        return False, "静默期未结束"
    spec = routing["channels"].get(channel) or {}
    kinds = spec.get("kinds") or []
    kind = str(alarm.get("kind") or "")
    if kinds and kind not in kinds:
        return False, f"该通道不收 {kind}"
    threshold = _kind_threshold(routing, kind, channel, str(spec.get("min_level") or "预警"))
    level = str(alarm.get("level") or "预警")
    if _LEVEL_RANK.get(level, 1) < _LEVEL_RANK.get(threshold, 1):
        return False, f"{level} 低于通道阈值 {threshold}"
    dedupe = int(routing.get("dedupe_minutes") or 0)
    if dedupe > 0:
        last = _parse_time(alarm.get("last_notify_at"))
        if last is not None and (now - last).total_seconds() < dedupe * 60:
            return False, f"{dedupe} 分钟内已通知过"
    return True, ""


# ------------------------------------------------------------------ 渲染
_LEVEL_FLAG = {"红灯": "🔴", "判异": "🟠", "预警": "🟡"}


def _text_lines(alarms: list[dict[str, Any]], *, run_id: str = "", task_id: str = "") -> list[str]:
    stamp = _now().strftime("%Y-%m-%d %H:%M")
    lines = [f"【华翔例行化巡检】{stamp} 新增 {len(alarms)} 条告警"]
    if task_id:
        lines.append(f"巡检计划：{task_id}" + (f"（运行 {run_id}）" if run_id else ""))
    lines.append("")
    for alarm in alarms:
        flag = _LEVEL_FLAG.get(str(alarm.get("level")), "•")
        lines.append(
            f"{flag} [{alarm.get('level')}] {alarm.get('title') or alarm.get('subject')}"
        )
        detail = str(alarm.get("detail") or "").strip()
        if detail:
            lines.append(f"    {detail}")
        metric = str(alarm.get("metric") or "").strip()
        if metric:
            value = alarm.get("value")
            threshold = alarm.get("threshold")
            unit = alarm.get("unit") or ""
            lines.append(f"    指标：{metric} = {value}{unit}（阈值 {threshold}{unit}）")
        if alarm.get("occur_count"):
            lines.append(f"    累计出现 {alarm.get('occur_count')} 次，最近 {alarm.get('last_seen_at')}")
        lines.append(f"    告警编号：{alarm.get('alarm_id')}")
        lines.append("")
    lines.append("— 本邮件由华翔 MES 例行化巡检中心自动发送，请勿直接回复。")
    return lines


def _render_html(alarms: list[dict[str, Any]], *, run_id: str = "", task_id: str = "") -> str:
    rows: list[str] = []
    for alarm in alarms:
        flag = _LEVEL_FLAG.get(str(alarm.get("level")), "•")
        rows.append(
            "<tr>"
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;white-space:nowrap">{flag} {alarm.get("level")}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee">{_escape(alarm.get("title") or alarm.get("subject"))}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee">{_escape(alarm.get("detail"))}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;white-space:nowrap">'
            f'{_escape(alarm.get("metric"))} = {_escape(alarm.get("value"))}{_escape(alarm.get("unit"))}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;white-space:nowrap">{_escape(alarm.get("alarm_id"))}</td>'
            "</tr>"
        )
    head = (
        "<tr>"
        '<th align="left" style="padding:6px 10px;background:#f5f7fa">等级</th>'
        '<th align="left" style="padding:6px 10px;background:#f5f7fa">告警</th>'
        '<th align="left" style="padding:6px 10px;background:#f5f7fa">详情</th>'
        '<th align="left" style="padding:6px 10px;background:#f5f7fa">指标</th>'
        '<th align="left" style="padding:6px 10px;background:#f5f7fa">编号</th>'
        "</tr>"
    )
    subtitle = f"巡检计划 {_escape(task_id)}" + (f" · 运行 {_escape(run_id)}" if run_id else "")
    return (
        '<div style="font-family:Segoe UI,Microsoft YaHei,sans-serif;font-size:13px;color:#1f2d3d">'
        f'<h3 style="margin:0 0 4px">华翔例行化巡检 · 新增 {len(alarms)} 条告警</h3>'
        f'<div style="color:#606266;margin-bottom:12px">{_now().strftime("%Y-%m-%d %H:%M")} · {subtitle}</div>'
        f'<table style="border-collapse:collapse;width:100%">{head}{"".join(rows)}</table>'
        '<div style="color:#909399;margin-top:12px">本邮件由华翔 MES 例行化巡检中心自动发送，请勿直接回复。</div>'
        "</div>"
    )


def _escape(value: Any) -> str:
    text = "" if value is None else str(value)
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _subject_of(alarms: list[dict[str, Any]]) -> str:
    red = sum(1 for alarm in alarms if str(alarm.get("level")) == "红灯")
    top = str(alarms[0].get("title") or alarms[0].get("subject") or "") if alarms else ""
    prefix = f"[巡检][红灯{red}]" if red else "[巡检]"
    return f"{prefix} {top}"[:120]


# ------------------------------------------------------------------ 发送
def _send_email(
    creds: dict[str, Any],
    spec: dict[str, Any],
    alarms: list[dict[str, Any]],
    *,
    run_id: str,
    task_id: str,
    subject: str = "",
    body_text: list[str] | None = None,
) -> tuple[bool, str]:
    cfg = creds["email"]
    host = str(cfg.get("host") or "").strip()
    if not host:
        return False, "未配置 SMTP 主机"
    recipients = [str(item) for item in (spec.get("recipients") or []) if str(item).strip()]
    if not recipients:
        return False, "未配置收件人"
    cc = [str(item) for item in (spec.get("cc") or []) if str(item).strip()]
    sender = str(cfg.get("from") or cfg.get("user") or "").strip()
    if not sender:
        return False, "未配置发件人（from）"

    message = MIMEMultipart("alternative")
    message["Subject"] = Header(subject or _subject_of(alarms), "utf-8")
    message["From"] = formataddr((str(cfg.get("from_name") or "华翔例行化巡检"), sender))
    message["To"] = ", ".join(recipients)
    if cc:
        message["Cc"] = ", ".join(cc)
    message["Date"] = formatdate(localtime=True)
    text = "\n".join(body_text or _text_lines(alarms, run_id=run_id, task_id=task_id))
    message.attach(MIMEText(text, "plain", "utf-8"))
    message.attach(MIMEText(_render_html(alarms, run_id=run_id, task_id=task_id), "html", "utf-8"))

    port = int(cfg.get("port") or 465)
    timeout = int(cfg.get("timeout_s") or 15)
    try:
        if bool(cfg.get("ssl")):
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl.create_default_context()) as server:
                if cfg.get("user"):
                    server.login(str(cfg["user"]), str(cfg.get("password") or ""))
                server.sendmail(sender, recipients + cc, message.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                server.ehlo()
                if bool(cfg.get("starttls")):
                    server.starttls(context=ssl.create_default_context())
                    server.ehlo()
                if cfg.get("user"):
                    server.login(str(cfg["user"]), str(cfg.get("password") or ""))
                server.sendmail(sender, recipients + cc, message.as_string())
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    return True, ""


def _sms_content(alarms: list[dict[str, Any]]) -> str:
    top = alarms[0] if alarms else {}
    return (
        f"华翔巡检：新增{len(alarms)}条告警，"
        f"{top.get('level')}｜{str(top.get('title') or top.get('subject') or '')[:40]}"
    )


def _send_sms(
    creds: dict[str, Any],
    spec: dict[str, Any],
    alarms: list[dict[str, Any]],
    *,
    run_id: str,
    task_id: str,
    content: str = "",
) -> tuple[bool, str]:
    cfg = creds["sms"]
    phones = [str(item) for item in (spec.get("recipients") or []) if str(item).strip()]
    if not phones:
        return False, "未配置短信接收号码"
    text = content or _sms_content(alarms)
    provider = str(cfg.get("provider") or "aliyun").lower()

    if provider == "http":
        return _send_sms_http(cfg, phones, text)

    try:
        from alibabacloud_dysmsapi20170525 import models as dysms_models
        from alibabacloud_dysmsapi20170525.client import Client
        from alibabacloud_tea_openapi import models as open_api_models
    except ImportError as exc:
        return False, f"未安装阿里云短信 SDK：{exc}"

    access_key_id = str(cfg.get("access_key_id") or "")
    access_key_secret = str(cfg.get("access_key_secret") or "")
    sign_name = str(cfg.get("sign_name") or "")
    template_code = str(cfg.get("template_code") or "")
    if not (access_key_id and access_key_secret and sign_name and template_code):
        return False, "阿里云短信的 AccessKey / 签名 / 模板 未配置完整"

    template_param = json.dumps(
        {
            "count": str(len(alarms)),
            "level": str(alarms[0].get("level") or "") if alarms else "",
            "title": str(alarms[0].get("title") or "")[:20] if alarms else "",
        },
        ensure_ascii=False,
    )
    try:
        client = Client(
            open_api_models.Config(
                access_key_id=access_key_id,
                access_key_secret=access_key_secret,
                region_id=str(cfg.get("region") or "cn-hangzhou"),
            )
        )
        request = dysms_models.SendSmsRequest(
            phone_numbers=",".join(phones),
            sign_name=sign_name,
            template_code=template_code,
            template_param=template_param,
        )
        response = client.send_sms(request)
        code = str(getattr(getattr(response, "body", None), "code", "") or "")
        if code and code != "OK":
            return False, f"阿里云返回 {code}：{getattr(response.body, 'message', '')}"
    except Exception as exc:  # noqa: BLE001 - 第三方 SDK 的异常类型不可控
        return False, f"{type(exc).__name__}: {exc}"
    return True, ""


def _send_sms_http(cfg: dict[str, Any], phones: list[str], content: str) -> tuple[bool, str]:
    """通用 HTTP 短信网关（国内大多数厂内网关是这个形状）。"""
    import httpx

    url = str(cfg.get("url") or "")
    if not url:
        return False, "未配置短信网关地址"
    method = str(cfg.get("method") or "POST").upper()
    payload = {"phone": ",".join(phones), "content": content}
    headers = {"Content-Type": "application/json"}
    token = str(cfg.get("token") or "")
    params = {"token": token} if token else None
    try:
        with httpx.Client(timeout=10.0) as client:
            if method == "GET":
                payload["token"] = token
                response = client.get(url, params=payload)
            else:
                response = client.post(url, json=payload, headers=headers, params=params)
        if response.status_code >= 400:
            return False, f"网关返回 HTTP {response.status_code}：{response.text[:120]}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return True, ""


def _send_webhook(
    creds: dict[str, Any],
    alarms: list[dict[str, Any]],
    *,
    run_id: str,
    task_id: str,
    content: str = "",
) -> tuple[bool, str]:
    import httpx

    cfg = creds["webhook"]
    url = str(cfg.get("url") or "")
    if not url:
        return False, "未配置 Webhook 地址"
    text = content or "\n".join(_text_lines(alarms, run_id=run_id, task_id=task_id))
    body = {"msgtype": "text", "text": {"content": text}}
    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.post(url, json=body)
        if response.status_code >= 400:
            return False, f"Webhook 返回 HTTP {response.status_code}：{response.text[:120]}"
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        code = payload.get("errcode", payload.get("code", 0)) if isinstance(payload, dict) else 0
        if code not in (0, "0", None):
            return False, f"Webhook 返回 {code}：{payload.get('errmsg') or payload.get('message')}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return True, ""


# ------------------------------------------------------------------ 投递
def _mark_notified(alarm_ids: list[str], *, at: str) -> None:
    if not alarm_ids:
        return
    marks = ", ".join("?" for _ in alarm_ids)
    sqlite_store.execute(
        f"UPDATE inspect_alarm SET notify_count = notify_count + 1, last_notify_at = ? "
        f"WHERE alarm_id IN ({marks})",
        (at, *alarm_ids),
    )


def dispatch(
    *,
    created_alarm_ids: Any = None,
    task_id: str = "",
    run_id: str = "",
) -> dict[str, Any]:
    """把本轮新增告警分发到各通道。**永不抛异常**。

    返回 ``{"sent", "failed", "suppressed", "channels", "details", "skipped"}``：

    - ``sent`` / ``failed`` 以**通道次数**计（一封邮件算 1，一条短信算 1）；
    - ``suppressed`` 是被红线挡掉的**告警条数**（静默/已闭环/去重/低于阈值）；
    - ``channels`` 是实际发送成功的通道名列表，写进 ``inspect_run.meta``。
    """
    result: dict[str, Any] = {
        "sent": 0,
        "failed": 0,
        "suppressed": 0,
        "channels": [],
        "details": [],
        "skipped": [],
    }
    alarm_ids = [str(item).strip() for item in (created_alarm_ids or []) if str(item).strip()]
    if not alarm_ids:
        result["skipped"].append("本轮没有新增告警")
        return result

    try:
        routing = load_routing()
        creds = load_credentials()
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"通知配置读取失败：{type(exc).__name__}: {exc}"
        return result

    if not routing.get("enabled", True):
        result["skipped"].append("通知总开关关闭（conf/notify_channels.json → enabled）")
        return result

    cap = int(routing.get("max_per_run") or 0)
    if cap > 0 and len(alarm_ids) > cap:
        result["skipped"].append(f"超出单轮上限 {cap}，其余 {len(alarm_ids) - cap} 条不再通知")
        alarm_ids = alarm_ids[:cap]

    now = _now()
    try:
        alarms = _fetch_alarms(alarm_ids)
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"告警读取失败：{type(exc).__name__}: {exc}"
        return result
    if not alarms:
        result["skipped"].append("告警已不存在")
        return result

    ready: list[str] = []
    for name in CHANNEL_NAMES:
        ok, reason = _channel_readiness(name, routing, creds)
        if ok:
            ready.append(name)
        elif routing["channels"].get(name, {}).get("enabled"):
            result["details"].append({"channel": name, "status": "unavailable", "reason": reason})
    if not ready:
        result["skipped"].append("没有可用通知通道")
        return result

    stamp = _sql_time(now)
    notified_ids: list[str] = []
    for channel in ready:
        targets: list[dict[str, Any]] = []
        for alarm in alarms:
            ok, reason = _eligible(alarm, routing, creds, channel=channel, now=now)
            if ok:
                targets.append(alarm)
            else:
                result["suppressed"] += 1
                result["details"].append(
                    {
                        "channel": channel,
                        "alarmId": alarm.get("alarm_id"),
                        "status": "suppressed",
                        "reason": reason,
                    }
                )
        if not targets:
            continue

        spec = routing["channels"].get(channel) or {}
        if channel == "email":
            sent, detail = _send_email(
                creds, spec, targets, run_id=run_id, task_id=task_id
            )
        elif channel == "sms":
            sent, detail = _send_sms(creds, spec, targets, run_id=run_id, task_id=task_id)
        else:
            sent, detail = _send_webhook(creds, targets, run_id=run_id, task_id=task_id)

        if sent:
            result["sent"] += 1
            result["channels"].append(channel)
            result["details"].append(
                {"channel": channel, "status": "sent", "alarms": len(targets)}
            )
            notified_ids.extend(str(alarm.get("alarm_id")) for alarm in targets)
        else:
            result["failed"] += 1
            result["details"].append({"channel": channel, "status": "failed", "reason": detail})
            LOGGER.warning("巡检通知发送失败 | channel=%s | %s", channel, detail)
            for alarm in targets:
                try:
                    inspect_service._log_action(  # noqa: SLF001 - 同包内的台账写入
                        "notify_failed",
                        alarm_id=str(alarm.get("alarm_id")),
                        task_id=task_id,
                        operator="system",
                        note=f"{CHANNEL_NAMES.get(channel, channel)}发送失败：{detail}",
                        meta={"channel": channel, "runId": run_id, "error": detail},
                    )
                except Exception:  # noqa: BLE001 - 留痕失败不影响结论
                    pass

    if notified_ids:
        unique = sorted(set(notified_ids))
        try:
            _mark_notified(unique, at=stamp)
        except Exception as exc:  # noqa: BLE001
            result["error"] = f"投递计数写入失败：{type(exc).__name__}: {exc}"
        for alarm_id in unique:
            try:
                inspect_service._log_action(  # noqa: SLF001
                    "notified",
                    alarm_id=alarm_id,
                    task_id=task_id,
                    operator="system",
                    note="已通过 " + "、".join(result["channels"]) + " 通知",
                    meta={"channels": result["channels"], "runId": run_id},
                )
            except Exception:  # noqa: BLE001
                pass

    return result


def send_test(*, channel: str = "email", to: str = "", note: str = "这是一条巡检通知连通性测试") -> dict[str, Any]:
    """``POST /inspect/notify/test``：手工发一条测试消息，验证凭据配好没有。"""
    name = str(channel or "email").strip().lower()
    if name not in CHANNEL_NAMES:
        from core.api_errors import ApiError, ErrorCode

        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"未知通道：{channel}",
            hint="可选 email / sms / webhook",
        )
    routing = load_routing()
    creds = load_credentials()
    spec = dict(routing["channels"].get(name) or {})
    if to:
        spec["recipients"] = [to]
    # 测试发送不看通道开关（否则「先关着调通再开」这种正常流程走不通），
    # 只检查凭据/收件人是否齐备。
    probe = {**routing, "channels": {**routing["channels"], name: {**spec, "enabled": True}}}
    ok, reason = _channel_readiness(name, probe, creds)
    if not ok:
        return {"channel": name, "name": CHANNEL_NAMES[name], "sent": False, "reason": reason}

    fake = [
        {
            "alarm_id": "ALM-TEST-0000000000",
            "kind": "custom",
            "level": "红灯",
            "subject": "通知通道连通性测试",
            "title": f"{CHANNEL_NAMES[name]}通道连通性测试",
            "detail": note,
            "metric": "testSignal",
            "value": "1",
            "threshold": "1",
            "unit": "",
            "occur_count": 1,
            "last_seen_at": _sql_time(),
        }
    ]
    if name == "email":
        sent, detail = _send_email(creds, spec, fake, run_id="", task_id="TEST", subject="[巡检] 通知通道连通性测试")
    elif name == "sms":
        sent, detail = _send_sms(creds, spec, fake, run_id="", task_id="TEST", content="华翔巡检：通知通道连通性测试")
    else:
        sent, detail = _send_webhook(creds, fake, run_id="", task_id="TEST", content="【华翔巡检】通知通道连通性测试")
    return {
        "channel": name,
        "name": CHANNEL_NAMES[name],
        "sent": sent,
        "reason": detail,
        "recipients": list(spec.get("recipients") or []),
        "at": _sql_time(),
    }
