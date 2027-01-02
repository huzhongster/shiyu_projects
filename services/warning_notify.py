# -*- coding: utf-8 -*-
"""services.warning_notify —— 预警工单通知事件、发件箱与扫描。

本模块把“工单动作/定时扫描”翻译成统一通知任务：
* 业务动作在**同一事务**内调用 ``enqueue_event_tx``，不等待外部渠道；
* 渠道发送交给 ``services.notify_outbox`` 的 worker；
* 发送前通过 ``validate_send`` 校验负责人/状态/版本，过期任务自动取消；
* 飞书、短信、邮件、群通知按 ``conf/warning_notify_rules.json`` 分级触达。
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any, Mapping, Sequence

from core import audit_log
from core.api_errors import bad_param, not_found
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time
from services import warning_common as wc
from services import warning_context as wctx
from services import warning_domains as wd
from services import warning_notify_policy as policy
from services import warning_owners as owners
from services.notify_common import mask_email, mask_phone

logger = logging.getLogger("jac_s800.warning_notify")

EV_CREATED = "ticket.created_unassigned"
EV_DISPATCHED = "ticket.dispatched"
EV_REASSIGNED = "ticket.reassigned"
EV_DUE_SOON = "ticket.due_soon"
EV_RETURNED = "ticket.returned"
EV_DISPATCHED_OVERDUE = "ticket.dispatched_overdue"
EV_ESCALATION = "ticket.unclaimed_escalation"
EV_REOPENED = "ticket.reopened"
EV_MANUAL = "ticket.manual_notify"
EV_DIGEST = "digest.pending_daily"

EVENT_LABELS = {
    EV_CREATED: "新工单待认领",
    EV_DISPATCHED: "派单",
    EV_REASSIGNED: "转派",
    EV_DUE_SOON: "临期提醒",
    EV_RETURNED: "超时退回",
    EV_DISPATCHED_OVERDUE: "已派单超期",
    EV_ESCALATION: "无主升级",
    EV_REOPENED: "回撤重开",
    EV_MANUAL: "再次通知",
    EV_DIGEST: "每日待办",
}
CHANNEL_LABELS = {
    "feishu": "飞书",
    "feishu_chat": "飞书群",
    "feishu_webhook": "飞书群",
    "webhook": "Webhook",
    "email": "邮件",
    "sms": "短信",
}
STATUS_LABELS = {
    "pending": "待发送",
    "sending": "发送中",
    "sent": "渠道已受理",
    "failed": "待重试",
    "dead": "发送失败",
    "blocked": "无法触达",
    "cancelled": "已取消",
    "unknown": "结果待确认",
    "skipped": "已跳过",
}

__all__ = [
    "enqueue_event_tx",
    "cancel_ticket_tasks_tx",
    "validate_send",
    "build_ticket_link",
    "preview_assignment",
    "list_ticket_notifications",
    "notification_health",
    "retry_notification",
    "notify_current_owner",
    "scan_ticket_notifications",
    "run_digest",
    "notify_ticket_event",
]


# ============================================================
# 工具
# ============================================================
def _text(value: Any) -> str:
    return wc.text(value)


def _tt(domain: str | None = None) -> str:
    return wd.tables_for_domain(domain or wctx.current_domain())[0]


def _biz_type(domain: str | None = None) -> str:
    return wd.biz_type_for_domain(domain or wctx.current_domain())


def _level_key(ticket: Mapping[str, Any]) -> str:
    return _text(ticket.get("level")) or "预警"


def build_ticket_link(ticket_no: str) -> str:
    return policy.ticket_link(_text(ticket_no))


def _ticket_snapshot(ticket: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "ticketNo": _text(ticket.get("ticket_no") or ticket.get("ticketNo")),
        "level": _level_key(ticket),
        "deviceCode": _text(ticket.get("device_code") or ticket.get("deviceCode")),
        "deviceName": _text(ticket.get("device_name") or ticket.get("deviceName")),
        "areaName": _text(ticket.get("area_name") or ticket.get("areaName")),
        "title": _text(ticket.get("title")),
        "status": _text(ticket.get("status")),
        "assigneeUid": _text(ticket.get("assignee_uid") or ticket.get("assigneeUid")) or None,
        "assigneeName": _text(ticket.get("assignee_name") or ticket.get("assigneeName")) or None,
        "backupUid": _text(ticket.get("backup_assignee_uid") or ticket.get("backupAssigneeUid")) or None,
        "backupName": _text(ticket.get("backup_assignee_name") or ticket.get("backupAssigneeName")) or None,
        "dueAt": fmt_time(ticket.get("handle_due_at") or ticket.get("handleDueAt")),
        "version": int(ticket.get("version") or 1),
        "kind": _text(ticket.get("kind")),
        "resource": _text(ticket.get("source")),
        "rwNo": _text(ticket.get("rw_no") or ticket.get("rwNo")) or None,
    }


def _legacy_tightening_skip(event: str, ticket: Mapping[str, Any]) -> bool:
    """迁移过渡期：拧紧异常仍由旧 _notify_created/run_escalation 外发。

    创建无主与无主升级由旧链路覆盖，统一事件不再重复推送；派单/临期/已派单
    超期等旧链路没有的能力仍由新引擎补充。
    """
    kind = _text(ticket.get("kind"))
    return kind in policy.legacy_tightening_kinds() and event in (EV_CREATED, EV_ESCALATION)


def _event_channels(level: str, event: str) -> tuple[list[str], list[str]]:
    if event in (EV_DISPATCHED, EV_REASSIGNED, EV_REOPENED, EV_MANUAL):
        key = "assignment"
    elif event == EV_DUE_SOON:
        key = "dueSoon"
    elif event in (EV_RETURNED, EV_DISPATCHED_OVERDUE, EV_ESCALATION):
        key = "escalation"
    elif event == EV_DIGEST:
        key = "digest"
    else:
        key = "assignment"
    return policy.channels_for(level, key), policy.fallback_channels(level)


def _fmt_due(ticket: Mapping[str, Any]) -> str:
    return fmt_time(ticket.get("handle_due_at") or ticket.get("handleDueAt")) or "—"


def _channel_target(
    user: Mapping[str, Any], channel: str
) -> tuple[bool, str, str]:
    """返回 ``(available, target, reason)``；飞书未绑定时延后到 worker 解析。"""
    email = _text(user.get("email"))
    phone = _text(user.get("phone"))
    open_id = _text(user.get("openId"))
    if channel == "feishu":
        ready = policy.channel_available(
            "feishu", target={"openId": open_id, "email": email, "phone": phone}
        )
        if ready:
            return True, open_id, ""
        if not open_id and not email and not phone:
            return False, "", "未维护飞书、邮箱或手机号"
        return False, "", "飞书渠道未配置或未启用"
    if channel == "email":
        if not email:
            return False, "", "未维护邮箱"
        if policy.channel_available("email", target={"email": email}):
            return True, email, ""
        return False, "", "邮件渠道未配置或未启用"
    if channel == "sms":
        if not phone:
            return False, "", "未维护手机号"
        if policy.channel_available("sms", target={"phone": phone}):
            return True, phone, ""
        return False, "", "短信渠道未配置或未启用"
    return False, "", f"未知渠道 {channel}"


def _user_plans(
    user: Mapping[str, Any] | None,
    *,
    level: str,
    event: str,
    role: str,
    channels: Sequence[str] | None = None,
    fallback: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    if not user:
        return []
    if channels is None:
        channels, default_fallback = _event_channels(level, event)
        fallback = default_fallback if fallback is None else fallback
    chosen = list(channels or [])
    fb = list(fallback or [])
    plans: list[dict[str, Any]] = []
    tried: set[str] = set()
    for channel in chosen:
        tried.add(channel)
        ok, target, reason = _channel_target(user, channel)
        if ok:
            plans.append({
                "recipientUid": _text(user.get("uid")),
                "recipientRole": role,
                "recipientName": _text(user.get("name")),
                "channel": channel,
                "target": target,
                "targetName": _text(user.get("name")),
                "email": _text(user.get("email")),
                "phone": _text(user.get("phone")),
                "openId": _text(user.get("openId")),
            })
    if plans:
        return plans
    for channel in fb:
        if channel in tried:
            continue
        ok, target, reason = _channel_target(user, channel)
        if ok:
            plans.append({
                "recipientUid": _text(user.get("uid")),
                "recipientRole": role,
                "recipientName": _text(user.get("name")),
                "channel": channel,
                "target": target,
                "targetName": _text(user.get("name")),
                "email": _text(user.get("email")),
                "phone": _text(user.get("phone")),
                "openId": _text(user.get("openId")),
            })
    if plans:
        return plans
    # 所有允许渠道都不可用也保留一条 blocked 任务，页面可见而不是静默丢失。
    reasons: list[str] = []
    for channel in (chosen or fb or ["feishu"]):
        _, _, reason = _channel_target(user, channel)
        if reason:
            reasons.append(reason)
    return [{
        "recipientUid": _text(user.get("uid")),
        "recipientRole": role,
        "recipientName": _text(user.get("name")),
        "channel": (chosen or fb or ["feishu"])[0],
        "target": "",
        "targetName": _text(user.get("name")),
        "email": _text(user.get("email")),
        "phone": _text(user.get("phone")),
        "openId": _text(user.get("openId")),
        "blockedReason": "；".join(dict.fromkeys(reasons)) or "无可用通知渠道",
    }]


def _group_plans(group_name: str, *, level: str, event: str, include_sms: bool = False) -> list[dict[str, Any]]:
    cfg = policy.group(group_name)
    name = _text(cfg.get("name")) or group_name or policy.default_group_name()
    plans: list[dict[str, Any]] = []
    chat_id = _text(cfg.get("feishuChatId"))
    if chat_id and policy.channel_available("feishu_chat", target={"chatId": chat_id}):
        plans.append({
            "recipientUid": "", "recipientRole": "group", "recipientName": name,
            "channel": "feishu_chat", "target": chat_id, "targetName": name,
            "groupName": group_name,
        })
    webhook_group = _text(cfg.get("webhookGroup"))
    if webhook_group and policy.channel_available(
        "feishu_webhook", target={"webhookGroup": webhook_group}
    ):
        plans.append({
            "recipientUid": "", "recipientRole": "group", "recipientName": name,
            "channel": "feishu_webhook", "target": webhook_group, "targetName": name,
            "groupName": group_name,
        })
    for email in cfg.get("emails") or []:
        addr = _text(email)
        if addr and policy.channel_available("email", target={"email": addr}):
            plans.append({
                "recipientUid": "", "recipientRole": "group", "recipientName": name,
                "channel": "email", "target": addr, "targetName": name,
                "groupName": group_name, "email": addr,
            })
    if include_sms:
        duty = owners.get_user(_text(cfg.get("dutyUid"))) if _text(cfg.get("dutyUid")) else None
        if duty:
            ok, target, _ = _channel_target(duty, "sms")
            if ok:
                plans.append({
                    "recipientUid": _text(duty.get("uid")), "recipientRole": "duty",
                    "recipientName": _text(duty.get("name")), "channel": "sms",
                    "target": target, "targetName": _text(duty.get("name")),
                    "groupName": group_name, "phone": _text(duty.get("phone")),
                })
    if plans:
        return plans
    return [{
        "recipientUid": "", "recipientRole": "group", "recipientName": name,
        "channel": "feishu_chat", "target": "", "targetName": name,
        "groupName": group_name,
        "blockedReason": "通知组未配置飞书群、Webhook、邮箱或值班人",
    }]


def _group_name_for(ticket: Mapping[str, Any], trigger_level: str = "") -> str:
    if trigger_level == "L2":
        return policy.supervisor_group_name()
    return owners.group_for_ticket(ticket)


def _should_sms_for_group(level: str) -> bool:
    return "sms" in policy.channels_for(level, "escalation")


def _build_plans(
    event: str,
    ticket: Mapping[str, Any],
    *,
    extra: Mapping[str, Any] | None = None,
    trigger_level: str = "",
) -> list[dict[str, Any]]:
    extra = dict(extra or {})
    level = _level_key(ticket)
    primary_uid = _text(ticket.get("assignee_uid") or ticket.get("assigneeUid"))
    backup_uid = _text(ticket.get("backup_assignee_uid") or ticket.get("backupAssigneeUid"))
    primary = owners.get_user(primary_uid) if primary_uid else None
    backup = owners.get_user(backup_uid) if backup_uid else None
    plans: list[dict[str, Any]] = []

    def add_user(user, role, *, ch=None, fb=None, event_name=None):
        plans.extend(_user_plans(
            user, level=level, event=event_name or event, role=role,
            channels=ch, fallback=fb,
        ))

    if event == EV_CREATED:
        plans.extend(_group_plans(
            _text(extra.get("group_name")) or _group_name_for(ticket),
            level=level, event=event, include_sms=False,
        ))
        return plans

    if event in (EV_DISPATCHED, EV_MANUAL):
        add_user(primary, "primary")
        if backup and event == EV_DISPATCHED:
            add_user(backup, "backup", ch=["feishu"], fb=["email"])
        return plans

    if event == EV_REASSIGNED:
        add_user(primary, "primary")
        if backup:
            add_user(backup, "backup", ch=["feishu"], fb=["email"])
        old_uid = _text(extra.get("old_owner_uid"))
        if old_uid and old_uid != primary_uid:
            old_user = owners.get_user(old_uid)
            if old_user:
                add_user(old_user, "old_owner", ch=["feishu", "email"], fb=[], event_name=EV_MANUAL)
        return plans

    if event == EV_DUE_SOON:
        add_user(primary, "primary")
        return plans

    if event == EV_RETURNED:
        old_uid = _text(extra.get("old_owner_uid"))
        old_user = owners.get_user(old_uid) if old_uid else None
        if old_user:
            add_user(old_user, "old_owner", ch=["feishu", "email"], fb=[], event_name=EV_MANUAL)
        if backup:
            add_user(backup, "backup", ch=["feishu"], fb=["email"])
        plans.extend(_group_plans(
            _text(extra.get("group_name")) or _group_name_for(ticket),
            level=level, event=event,
            include_sms=_should_sms_for_group(level) and level == "红灯",
        ))
        return plans

    if event == EV_DISPATCHED_OVERDUE:
        add_user(primary, "primary")
        if backup:
            add_user(backup, "backup", ch=["feishu"], fb=["email"])
        gname = _text(extra.get("group_name")) or _group_name_for(ticket, trigger_level)
        plans.extend(_group_plans(
            gname, level=level, event=event,
            include_sms=_should_sms_for_group(level),
        ))
        return plans

    if event == EV_ESCALATION:
        if backup:
            add_user(backup, "backup")
        gname = _text(extra.get("group_name")) or _group_name_for(ticket, trigger_level)
        plans.extend(_group_plans(
            gname, level=level, event=event,
            include_sms=_should_sms_for_group(level),
        ))
        return plans

    if event == EV_REOPENED:
        if primary:
            add_user(primary, "primary")
        else:
            plans.extend(_group_plans(
                _text(extra.get("group_name")) or _group_name_for(ticket),
                level=level, event=event, include_sms=False,
            ))
        return plans

    # 未知事件按派单处理，避免静默丢弃。
    add_user(primary, "primary")
    return plans


# ============================================================
# 文案与任务入队
# ============================================================
def _message_body(event: str, ticket: Mapping[str, Any], plan: Mapping[str, Any],
                  *, trigger_level: str = "", extra: Mapping[str, Any] | None = None) -> tuple[str, str]:
    extra = dict(extra or {})
    level = _level_key(ticket)
    no = _text(ticket.get("ticket_no") or ticket.get("ticketNo")) or "—"
    device = _text(ticket.get("device_code") or ticket.get("deviceCode")) or "未识别设备"
    area = _text(ticket.get("area_name") or ticket.get("areaName"))
    due = _fmt_due(ticket)
    title = _text(ticket.get("title"))
    role = _text(plan.get("recipientRole"))
    name = _text(plan.get("recipientName")) or "责任人"
    actor = _text(extra.get("actor_name"))
    note = _text(extra.get("note"))
    old_name = _text(extra.get("old_owner_name"))
    base = f"设备：{device}{(' · 区域：' + area) if area else ''}\n异常：{title or '—'}\n处理时限：{due}"

    if event == EV_CREATED:
        subject = f"【{level}】新预警待认领 {no}"
        body = f"{base}\n状态：待处理（尚无主责人），请派单组确认责任人或安排认领。"
    elif event == EV_DISPATCHED:
        if role == "backup":
            subject = f"【{level}】预警工单 {no} 备份知会"
            body = f"{base}\n主责人：{_text(ticket.get('assignee_name') or '—')}；您作为备份责任人知会。"
        else:
            subject = f"【{level}】预警工单 {no} 已派给您"
            body = f"{base}\n{('派单说明：' + note + chr(10)) if note else ''}请登录工作台确认并处理。"
    elif event == EV_REASSIGNED:
        if role == "old_owner":
            subject = f"预警工单 {no} 已转出"
            body = f"该工单已转派给其他负责人，您无需继续处理。{('转派原因：' + note) if note else ''}"
        elif role == "backup":
            subject = f"【{level}】预警工单 {no} 备份知会"
            body = f"{base}\n您作为备份责任人知会；当前主责人：{_text(ticket.get('assignee_name') or '—')}。"
        else:
            subject = f"【{level}】预警工单 {no} 已转派给您"
            body = f"{base}\n{('转派原因：' + note) if note else ''}\n请登录工作台确认并处理。"
    elif event == EV_DUE_SOON:
        subject = f"预警工单 {no} 即将到期"
        body = f"{base}\n请尽快处理；超时未处理将按规则退回并提醒派单组。"
    elif event == EV_RETURNED:
        if role == "old_owner":
            subject = f"预警工单 {no} 已超时退回"
            body = f"{base}\n处理时限已到，系统已自动退回待处理。此单不再由您负责。"
        elif role == "backup":
            subject = f"【{level}】预警工单 {no} 退回待认领"
            body = f"{base}\n主责人处理超时，工单已退回待处理，请备份人关注。"
        else:
            subject = f"【{level}】预警工单 {no} 待重新认领"
            body = f"{base}\n主责人处理超时，工单已退回待处理，请及时安排认领。"
    elif event == EV_DISPATCHED_OVERDUE:
        subject = f"【{level}】预警工单 {no} 已派单超期"
        body = f"{base}\n关联整改单：{_text(ticket.get('rw_no') or '—')}，已超过计划完成时间，请跟进并说明进展。"
    elif event == EV_ESCALATION:
        subject = f"【{level}】预警工单 {no} 超时升级（{trigger_level or 'L1'}）"
        body = f"{base}\n工单仍无主责人，请升级组/值班人跟进并指派。"
    elif event == EV_REOPENED:
        subject = f"【{level}】预警工单 {no} 已回撤重开"
        body = f"{base}\n原闭环已回撤，请重新处理。"
    elif event == EV_MANUAL:
        if role == "old_owner":
            subject = f"预警工单 {no} 已转出"
            body = "该工单已转派给其他负责人，您无需继续处理。"
        else:
            subject = f"【{level}】预警工单 {no} 处理提醒"
            body = f"{base}\n请登录工作台查看并处理。"
    else:
        subject = f"【{level}】预警工单 {no} 待处理"
        body = f"{base}\n请登录工作台查看。"
    if actor and event in (EV_DISPATCHED, EV_REASSIGNED, EV_MANUAL):
        body += f"\n操作人：{actor}"
    return subject, body


def _sms_params(ticket: Mapping[str, Any]) -> dict[str, str]:
    return {
        "ticketNo": _text(ticket.get("ticket_no") or ticket.get("ticketNo")) or "-",
        "level": _level_key(ticket) or "预警",
        "device": (_text(ticket.get("device_code") or ticket.get("deviceCode")) or "-")[:24],
        "dueTime": (_fmt_due(ticket) or "-")[:24],
    }


def _expire_at(event: str, now_at: datetime, ticket: Mapping[str, Any]) -> datetime | None:
    if event == EV_DUE_SOON:
        due = wc.parse_dt(ticket.get("handle_due_at") or ticket.get("handleDueAt"))
        return due or (now_at + timedelta(hours=24))
    if event == EV_DIGEST:
        return (now_at + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return now_at + timedelta(hours=24)


def _enqueue_plan_tx(
    cur,
    *,
    event: str,
    ticket: Mapping[str, Any],
    plan: Mapping[str, Any],
    now_at: datetime,
    occurrence: str = "",
    trigger_level: str = "",
    extra: Mapping[str, Any] | None = None,
) -> int | None:
    from services import notify_outbox  # noqa: PLC0415

    snap = _ticket_snapshot(ticket)
    no = snap["ticketNo"]
    if not no:
        return None
    role = _text(plan.get("recipientRole")) or "group"
    recipient_key = (
        _text(plan.get("recipientUid")) or f"group:{_text(plan.get('groupName'))}"
        or "group"
    )
    channel = _text(plan.get("channel")) or "feishu"
    key = (
        f"warning:{no}:{event}:{snap['version']}:{occurrence or '-'}:"
        f"{role}:{recipient_key}:{channel}"
    )[:191]
    subject, body = _message_body(
        event, ticket, plan, trigger_level=trigger_level, extra=extra,
    )
    link = build_ticket_link(no)
    payload = {
        "ticketNo": no,
        "event": event,
        "triggerLevel": trigger_level or None,
        "recipientRole": role,
        "level": snap["level"],
        "deviceCode": snap["deviceCode"],
        "areaName": snap["areaName"],
        "dueAt": snap["dueAt"],
        "email": _text(plan.get("email")),
        "phone": _text(plan.get("phone")),
        "smsParams": _sms_params(ticket),
        "_fallbackGroup": _text(plan.get("groupName")) or policy.default_group_name(),
    }
    blocked = _text(plan.get("blockedReason"))
    return notify_outbox.enqueue_tx(
        cur,
        dedupe_key=key,
        channel=channel,
        target=_text(plan.get("target")),
        target_name=_text(plan.get("targetName")),
        title=subject,
        body=body,
        link_url=link,
        payload=payload,
        status="blocked" if blocked else "pending",
        last_error=blocked or None,
        biz_type=_biz_type(),
        biz_id=no,
        biz_version=snap["version"],
        event=event,
        recipient_uid=_text(plan.get("recipientUid")),
        recipient_role=role,
        severity=policy.severity(snap["level"]),
        expire_at=_expire_at(event, now_at, ticket),
        coalesce_key=f"warning:{no}:{event}"[:191],
    )


def enqueue_event_tx(
    cur,
    event: str,
    ticket: Mapping[str, Any],
    *,
    actor: Mapping[str, Any] | None = None,
    now_at: datetime | None = None,
    occurrence: str = "",
    trigger_level: str = "",
    old_owner_uid: str = "",
    old_owner_name: str = "",
    note: str = "",
    group_name: str = "",
) -> dict[str, Any]:
    """事务内为事件生成通知任务；重复事件由 dedupe_key 吸收。"""
    if not policy.enabled():
        return {"enqueued": 0, "reason": "disabled"}
    if not ticket or ticket.get("suppressed_silence_id") is not None or ticket.get("suppressed"):
        return {"enqueued": 0, "reason": "suppressed"}
    if _legacy_tightening_skip(event, ticket):
        return {"enqueued": 0, "reason": "legacy_tightening"}
    now_at = now_at or wc.now_dt()
    extra = {
        "actor_name": _text((actor or {}).get("name")),
        "old_owner_uid": _text(old_owner_uid),
        "old_owner_name": _text(old_owner_name),
        "note": _text(note),
        "group_name": _text(group_name),
    }
    plans = _build_plans(event, ticket, extra=extra, trigger_level=trigger_level)
    ids: list[int] = []
    for plan in plans:
        try:
            did = _enqueue_plan_tx(
                cur, event=event, ticket=ticket, plan=plan, now_at=now_at,
                occurrence=occurrence, trigger_level=trigger_level, extra=extra,
            )
            if did:
                ids.append(int(did))
        except Exception:  # noqa: BLE001 - 单个接收人失败不阻塞其他接收人
            logger.exception("预警通知任务入队失败 | event=%s ticket=%s",
                             event, ticket.get("ticket_no"))
    return {"enqueued": len(ids), "ids": ids, "planned": len(plans)}


def cancel_ticket_tasks_tx(
    cur,
    ticket_no: str,
    *,
    reason: str,
    events: Sequence[str] | None = None,
    exclude_events: Sequence[str] | None = None,
    recipient_uid: str = "",
    now_at: datetime | None = None,
) -> int:
    """取消未发送任务；已经 sent 的不动，发送中的由 worker 二次校验拦截。"""
    no = _text(ticket_no)
    if not no:
        return 0
    now_at = now_at or wc.now_dt()
    where = [
        "biz_type=%s", "biz_id=%s",
        "status IN ('pending','failed','blocked')",
    ]
    args: list[Any] = [reason, now_at, now_at, _biz_type(), no]
    if events:
        marks = ", ".join(["%s"] * len(events))
        where.append(f"event IN ({marks})")
        args.extend([_text(x) for x in events])
    if exclude_events:
        marks = ", ".join(["%s"] * len(exclude_events))
        where.append(f"event NOT IN ({marks})")
        args.extend([_text(x) for x in exclude_events])
    if recipient_uid:
        where.append("recipient_uid=%s")
        args.append(_text(recipient_uid))
    sql = (
        "UPDATE jac_notify_outbox SET status='cancelled', cancel_reason=%s, "
        "cancelled_at=%s, locked_by='', locked_at=NULL, updated_at=%s "
        f"WHERE {' AND '.join(where)}"
    )
    return int(cur.execute(sql, args) or 0)


# ============================================================
# 发送前校验
# ============================================================
def _resolve_ticket_no(ref: str, domain: str | None = None) -> str:
    key = _text(ref)
    if key.isdigit():
        row = dao_base.query_one(
            f"SELECT ticket_no FROM {_tt(domain)} WHERE id=%s", [int(key)]
        )
        return _text((row or {}).get("ticket_no")) or key
    return key


def _load_ticket(ticket_no: str, domain: str | None = None) -> dict[str, Any] | None:
    return dao_base.query_one(
        f"SELECT {wc.TICKET_COLS} FROM {_tt(domain)} WHERE ticket_no=%s",
        [_resolve_ticket_no(ticket_no, domain)],
    )


def validate_send(row: Mapping[str, Any], now_at: datetime | None = None) -> tuple[bool, str]:
    """worker 发送前二次校验；返回 ``(可发送, 取消原因)``。"""
    now_at = now_at or wc.now_dt()
    expire = wc.parse_dt(row.get("expire_at"))
    if expire and now_at > expire:
        return False, "expired"
    biz_id = _text(row.get("biz_id"))
    event = _text(row.get("event"))
    biz_type = _text(row.get("biz_type"))
    domain = wd.domain_for_biz_type(biz_type) if biz_type else wctx.current_domain()
    if event == EV_DIGEST:
        if not biz_id:
            return False, "bad_digest"
        parts = biz_id.split(":", 1)
        target = parts[1] if len(parts) >= 2 else ""
        table = _tt(domain)
        if target == "manager":
            pending = dao_base.scalar(
                f"SELECT COUNT(*) FROM {table} WHERE status='待处理' "
                "AND assignee_uid IS NULL AND suppressed_silence_id IS NULL"
            ) or 0
            overdue = dao_base.scalar(
                f"SELECT COUNT(*) FROM {table} WHERE status='已派单' "
                "AND handle_due_at IS NOT NULL AND handle_due_at<=%s "
                "AND suppressed_silence_id IS NULL", [now_at],
            ) or 0
            return bool(int(pending) or int(overdue)), "digest_empty"
        if target:
            count = dao_base.scalar(
                f"SELECT COUNT(*) FROM {table} WHERE assignee_uid=%s "
                "AND status IN ('处理中','已派单') AND suppressed_silence_id IS NULL",
                [target],
            ) or 0
            return bool(int(count)), "digest_empty"
        return True, ""
    ticket = _load_ticket(biz_id, domain)
    if not ticket:
        return False, "ticket_missing"
    if _text(row.get("biz_version")) and _text(row.get("biz_version")) != "0":
        try:
            if int(row.get("biz_version") or 0) != int(ticket.get("version") or 0):
                return False, "stale_version"
        except (TypeError, ValueError):
            pass
    if ticket.get("suppressed_silence_id") is not None:
        return False, "suppressed"
    if _text(ticket.get("status")) == "已闭环":
        return False, "ticket_closed"
    role = _text(row.get("recipient_role"))
    uid = _text(row.get("recipient_uid"))
    assignee = _text(ticket.get("assignee_uid"))
    backup = _text(ticket.get("backup_assignee_uid"))
    status = _text(ticket.get("status"))
    due = wc.parse_dt(ticket.get("handle_due_at"))

    if event == EV_CREATED:
        return (status == "待处理" and not assignee), "ticket_assigned"
    if event == EV_DISPATCHED:
        if role == "backup":
            return (bool(backup) and backup == uid), "backup_changed"
        return (bool(assignee) and assignee == uid and status in ("处理中", "已派单")), "owner_changed"
    if event == EV_MANUAL:
        if role == "old_owner":
            return (not assignee or assignee != uid), "still_owner"
        if role == "backup":
            return (bool(backup) and backup == uid), "backup_changed"
        return (bool(assignee) and assignee == uid and status in ("处理中", "已派单")), "owner_changed"
    if event == EV_REASSIGNED:
        if role == "old_owner":
            return (not assignee or assignee != uid), "still_owner"
        if role == "backup":
            return (bool(backup) and backup == uid), "backup_changed"
        return (bool(assignee) and assignee == uid and status in ("处理中", "已派单")), "owner_changed"
    if event == EV_DUE_SOON:
        return (
            bool(assignee) and assignee == uid and status in ("处理中", "已派单")
            and (not due or now_at < due)
        ), "due_soon_stale"
    if event == EV_RETURNED:
        if role == "old_owner":
            return (not assignee or assignee != uid), "still_owner"
        if role == "backup":
            return (bool(backup) and backup == uid), "backup_changed"
        return (status == "待处理" and not assignee), "already_claimed"
    if event == EV_DISPATCHED_OVERDUE:
        rw_no = _text(ticket.get("rw_no"))
        if rw_no:
            linked = dao_base.query_one(
                "SELECT status FROM jac_rectify_ticket WHERE rw_no=%s", [rw_no]
            )
            if linked and _text(linked.get("status")) == "已闭环":
                return False, "rectify_closed"
        if role in ("group", "duty"):
            return status == "已派单", "not_dispatched"
        if role == "backup":
            return (bool(backup) and backup == uid), "backup_changed"
        return (
            bool(assignee) and assignee == uid and status == "已派单"
            and bool(due) and now_at >= due
        ), "overdue_stale"
    if event == EV_ESCALATION:
        if role == "backup":
            return (bool(backup) and backup == uid and status == "待处理" and not assignee), "backup_changed"
        if role == "group":
            return (status == "待处理" and not assignee), "already_claimed"
        if role == "duty":
            return (status == "待处理" and not assignee), "already_claimed"
        return (status == "待处理" and not assignee), "already_claimed"
    if event == EV_REOPENED:
        if role == "group":
            return (status == "待处理" and not assignee), "already_claimed"
        return (bool(assignee) and assignee == uid and status in ("处理中", "已派单")), "owner_changed"
    return True, ""


# ============================================================
# 预览 / 查询 / 重试 / 手动通知
# ============================================================
def _channel_preview(user: Mapping[str, Any], channels: Sequence[str], fallback: Sequence[str]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    selected: list[str] = []
    for channel in list(channels or []):
        ok, target, reason = _channel_target(user, channel)
        rows.append({
            "channel": channel,
            "label": CHANNEL_LABELS.get(channel, channel),
            "available": ok,
            "reason": reason or None,
            "targetMasked": _mask_target(channel, target) if ok else None,
        })
        if ok:
            selected.append(channel)
    if not selected:
        for channel in list(fallback or []):
            if channel in (channels or []):
                continue
            ok, target, reason = _channel_target(user, channel)
            rows.append({
                "channel": channel,
                "label": CHANNEL_LABELS.get(channel, channel),
                "available": ok,
                "reason": reason or ("降级渠道" if ok else ""),
                "targetMasked": _mask_target(channel, target) if ok else None,
                "fallback": True,
            })
            if ok:
                selected.append(channel)
    return {"channels": rows, "selected": selected}


def preview_assignment(
    ticket: Mapping[str, Any], assignee_uid: str, backup_uid: str = ""
) -> dict[str, Any]:
    level = _level_key(ticket)
    primary = owners.get_user(assignee_uid)
    backup = owners.get_user(backup_uid) if _text(backup_uid) else None
    ch, fb = _event_channels(level, EV_DISPATCHED)
    result: dict[str, Any] = {
        "level": level,
        "primary": None,
        "backup": None,
        "warnings": [],
    }
    if primary:
        result["primary"] = {
            "uid": primary.get("uid"), "name": primary.get("name"),
            "dept": primary.get("dept"),
            "eligible": owners.eligibility(primary, level),
            **_channel_preview(primary, ch, fb),
        }
        if not result["primary"]["selected"]:
            result["warnings"].append("主责人当前没有可用通知渠道")
    else:
        result["warnings"].append("主责人不存在或未启用")
    if backup:
        bch = ["feishu"]
        result["backup"] = {
            "uid": backup.get("uid"), "name": backup.get("name"),
            "dept": backup.get("dept"),
            "eligible": owners.eligibility(backup, level),
            **_channel_preview(backup, bch, ["email"]),
        }
    return result


def _mask_target(channel: str, target: Any) -> str:
    value = _text(target)
    if not value:
        return "待解析"
    if channel == "email":
        return mask_email(value)
    if channel == "sms":
        return mask_phone(value)
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}***{value[-4:]}"


def list_ticket_notifications(
    ticket_no: str, *, limit: int = 100, domain: str | None = None
) -> list[dict[str, Any]]:
    ticket_no = _resolve_ticket_no(ticket_no, domain)
    rows = dao_base.query(
        "SELECT id, event, channel, recipient_uid, recipient_role, target, target_name, "
        "status, attempts, next_retry_at, last_error, cancel_reason, created_at, sent_at, "
        "cancelled_at, biz_version FROM jac_notify_outbox "
        "WHERE biz_type=%s AND biz_id=%s ORDER BY id DESC",
        [_biz_type(domain), _text(ticket_no)],
        limit=max(1, min(int(limit or 100), 500)),
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        channel = _text(row.get("channel"))
        out.append({
            "id": row.get("id"),
            "event": _text(row.get("event")),
            "eventLabel": EVENT_LABELS.get(_text(row.get("event")), _text(row.get("event"))),
            "channel": channel,
            "channelLabel": CHANNEL_LABELS.get(channel, channel),
            "recipientUid": _text(row.get("recipient_uid")) or None,
            "recipientRole": _text(row.get("recipient_role")) or None,
            "recipientName": _text(row.get("target_name")) or None,
            "targetMasked": _mask_target(channel, row.get("target")),
            "status": _text(row.get("status")),
            "statusLabel": STATUS_LABELS.get(_text(row.get("status")), _text(row.get("status"))),
            "attempts": int(row.get("attempts") or 0),
            "lastError": _text(row.get("last_error")) or None,
            "cancelReason": _text(row.get("cancel_reason")) or None,
            "nextRetryAt": fmt_time(row.get("next_retry_at")),
            "createdAt": fmt_time(row.get("created_at")),
            "sentAt": fmt_time(row.get("sent_at")),
            "cancelledAt": fmt_time(row.get("cancelled_at")),
        })
    return out


def notification_health() -> dict[str, Any]:
    counts_rows = dao_base.query(
        "SELECT status, COUNT(*) AS n FROM jac_notify_outbox "
        "WHERE biz_type='warning_ticket' GROUP BY status"
    )
    counts = {_text(r.get("status")): int(r.get("n") or 0) for r in counts_rows}
    groups = {}
    for name, cfg in (policy.rules().get("groups") or {}).items():
        if not isinstance(cfg, dict):
            continue
        groups[name] = {
            "name": _text(cfg.get("name")) or name,
            "feishuChat": bool(_text(cfg.get("feishuChatId"))),
            "webhook": _text(cfg.get("webhookGroup")) or "",
            "emails": len(cfg.get("emails") or []),
            "duty": bool(_text(cfg.get("dutyUid"))),
        }
    return {
        "enabled": policy.enabled(),
        "counts": counts,
        "dead": counts.get("dead", 0),
        "blocked": counts.get("blocked", 0),
        "failed": counts.get("failed", 0),
        "groups": groups,
        "channels": {
            "feishu": {"available": policy.channel_available("feishu", target={"email": "x@example.com"})},
            "email": {"available": policy.channel_available("email", target={"email": "x@example.com"})},
            "sms": {"available": policy.channel_available("sms", target={"phone": "13800000000"})},
        },
        "generatedAt": fmt_time(wc.now_dt()),
    }


def retry_notification(outbox_id: int, actor: Mapping[str, Any] | None = None) -> dict[str, Any]:
    row = dao_base.query_one(
        "SELECT * FROM jac_notify_outbox WHERE id=%s", [int(outbox_id)]
    )
    if not row:
        raise not_found("通知任务不存在")
    if _text(row.get("biz_type")) not in {str(c["biz_type"]) for c in wd.DOMAINS.values()}:
        raise bad_param("仅支持重发预警工单通知")
    status = _text(row.get("status"))
    if status in ("sent", "sending"):
        raise bad_param("通知已发送或正在发送，不能重试")
    now_at = wc.now_dt()
    # 手动重试延长有效期，但仍由发送前校验拦截已转派/已闭环的旧任务。
    expire = now_at + timedelta(hours=24)
    dao_base.execute(
        "UPDATE jac_notify_outbox SET status='pending', attempts=0, next_retry_at=NULL, "
        "last_error=NULL, cancel_reason=NULL, cancelled_at=NULL, locked_by='', "
        "locked_at=NULL, expire_at=%s, updated_at=%s WHERE id=%s",
        [expire, now_at, int(outbox_id)],
    )
    a = wc.actor_from_user(actor)
    audit_log.emit("warning.notify.retry", actor=_text(a.get("uid")),
                   target=f"notify_outbox:{int(outbox_id)}",
                   details={"ticketNo": _text(row.get("biz_id"))})
    return {"id": int(outbox_id), "status": "pending"}


def notify_current_owner(
    ticket_no: str, actor: Mapping[str, Any] | None = None, *, request_id: str
) -> dict[str, Any]:
    req = _text(request_id)
    if not req:
        raise bad_param("requestId 不能为空", detail={"field": "requestId"})
    if len(req) > 60:
        raise bad_param("requestId 过长", detail={"field": "requestId"})
    ticket = _load_ticket(ticket_no)
    if not ticket:
        raise not_found("预警工单不存在")
    if _text(ticket.get("status")) == "已闭环":
        raise bad_param("已闭环工单不能再发送处理提醒")
    if not _text(ticket.get("assignee_uid")):
        raise bad_param("工单尚未指定负责人，请先派单或认领")
    with dao_base.transaction() as cur:
        result = enqueue_event_tx(
            cur, EV_MANUAL, ticket, actor=actor, occurrence=req,
            note="管理员再次通知当前责任人",
        )
    a = wc.actor_from_user(actor)
    audit_log.emit("warning.notify.manual", actor=_text(a.get("uid")),
                   target=f"warning_ticket:{_text(ticket.get('ticket_no'))}",
                   details={"enqueued": result.get("enqueued", 0)})
    return result


# ============================================================
# 定时扫描：临期 / 已派单超期 / 无主升级 / 每日汇总
# ============================================================
def _scan_ticket_ids(sql: str, args: Sequence[Any], limit: int = 500) -> list[dict[str, Any]]:
    return dao_base.query(sql, list(args), limit=max(1, min(int(limit or 500), 1000)))


def _recent_enough(ticket: Mapping[str, Any], now_at: datetime) -> bool:
    """避免上线后给长期积压/历史迁移工单批量补发催办。"""
    occurred = wc.parse_dt(ticket.get("occurred_at")) or wc.parse_dt(ticket.get("created_at"))
    if not occurred:
        return True
    return (now_at - occurred) <= timedelta(days=policy.max_scan_age_days())


def _enqueue_from_scan(
    tick: Mapping[str, Any], event: str, *, occurrence: str, trigger_level: str = "",
    group_name: str = "", now_at: datetime,
) -> bool:
    try:
        with dao_base.transaction() as cur:
            if trigger_level == "L2":
                # 已有当前版本的 L2 任务就不再重复取消/入队（取消后再入队会命中旧键）。
                version = int(tick.get("version") or 1)
                cur.execute(
                    "SELECT id FROM jac_notify_outbox WHERE biz_type=%s "
                    "AND biz_id=%s AND event=%s AND biz_version=%s "
                    "AND dedupe_key LIKE %s LIMIT 1",
                    [_biz_type(), _text(tick.get("ticket_no")), event, version, "%:L2:%"],
                )
                if cur.fetchone():
                    return False
                # L2 覆盖尚未发出的 L1，避免同一张工单同时收到两级催办。
                cancel_ticket_tasks_tx(
                    cur, _text(tick.get("ticket_no")), reason="escalated_l2",
                    events=[event],
                )
            res = enqueue_event_tx(
                cur, event, tick, now_at=now_at, occurrence=occurrence,
                trigger_level=trigger_level, group_name=group_name,
            )
        return bool(res.get("enqueued"))
    except Exception:  # noqa: BLE001 - 单张工单失败不影响扫描
        logger.exception("预警通知扫描入队失败 | ticket=%s event=%s",
                         tick.get("ticket_no"), event)
        return False


def _scan_due_soon(now_at: datetime) -> int:
    window = policy.due_soon_minutes()
    until = now_at + timedelta(minutes=window)
    rows = _scan_ticket_ids(
        f"SELECT {wc.TICKET_COLS} FROM {_tt()} "
        "WHERE status IN ('处理中','已派单') AND suppressed_silence_id IS NULL "
        "AND handle_due_at IS NOT NULL AND handle_due_at>%s AND handle_due_at<=%s "
        "ORDER BY handle_due_at ASC, id ASC",
        [now_at, until],
    )
    count = 0
    for row in rows:
        if not _recent_enough(row, now_at):
            continue
        level = _level_key(row)
        if policy.in_quiet_hours(now_at) and not policy.bypass_quiet(level):
            continue
        due = wc.parse_dt(row.get("handle_due_at"))
        assigned_at = wc.parse_dt(row.get("dispatched_at")) or wc.parse_dt(row.get("claimed_at"))
        if not due or not assigned_at:
            continue
        # 派单时距到期不足提醒窗口：合并到派单通知，不重复发临期提醒。
        if (due - assigned_at).total_seconds() <= window * 60 + 60:
            continue
        if _enqueue_from_scan(
            row, EV_DUE_SOON, occurrence=f"due:{fmt_time(due)}", now_at=now_at,
        ):
            count += 1
    return count


def _scan_dispatched_overdue(now_at: datetime) -> int:
    rows = _scan_ticket_ids(
        f"SELECT {wc.TICKET_COLS} FROM {_tt()} "
        "WHERE status='已派单' AND suppressed_silence_id IS NULL "
        "AND handle_due_at IS NOT NULL AND handle_due_at<=%s "
        "ORDER BY handle_due_at ASC, id ASC",
        [now_at],
    )
    count = 0
    for row in rows:
        if not _recent_enough(row, now_at):
            continue
        level = _level_key(row)
        if _legacy_tightening_skip(EV_DISPATCHED_OVERDUE, row):
            continue
        due = wc.parse_dt(row.get("handle_due_at"))
        if not due:
            continue
        elapsed = (now_at - due).total_seconds() / 60.0
        t1, t2 = (policy.escalation_thresholds(level, "dispatched") + [0, 1])[:2]
        trigger = ""
        if elapsed >= t2:
            trigger = "L2"
        elif elapsed >= t1:
            trigger = "L1"
        if not trigger:
            continue
        if policy.in_quiet_hours(now_at) and not policy.bypass_quiet(level):
            continue
        gname = _group_name_for(row, trigger)
        if _enqueue_from_scan(
            row, EV_DISPATCHED_OVERDUE, occurrence=trigger, trigger_level=trigger,
            group_name=gname, now_at=now_at,
        ):
            count += 1
    return count


def _scan_unclaimed(now_at: datetime) -> int:
    rows = _scan_ticket_ids(
        f"SELECT {wc.TICKET_COLS} FROM {_tt()} "
        "WHERE status='待处理' AND assignee_uid IS NULL "
        "AND suppressed_silence_id IS NULL ORDER BY updated_at ASC, id ASC",
        [],
    )
    count = 0
    for row in rows:
        if not _recent_enough(row, now_at):
            continue
        if _legacy_tightening_skip(EV_ESCALATION, row):
            continue
        level = _level_key(row)
        base = (
            wc.parse_dt(row.get("last_return_at"))
            or wc.parse_dt(row.get("updated_at"))
            or wc.parse_dt(row.get("created_at"))
        )
        if not base:
            continue
        elapsed = (now_at - base).total_seconds() / 60.0
        t1, t2 = (policy.escalation_thresholds(level, "unclaimed") + [60, 240])[:2]
        trigger = ""
        if elapsed >= t2:
            trigger = "L2"
        elif elapsed >= t1:
            trigger = "L1"
        if not trigger:
            continue
        if policy.in_quiet_hours(now_at) and not policy.bypass_quiet(level):
            continue
        gname = _group_name_for(row, trigger)
        if _enqueue_from_scan(
            row, EV_ESCALATION, occurrence=trigger, trigger_level=trigger,
            group_name=gname, now_at=now_at,
        ):
            count += 1
    return count


def _minute_diff(now_at: datetime, hhmm: str) -> int | None:
    parts = _text(hhmm).split(":")
    if len(parts) < 2:
        return None
    try:
        target = int(parts[0]) * 60 + int(parts[1])
    except (TypeError, ValueError):
        return None
    current = now_at.hour * 60 + now_at.minute
    diff = abs(current - target)
    return min(diff, 1440 - diff)


def _enqueue_digest_user(
    user: Mapping[str, Any], tickets: Sequence[Mapping[str, Any]], now_at: datetime
) -> bool:
    from services import notify_outbox  # noqa: PLC0415

    if not tickets:
        return False
    highest = "预警"
    for lv in ("红灯", "判异", "预警"):
        if any(_level_key(t) == lv for t in tickets):
            highest = lv
            break
    channels = policy.channels_for(highest, "digest")
    plans = _user_plans(
        user, level=highest, event=EV_DIGEST, role="primary",
        channels=channels, fallback=[],
    )
    if not plans:
        return False
    uid_value = _text(user.get("uid")) or "user"
    no = uid_value[:32]
    date_key = now_at.strftime("%Y-%m-%d")
    lines = []
    for t in tickets[:8]:
        lines.append(
            f"- {t.get('ticket_no')} · {_level_key(t)} · "
            f"{_text(t.get('device_code')) or '—'} · 截止 {_fmt_due(t)}"
        )
    if len(tickets) > 8:
        lines.append(f"- 另有 {len(tickets) - 8} 张，请登录工作台查看")
    title = f"预警工单每日待办（{len(tickets)} 单）"
    body = "您名下仍有无未闭环预警工单：\n" + "\n".join(lines)
    link = (
        policy.public_base_url().rstrip("/") + "/#/maintenance/warnings"
        if policy.public_base_url() else "/#/maintenance/warnings"
    )
    inserted = 0
    with dao_base.transaction() as cur:
        for plan in plans:
            ch = _text(plan.get("channel")) or "feishu"
            key = f"warning:digest:{date_key}:{no}:{ch}"[:191]
            did = notify_outbox.enqueue_tx(
                cur,
                dedupe_key=key,
                channel=ch,
                target=_text(plan.get("target")),
                target_name=_text(plan.get("targetName")),
                title=title,
                body=body,
                link_url=link,
                payload={
                    "ticketNo": "",
                    "event": EV_DIGEST,
                    "recipientRole": "primary",
                    "email": _text(user.get("email")),
                    "phone": _text(user.get("phone")),
                    "smsParams": {},
                },
                status="blocked" if _text(plan.get("blockedReason")) else "pending",
                last_error=_text(plan.get("blockedReason")) or None,
                biz_type=_biz_type(),
                biz_id=f"digest:{uid_value}"[:64],
                biz_version=0,
                event=EV_DIGEST,
                recipient_uid=_text(user.get("uid")),
                recipient_role="primary",
                severity=policy.severity(highest),
                expire_at=(now_at + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0),
            )
            if did:
                inserted += 1
    return bool(inserted)


def run_digest(now_at: datetime | None = None) -> int:
    cfg = policy.digest_cfg()
    if not cfg.get("enabled", True):
        return 0
    now_at = now_at or wc.now_dt()
    window = max(1, int(cfg.get("windowMinutes") or 10))
    owner_diff = _minute_diff(now_at, _text(cfg.get("ownerTime") or "08:30"))
    manager_diff = _minute_diff(now_at, _text(cfg.get("managerTime") or "09:00"))
    count = 0
    if owner_diff is not None and owner_diff <= window:
        rows = _scan_ticket_ids(
            f"SELECT {wc.TICKET_COLS} FROM {_tt()} "
            "WHERE status IN ('处理中','已派单') AND suppressed_silence_id IS NULL "
            "AND assignee_uid IS NOT NULL ORDER BY assignee_uid, handle_due_at ASC",
            [], limit=2000,
        )
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(_text(row.get("assignee_uid")), []).append(dict(row))
        for uid, items in grouped.items():
            user = owners.get_user(uid)
            if user and _enqueue_digest_user(user, items, now_at):
                count += 1
    if manager_diff is not None and manager_diff <= window:
        # 主管汇总：无主/已派单超期数量，发送到主管组。
        pending = dao_base.scalar(
            f"SELECT COUNT(*) FROM {_tt()} WHERE status='待处理' "
            "AND assignee_uid IS NULL AND suppressed_silence_id IS NULL"
        ) or 0
        overdue = dao_base.scalar(
            f"SELECT COUNT(*) FROM {_tt()} WHERE status='已派单' "
            "AND handle_due_at IS NOT NULL AND handle_due_at<=%s "
            "AND suppressed_silence_id IS NULL",
            [now_at],
        ) or 0
        if int(pending) or int(overdue):
            from services import notify_outbox  # noqa: PLC0415

            gname = policy.supervisor_group_name()
            plans = _group_plans(gname, level="判异", event=EV_DIGEST)
            date_key = now_at.strftime("%Y-%m-%d")
            title = "预警工单每日汇总（主管）"
            body = f"当前无主待认领 {int(pending)} 单，已派单超期 {int(overdue)} 单。"
            with dao_base.transaction() as cur:
                for plan in plans:
                    if _text(plan.get("recipientRole")) == "group" and plan.get("channel") in ("feishu_chat", "feishu_webhook"):
                        key = f"warning:digest:{date_key}:manager:{plan.get('channel')}"[:191]
                        did = notify_outbox.enqueue_tx(
                            cur,
                            dedupe_key=key,
                            channel=_text(plan.get("channel")),
                            target=_text(plan.get("target")),
                            target_name=_text(plan.get("targetName")),
                            title=title,
                            body=body,
                            link_url=(
                                policy.public_base_url().rstrip("/") + "/#/maintenance/warnings"
                                if policy.public_base_url() else "/#/maintenance/warnings"
                            ),
                            payload={"event": EV_DIGEST, "recipientRole": "group"},
                            status="blocked" if _text(plan.get("blockedReason")) else "pending",
                            last_error=_text(plan.get("blockedReason")) or None,
                            biz_type=_biz_type(),
                            biz_id="digest:manager",
                            biz_version=0,
                            event=EV_DIGEST,
                            recipient_role="group",
                            severity="major",
                            expire_at=(now_at + timedelta(hours=24)),
                        )
                        if did:
                            count += 1
    return count


def scan_ticket_notifications(now_at: datetime | None = None, *, limit: int = 500) -> dict[str, Any]:
    at = now_at or wc.now_dt()
    due_soon = _scan_due_soon(at)
    overdue = _scan_dispatched_overdue(at)
    unclaimed = _scan_unclaimed(at)
    digests = run_digest(at)
    return {
        "dueSoon": due_soon,
        "dispatchedOverdue": overdue,
        "unclaimedEscalation": unclaimed,
        "digest": digests,
        "at": fmt_time(at),
    }


def send_test_notification(
    user_uid: str, actor: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """向指定账号当前可用的全部渠道发一条测试通知（任务进 outbox）。"""
    from services import notify_outbox  # noqa: PLC0415

    user = owners.get_user(user_uid)
    if not user or int(user.get("status") or 0) != 1:
        raise not_found("账号不存在或未启用")
    plans = _user_plans(
        user, level="红灯", event=EV_MANUAL, role="primary",
        channels=["feishu", "email", "sms"], fallback=[],
    )
    now_at = wc.now_dt()
    batch = uuid.uuid4().hex[:12]
    enqueued = 0
    channels: list[str] = []
    with dao_base.transaction() as cur:
        for plan in plans:
            ch = _text(plan.get("channel")) or "feishu"
            blocked = _text(plan.get("blockedReason"))
            did = notify_outbox.enqueue_tx(
                cur,
                dedupe_key=f"warning:test:{_text(user_uid)}:{batch}:{ch}"[:191],
                channel=ch,
                target=_text(plan.get("target")),
                target_name=_text(user.get("name")),
                title="预警通知渠道测试",
                body=(
                    "这是一条预警通知测试消息。收到即代表该渠道可用于接收"
                    "预警工单派单、临期和升级提醒。"
                ),
                payload={
                    "email": _text(user.get("email")), "phone": _text(user.get("phone")),
                    "smsParams": {"ticketNo": "TEST", "level": "测试", "device": "TEST",
                                  "dueTime": "-"},
                },
                status="blocked" if blocked else "pending",
                last_error=blocked or None,
                biz_type="notification_test",
                biz_id=_text(user_uid)[:64],
                biz_version=0,
                event="test.notify",
                recipient_uid=_text(user_uid),
                recipient_role="primary",
                severity="warning",
            )
            if did:
                enqueued += 1
                if not blocked:
                    channels.append(ch)
    a = wc.actor_from_user(actor)
    audit_log.emit("notification.test", actor=_text(a.get("uid")),
                   target=f"user:{_text(user_uid)}",
                   details={"count": enqueued, "channels": ",".join(channels)})
    return {"enqueued": enqueued, "channels": channels, "queued": True}


# ============================================================
# 兼容旧调用：保留按 UID 直接发送的薄包装（新流程已不再调用）
# ============================================================
def notify_ticket_event(
    event: str, ticket: Mapping[str, Any], target_uids: Sequence[str], message: str
) -> dict[str, Any]:
    """兼容旧调用方；新预警流程使用事务内 ``enqueue_event_tx``。"""
    if not ticket or ticket.get("suppressed"):
        return {"sent": False, "skipped": True, "reason": "suppressed"}
    uids = list(dict.fromkeys(_text(x) for x in (target_uids or []) if _text(x)))
    if not uids:
        return {"sent": False, "skipped": True, "reason": "no_recipient"}
    try:
        from services import notify_service  # noqa: PLC0415

        emails: list[str] = []
        phones: list[str] = []
        for uid in uids:
            user = owners.get_user(uid)
            if not user:
                continue
            if user.get("email") and user["email"] not in emails:
                emails.append(user["email"])
            if user.get("phone") and user["phone"] not in phones:
                phones.append(user["phone"])
        result = notify_service.send_alert({
            "level": policy.severity(_level_key(ticket)),
            "title": f"预警工单 {_text(ticket.get('ticketNo') or ticket.get('ticket_no'))} 提醒",
            "message": message,
            "dedup_key": f"warning:{_text(ticket.get('ticketNo') or ticket.get('ticket_no'))}:{event}:{ticket.get('version') or ''}",
            "emails": emails,
            "phones": phones,
            "throttle_seconds": 1,
        })
        return {"sent": bool(result.get("sent")), "result": result}
    except Exception as exc:  # noqa: BLE001
        logger.warning("旧预警通知发送失败 | event=%s err=%s", event, exc)
        return {"sent": False, "error": str(exc)}
