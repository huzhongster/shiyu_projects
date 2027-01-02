# -*- coding: utf-8 -*-
"""services.notify_outbox —— 统一通知持久化发件箱。

支持飞书应用机器人（个人/群）、飞书/钉钉 Webhook、邮件、短信；所有发送
均通过租约抢占、发送前校验、失败退避重试完成。既有拧紧异常任务字段保持
兼容（``biz_type`` 为空），新业务使用 ``biz_type + biz_id + biz_version``。
"""
from __future__ import annotations

import json
import logging
import os
import socket
import uuid
from datetime import timedelta
from typing import Any

from core.cache import clear_all
from dao import base as dao_base
from routes.api_v1.envelope import now
from services import feishu_client

logger = logging.getLogger("jac_s800.notify_outbox")

__all__ = [
    "enqueue",
    "enqueue_tx",
    "enqueue_user",
    "enqueue_group",
    "process_outbox",
    "channel_health",
]

_RETRY_DELAYS = (60, 300, 900, 3600)
_MAX_ATTEMPTS = 5
_LEASE_SECONDS = int(os.environ.get("JAC_NOTIFY_LEASE_SECONDS") or 300)


class _PermanentError(RuntimeError):
    pass


class _UnknownResult(RuntimeError):
    pass


def _text(value: Any) -> str:
    return str(value or "").strip()


def _payload_json(value: Any) -> str:
    try:
        return json.dumps(value or {}, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return "{}"


def _payload(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("payload")
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def _row_data(
    *,
    dedupe_key: str,
    channel: str,
    target: str = "",
    target_name: str = "",
    title: str = "",
    body: str = "",
    link_url: str = "",
    payload: dict[str, Any] | None = None,
    status: str = "pending",
    last_error: str | None = None,
    next_retry_at: Any = None,
    biz_type: str = "",
    biz_id: str = "",
    biz_version: int = 0,
    event: str = "",
    recipient_uid: str = "",
    recipient_role: str = "",
    severity: str = "",
    template_code: str = "",
    expire_at: Any = None,
    coalesce_key: str = "",
) -> dict[str, Any]:
    now_at = now()
    return {
        "dedupe_key": _text(dedupe_key)[:191],
        "channel": _text(channel)[:32],
        "target": _text(target)[:128],
        "target_name": _text(target_name)[:128],
        "title": _text(title)[:255],
        "body": _text(body)[:8000],
        "link_url": _text(link_url)[:512],
        "payload": _payload_json(payload),
        "status": _text(status)[:16] or "pending",
        "attempts": 0,
        "next_retry_at": next_retry_at,
        "last_error": _text(last_error)[:500] or None,
        "biz_type": _text(biz_type)[:32],
        "biz_id": _text(biz_id)[:64],
        "biz_version": int(biz_version or 0),
        "event": _text(event)[:40],
        "recipient_uid": _text(recipient_uid)[:64] or None,
        "recipient_role": _text(recipient_role)[:24] or None,
        "severity": _text(severity)[:16] or None,
        "template_code": _text(template_code)[:64],
        "expire_at": expire_at,
        "coalesce_key": _text(coalesce_key)[:191],
        "locked_by": "",
        "locked_at": None,
        "provider_msg_id": "",
        "fallback_from": None,
        "cancel_reason": None,
        "cancelled_at": None,
        "created_at": now_at,
        "updated_at": now_at,
    }


def enqueue_tx(cur, **kwargs: Any) -> int | None:
    """事务内写入一条通知任务；按 ``dedupe_key`` 幂等。"""
    row = _row_data(**kwargs)
    key = row["dedupe_key"]
    if not key:
        raise ValueError("dedupe_key 不能为空")
    cur.execute(
        "SELECT id FROM jac_notify_outbox WHERE dedupe_key=%s", [key]
    )
    hit = cur.fetchone()
    if hit:
        return int(hit["id"])
    cols = list(row)
    from core import db_driver  # noqa: PLC0415

    sql = (
        f"INSERT INTO jac_notify_outbox ({', '.join(cols)}) "
        f"VALUES ({', '.join(['%s'] * len(cols))})"
    )
    return db_driver.insert_id(
        cur, sql, tuple(row[k] for k in cols), dialect=getattr(cur, "dialect", None)
    ) or None


def enqueue(**kwargs: Any) -> int | None:
    """独立事务入队；兼容旧调用。"""
    key = _text(kwargs.get("dedupe_key"))[:191]
    if not key:
        raise ValueError("dedupe_key 不能为空")
    try:
        with dao_base.transaction() as cur:
            did = enqueue_tx(cur, **kwargs)
        clear_all()
        return did
    except Exception as exc:  # noqa: BLE001
        # 并发下撞唯一键：回查已有记录
        hit = dao_base.query_one(
            "SELECT id FROM jac_notify_outbox WHERE dedupe_key=%s", [key]
        )
        if hit:
            return int(hit["id"])
        logger.warning("写入通知 outbox 失败 | key=%s err=%s", key, exc)
        return None


# ============================================================
# 兼容旧拧紧链路：接收人解析
# ============================================================
def _user_contact(uid: str) -> dict[str, Any] | None:
    key = _text(uid)
    if not key:
        return None
    row = dao_base.query_one(
        "SELECT user_uid, username, display_name, email, phone, feishu_open_id, status "
        "FROM jac_user WHERE user_uid=%s", [key],
    )
    if not row or int(row.get("status") or 0) != 1:
        return None
    return {
        "uid": str(row.get("user_uid") or ""),
        "name": _text(row.get("display_name") or row.get("username")) or key,
        "email": _text(row.get("email")),
        "phone": _text(row.get("phone")),
        "openId": _text(row.get("feishu_open_id")),
    }


def resolve_recipient(uid: str = "", open_id: str = "", group: str = "ops") -> dict[str, Any]:
    """解析责任人：优先显式 openId → 用户绑定 → 通讯录解析 → 群 Webhook 兜底。"""
    contact = _user_contact(uid) if uid else None
    oid = _text(open_id) or (contact.get("openId") if contact else "")
    name = contact.get("name") if contact else ""
    if not oid and contact and (contact.get("email") or contact.get("phone")):
        oid = feishu_client.resolve_open_id(
            email=contact.get("email") or "", mobile=contact.get("phone") or ""
        ) or ""
    if oid:
        return {"channel": "feishu_app", "target": oid, "targetName": name or "飞书用户"}
    return {"channel": "feishu_webhook", "target": _text(group) or "ops",
            "targetName": f"群组 {(_text(group) or 'ops')}"}


def enqueue_user(
    *,
    dedupe_key: str,
    uid: str = "",
    open_id: str = "",
    group: str = "ops",
    title: str = "",
    body: str = "",
    link_url: str = "",
    payload: dict[str, Any] | None = None,
) -> int | None:
    target = resolve_recipient(uid=uid, open_id=open_id, group=group)
    merged_payload = {**(payload or {}), "_fallbackGroup": group or "ops"}
    return enqueue(
        dedupe_key=dedupe_key, channel=target["channel"],
        target=target["target"], target_name=target["targetName"],
        title=title, body=body, link_url=link_url, payload=merged_payload,
    )


def enqueue_group(
    *,
    dedupe_key: str,
    group: str = "ops",
    title: str = "",
    body: str = "",
    link_url: str = "",
    payload: dict[str, Any] | None = None,
) -> int | None:
    return enqueue(
        dedupe_key=dedupe_key, channel="feishu_webhook", target=_text(group) or "ops",
        target_name=f"群组 {(_text(group) or 'ops')}", title=title, body=body,
        link_url=link_url, payload=payload,
    )


# ============================================================
# 渠道发送
# ============================================================
def _body_with_link(row: dict[str, Any]) -> str:
    body = _text(row.get("body"))
    link = _text(row.get("link_url"))
    if link and link not in body:
        body = f"{body}\n{link}".strip()
    return body


def _send_webhook(row: dict[str, Any]) -> dict[str, Any]:
    from services import notify_service

    title = _text(row.get("title")) or "预警工单提醒"
    message = _body_with_link(row)
    result = notify_service.send_alert({
        "level": "major",
        "title": title,
        "message": message,
        "channels": ["webhook"],
        "groups": [_text(row.get("target")) or "ops"],
        "dedup_key": _text(row.get("dedupe_key")),
        "throttle_seconds": 0,
    })
    if result.get("disabled"):
        raise _PermanentError("通知总开关关闭")
    channels = result.get("channels") or {}
    webhook = channels.get("webhook") or {}
    if not webhook.get("success"):
        raise RuntimeError(webhook.get("error") or "Webhook 发送失败")
    return result


def _send_email(row: dict[str, Any]) -> dict[str, Any]:
    from services import mailer
    from services.notify_settings import get_notify_settings, resolve_email_settings

    target = _text(row.get("target"))
    if not target:
        raise _PermanentError("缺少收件邮箱")
    settings = resolve_email_settings(get_notify_settings())
    if not settings.get("enabled"):
        raise _PermanentError("邮件渠道未启用")
    result = mailer.send_email(
        [target], _text(row.get("title")) or "预警工单提醒",
        _body_with_link(row), settings=settings,
    )
    if not result.get("success"):
        msg = _text(result.get("error")) or "邮件发送失败"
        if any(k in msg for k in ("未配置", "未启用", "格式不正确", "无收件人")):
            raise _PermanentError(msg)
        raise RuntimeError(msg)
    return result


def _send_sms(row: dict[str, Any]) -> dict[str, Any]:
    from services import sms
    from services.notify_settings import (
        get_notify_settings,
        get_sms_settings,
        resolve_sms_channel_settings,
    )
    from services import warning_notify_policy as policy

    target = _text(row.get("target"))
    if not target:
        raise _PermanentError("缺少收件手机号")
    notify = get_notify_settings()
    channel_cfg = resolve_sms_channel_settings(notify)
    if not channel_cfg.get("enabled"):
        raise _PermanentError("告警短信渠道未启用")
    base = get_sms_settings()
    if not base.get("enabled"):
        raise _PermanentError("短信服务未启用")
    wcfg = policy.sms_cfg()
    tpl_code = (
        _text(row.get("template_code")) or _text(wcfg.get("templateCode"))
        or _text(channel_cfg.get("template_code")) or _text(base.get("template_code"))
    )
    sign_name = (
        _text(wcfg.get("signName")) or _text(channel_cfg.get("sign_name"))
        or _text(base.get("sign_name"))
    )
    params = dict(_payload(row).get("smsParams") or {})
    if not params:
        # 兼容直接透传字段的旧任务
        data = _payload(row)
        params = {k: data.get(k) for k in ("ticketNo", "level", "device", "dueTime") if data.get(k)}
    effective = {**base, "mock": bool(base.get("mock")) or bool(channel_cfg.get("mock"))}
    result = sms.send_sms_batch(
        [target], params, template_code=tpl_code, sign_name=sign_name, settings=effective,
    )
    if not result.get("success"):
        items = result.get("results") or []
        msg = _text((items[0] if items else {}).get("error")) or _text(result.get("error")) or "短信发送失败"
        if any(k in msg.lower() for k in ("timeout", "timed out", "超时")):
            raise _UnknownResult(msg)
        if any(k in msg for k in ("未配置", "未启用", "格式不正确", "无收件", "模板", "签名")):
            raise _PermanentError(msg)
        raise RuntimeError(msg)
    return result


def _send_row(row: dict[str, Any]) -> dict[str, Any]:
    channel = _text(row.get("channel"))
    target = _text(row.get("target"))
    title = _text(row.get("title")) or "预警工单提醒"
    body = _text(row.get("body")) or "—"
    link = _text(row.get("link_url"))
    uid = _text(row.get("dedupe_key"))
    if channel in ("feishu_app", "feishu"):
        if not target:
            data = _payload(row)
            target = feishu_client.resolve_open_id(
                email=_text(data.get("email")), mobile=_text(data.get("phone"))
            ) or ""
            if not target:
                raise _PermanentError("无法解析收件人飞书 open_id")
        return feishu_client.send_card(target, title, body, link_url=link, uuid=uid)
    if channel == "feishu_chat":
        if not target:
            raise _PermanentError("缺少飞书群 chat_id")
        return feishu_client.send_card(
            target, title, body, link_url=link, receive_id_type="chat_id", uuid=uid,
        )
    if channel in ("feishu_webhook", "webhook"):
        return _send_webhook(row)
    if channel == "email":
        return _send_email(row)
    if channel == "sms":
        return _send_sms(row)
    raise _PermanentError(f"未知通知渠道 {channel}")


def _maybe_fallback_webhook(row: dict[str, Any], err: Exception) -> bool:
    """飞书应用权限不足/不可用时，降级到群 Webhook（需配置真实 webhook）。"""
    if _text(row.get("channel")) not in ("feishu_app", "feishu"):
        return False
    msg = str(err)
    if not any(x in msg for x in ("99991672", "99991663", "Access denied", "scope")):
        return False
    group = _text(_payload(row).get("_fallbackGroup")) or "ops"
    try:
        from services.notify_settings import get_notify_settings, resolve_webhook_settings
        hook = resolve_webhook_settings(get_notify_settings())
        if not hook.get("enabled") or not hook.get("url"):
            return False
        _send_webhook({**row, "target": group})
        return True
    except Exception:  # noqa: BLE001
        return False


# ============================================================
# 状态回写
# ============================================================
def _worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"[:64]


def _mark_cancelled(row: dict[str, Any], worker: str, reason: str, at) -> None:
    dao_base.execute(
        "UPDATE jac_notify_outbox SET status='cancelled', cancel_reason=%s, "
        "cancelled_at=%s, locked_by='', locked_at=NULL, updated_at=%s "
        "WHERE id=%s AND locked_by=%s",
        [reason[:64], at, at, int(row["id"]), worker],
    )


def _mark_sent(row: dict[str, Any], worker: str, attempts: int, result: dict[str, Any]) -> None:
    at = now()
    msg_id = _text(result.get("message_id") or result.get("request_id") or result.get("status_code"))[:128]
    dao_base.execute(
        "UPDATE jac_notify_outbox SET status='sent', attempts=%s, next_retry_at=NULL, "
        "last_error=NULL, sent_at=%s, provider_msg_id=%s, locked_by='', locked_at=NULL, "
        "updated_at=%s WHERE id=%s AND locked_by=%s",
        [attempts, at, msg_id, at, int(row["id"]), worker],
    )


def _mark_unknown(row: dict[str, Any], worker: str, attempts: int, err: str) -> None:
    at = now()
    dao_base.execute(
        "UPDATE jac_notify_outbox SET status='unknown', attempts=%s, next_retry_at=NULL, "
        "last_error=%s, locked_by='', locked_at=NULL, updated_at=%s "
        "WHERE id=%s AND locked_by=%s",
        [attempts, _text(err)[:500] or None, at, int(row["id"]), worker],
    )


def _mark_failed(
    row: dict[str, Any], worker: str, attempts: int, err: str, *,
    permanent: bool = False, at=None,
) -> str:
    at = at or now()
    if permanent:
        status = "blocked"
        next_at = None
    elif attempts >= _MAX_ATTEMPTS:
        status = "dead"
        next_at = None
    else:
        status = "failed"
        delay = _RETRY_DELAYS[min(attempts - 1, len(_RETRY_DELAYS) - 1)]
        next_at = at + timedelta(seconds=delay)
    dao_base.execute(
        "UPDATE jac_notify_outbox SET status=%s, attempts=%s, next_retry_at=%s, "
        "last_error=%s, locked_by='', locked_at=NULL, updated_at=%s "
        "WHERE id=%s AND locked_by=%s",
        [status, attempts, next_at, _text(err)[:500] or None, at, int(row["id"]), worker],
    )
    return status


def _is_permanent(msg: str) -> bool:
    low = (msg or "").lower()
    return any(k in low for k in (
        "未配置", "未启用", "不存在", "无效", "格式", "缺少", "无收件", "模板",
        "签名", "无法解析", "permission", "scope", "99991672", "99991663",
        "chat_id", "open_id", "forbidden", "unauthorized",
    ))


# ============================================================
# worker
# ============================================================
def _claim(row_id: int, worker: str, at, lease_cutoff) -> bool:
    affected = dao_base.execute(
        "UPDATE jac_notify_outbox SET status='sending', locked_by=%s, locked_at=%s, "
        "updated_at=%s WHERE id=%s AND ("
        " status='pending'"
        " OR (status='failed' AND attempts < %s AND (next_retry_at IS NULL OR next_retry_at <= %s))"
        " OR (status='sending' AND (locked_at IS NULL OR locked_at < %s))"
        ")",
        [worker, at, at, int(row_id), _MAX_ATTEMPTS, at, lease_cutoff],
    )
    return int(affected or 0) == 1


def _cancel_if_stale(row: dict[str, Any], worker: str, at) -> str:
    expire = row.get("expire_at")
    if expire:
        try:
            from routes.api_v1.envelope import parse_time
            exp = parse_time(expire)
            if exp and at > exp:
                return "expired"
        except Exception:  # noqa: BLE001
            pass
    if _text(row.get("biz_type")) == "warning_ticket":
        try:
            from services import warning_notify
            ok, reason = warning_notify.validate_send(row, at)
            if not ok:
                return reason or "stale"
        except Exception:  # noqa: BLE001
            logger.exception("通知发送前校验异常 | id=%s", row.get("id"))
            return "validation_error"
    return ""


def process_outbox(*, limit: int = 50, now_at=None, biz_type: str | None = None) -> dict[str, Any]:
    at = now_at or now()
    lease_cutoff = at - timedelta(seconds=_LEASE_SECONDS)
    where = [
        "("
        "status='pending' OR "
        "(status='failed' AND attempts < %s AND (next_retry_at IS NULL OR next_retry_at <= %s)) OR "
        "(status='sending' AND (locked_at IS NULL OR locked_at < %s))"
        ")"
    ]
    args: list[Any] = [_MAX_ATTEMPTS, at, lease_cutoff]
    if biz_type is not None:
        where.append("biz_type=%s")
        args.append(_text(biz_type))
    candidates = dao_base.query(
        f"SELECT * FROM jac_notify_outbox WHERE {' AND '.join(where)} "
        "ORDER BY id ASC",
        args,
        limit=max(1, min(int(limit or 50), 500)),
    )
    worker = _worker_id()
    sent = failed = cancelled = blocked = dead = unknown = 0
    for row in candidates:
        rid = int(row["id"])
        if not _claim(rid, worker, at, lease_cutoff):
            continue
        row = {**row, "locked_by": worker}
        stale = _cancel_if_stale(row, worker, at)
        if stale:
            _mark_cancelled(row, worker, stale, at)
            cancelled += 1
            continue
        attempts = int(row.get("attempts") or 0) + 1
        try:
            result = _send_row(row)
            _mark_sent(row, worker, attempts, result or {})
            sent += 1
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
            if isinstance(exc, _UnknownResult):
                _mark_unknown(row, worker, attempts, err)
                unknown += 1
                continue
            if _maybe_fallback_webhook(row, exc):
                _mark_sent(row, worker, attempts, {"message_id": "webhook_fallback"})
                sent += 1
                continue
            permanent = isinstance(exc, _PermanentError) or _is_permanent(err)
            status = _mark_failed(
                row, worker, attempts, err, permanent=permanent, at=at,
            )
            if status == "blocked":
                blocked += 1
            elif status == "dead":
                dead += 1
            else:
                failed += 1
            logger.info(
                "通知发送失败 | id=%s channel=%s status=%s attempts=%s err=%s",
                rid, row.get("channel"), status, attempts, err,
            )
    if sent or failed or cancelled or blocked or dead or unknown:
        clear_all()
    return {
        "scanned": len(candidates),
        "sent": sent,
        "failed": failed,
        "cancelled": cancelled,
        "blocked": blocked,
        "dead": dead,
        "unknown": unknown,
    }


def channel_health() -> dict[str, Any]:
    counts_rows = dao_base.query(
        "SELECT status, COUNT(*) AS n FROM jac_notify_outbox GROUP BY status"
    )
    counts = {_text(r.get("status")): int(r.get("n") or 0) for r in counts_rows}
    return {
        "feishu": feishu_client.health(),
        "outbox": counts,
    }
