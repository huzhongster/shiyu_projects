"""告警通知分发：把一条业务事件送到「站内信 + 企业微信 / 短信 / 邮件」。

背景：系统里早就有 ``notification_rule``（事件 × 通道 × 收件人）、
``notification_channel``（通道接入配置）和 ``notification_setting``（免打扰），
但 :meth:`NotificationService.push` 只写库 —— 规则与通道形同摆设，告警永远
出不了站内信。本模块补上「读规则 → 看通道 → 真发 → 记投递」这一段。

设计取舍：

* **不阻塞主链路**：业务事务里调用 :meth:`dispatch`，所有外部失败都在内部
  吞掉并落到 ``notification_delivery``（``FAILED`` / ``SKIPPED``），绝不抛给调用方。
* **可解释**：投递记录写明通道、事件、目标、HTTP 状态与错误，SYS-06 的「投递
  日志」直接读它，管理员能自己回答「为什么没发出去」。
* **降级明确**：短信/邮件没有现成 provider 实现，落到 ``NOT_IMPLEMENTED`` 而
  不是假装成功；企业微信走**群机器人 webhook**（无需 corpId 换 token）。
* **免打扰只影响外部通道**：站内信永远落库，``quiet_channels`` 是「免打扰期间
  仍然放行」的白名单。
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any, Mapping, Sequence

import httpx

from app.core.config import get_settings
from app.models.system import (
    NotificationChannel,
    NotificationDelivery,
    NotificationRule,
    NotificationSetting,
)
from app.services.base import BaseService

settings = get_settings()

#: 通道状态
STATUS_SUCCESS = "SUCCESS"
STATUS_FAILED = "FAILED"
STATUS_SKIPPED = "SKIPPED"
STATUS_NOT_IMPLEMENTED = "NOT_IMPLEMENTED"

#: 外部通道（站内信不走投递表）
EXTERNAL_CHANNELS: tuple[str, ...] = ("WECHAT", "SMS", "EMAIL")

#: 事件中文名（缺省回落到事件码）
EVENT_LABELS: dict[str, str] = {
    "work_order.dispatched": "工单下达",
    "work_order.delayed": "工单延期预警",
    "task.dispatched": "任务派工",
    "work_report.rejected": "报工被驳回",
    "work_report.approved": "报工审核通过",
    "stock.below_safety": "库存低于安全库存",
    "quality.defect_created": "新增不良记录",
    "purchase.arrived": "采购到货",
    "wage.period_locked": "工资周期锁定",
    "andon.created": "安灯异常上报",
    "andon.escalated": "安灯异常升级",
}


def _hhmm(value: Any, fallback: str) -> str:
    text = str(value or "").strip()
    return text[:5] if len(text) >= 4 else fallback


def _minutes(text: str) -> int:
    try:
        hour, minute = text.split(":")[:2]
        return int(hour) * 60 + int(minute)
    except (AttributeError, ValueError):
        return 0


def in_quiet_window(start: str, end: str, at: dt.datetime) -> bool:
    """判断 ``at`` 是否落在免打扰时段（支持跨夜，如 22:00-07:00）。"""
    current = at.hour * 60 + at.minute
    begin, stop = _minutes(start), _minutes(end)
    if begin == stop:
        return False
    if begin < stop:
        return begin <= current < stop
    return current >= begin or current < stop


def _dump(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


class NotificationDispatchService(BaseService):
    """按规则把告警分发到各通道，并逐条记录投递结果。"""

    def __init__(self, session) -> None:
        super().__init__(session)

    # -------------------------------------------------------------- 查询辅助
    async def _rules(self, event: str) -> list[NotificationRule]:
        from sqlalchemy import select

        stmt = (
            select(NotificationRule)
            .where(
                NotificationRule.tenant_id == self.tenant_id,
                NotificationRule.enabled == 1,
                NotificationRule.event == event,
            )
            .order_by(NotificationRule.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def _channels(self) -> dict[str, NotificationChannel]:
        from sqlalchemy import select

        stmt = select(NotificationChannel).where(
            NotificationChannel.tenant_id == self.tenant_id
        )
        return {row.code: row for row in (await self.session.execute(stmt)).scalars().all()}

    async def _setting(self) -> NotificationSetting | None:
        from sqlalchemy import select

        stmt = (
            select(NotificationSetting)
            .where(NotificationSetting.tenant_id == self.tenant_id)
            .order_by(NotificationSetting.id.asc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()

    async def _resolve_users(self, receivers: Mapping[str, Any] | None) -> list[int]:
        """``receivers={"roles": ["R2"], "users": [7]}`` → 去重后的用户 ID 列表。"""
        from sqlalchemy import select

        from app.models.org import Role, User, UserRole

        raw = dict(receivers or {})
        user_ids = {int(x) for x in (raw.get("users") or []) if str(x).strip().isdigit()}
        role_codes = [str(x).strip() for x in (raw.get("roles") or []) if str(x).strip()]
        if role_codes:
            stmt = (
                select(User.id)
                .join(UserRole, UserRole.user_id == User.id)
                .join(Role, Role.id == UserRole.role_id)
                .where(
                    User.tenant_id == self.tenant_id,
                    User.is_deleted == 0,
                    User.status == "ACTIVE",
                    UserRole.tenant_id == self.tenant_id,
                    Role.code.in_(role_codes),
                )
            )
            user_ids |= {int(x) for x in (await self.session.execute(stmt)).scalars().all()}
        user_ids.discard(0)
        return sorted(user_ids)

    # -------------------------------------------------------------- 投递记录
    def _record(
        self,
        *,
        channel: str,
        event: str,
        title: str,
        rule_id: int | None,
        status: str,
        target: str | None = None,
        http_status: int | None = None,
        error: str | None = None,
        biz_type: str | None = None,
        biz_id: int | None = None,
    ) -> NotificationDelivery:
        row = NotificationDelivery(
            tenant_id=self.tenant_id,
            channel=channel,
            event=event,
            rule_id=rule_id,
            title=title[:128],
            target=(target or None),
            status=status,
            http_status=http_status,
            error=(error[:500] if error else None),
            attempts=1,
            biz_type=biz_type,
            biz_id=biz_id,
        )
        self.session.add(row)
        return row

    # -------------------------------------------------------------- 通道发送
    async def _send_wechat(self, config: Mapping[str, Any], payload: Mapping[str, Any]) -> tuple[str, int | None, str | None]:
        """企业微信群机器人 webhook 投递（markdown 消息）。"""
        url = str(config.get("webhookUrl") or config.get("webhook") or "").strip()
        if not url:
            return STATUS_SKIPPED, None, "未配置企业微信群机器人 webhookUrl"
        lines = [f"**{payload.get('title') or '告警通知'}**"]
        content = str(payload.get("content") or "").strip()
        if content:
            lines.append(content)
        extra = payload.get("extra") or {}
        for key, value in extra.items():
            if value not in (None, ""):
                lines.append(f"> {key}：{value}")
        body = {"msgtype": "markdown", "markdown": {"content": "\n".join(lines)}}
        try:
            async with httpx.AsyncClient(timeout=float(config.get("timeout") or 8.0)) as client:
                resp = await client.post(url, json=body)
            if 200 <= resp.status_code < 300:
                return STATUS_SUCCESS, resp.status_code, None
            return STATUS_FAILED, resp.status_code, resp.text[:200]
        except Exception as exc:  # noqa: BLE001 - 外部失败不能影响业务
            return STATUS_FAILED, None, f"{type(exc).__name__}: {exc}"

    async def _deliver(
        self,
        *,
        channel: str,
        config: Mapping[str, Any],
        payload: Mapping[str, Any],
    ) -> tuple[str, int | None, str | None]:
        if channel == "WECHAT":
            return await self._send_wechat(config, payload)
        # 短信 / 邮件：接入字段与 UI 已就绪，provider 实现留待对接（不做假成功）
        return STATUS_NOT_IMPLEMENTED, None, f"{channel} 通道已配置，当前版本尚未接入发送实现"

    # -------------------------------------------------------------- 主入口
    async def dispatch(
        self,
        event: str,
        *,
        title: str,
        content: str | None = None,
        link: str | None = None,
        level: str = "INFO",
        category: str = "SYSTEM",
        biz_type: str | None = None,
        biz_id: int | None = None,
        user_ids: Sequence[int] | None = None,
        extra: Mapping[str, Any] | None = None,
        inbox: bool = True,
    ) -> dict[str, Any]:
        """把一条告警按启用规则分发出去，返回各通道的发送结果汇总。

        ``user_ids`` 是「规则没匹配到人时」的兜底收件人（例如安灯的直接责任人），
        保证告警不会因为规则没配而彻底丢失。``inbox=False`` 用于调用方已经自己
        精确投递过站内信的场景（如安灯升级），只走外部通道，避免重复打扰。
        """
        from app.services.system_service import NotificationService

        event = str(event or "").strip()
        result: dict[str, Any] = {
            "event": event,
            "eventName": EVENT_LABELS.get(event, event),
            "title": title,
            "inbox": 0,
            "channels": {},
            "deliveries": [],
        }
        if not event:
            return result

        rules = await self._rules(event)
        channels = await self._channels()
        setting = await self._setting()
        now = dt.datetime.now()
        quiet = bool(setting and setting.quiet_enabled) and in_quiet_window(
            _hhmm(setting.quiet_start, "22:00"), _hhmm(setting.quiet_end, "07:00"), now
        )
        allowed = {str(x).strip().upper() for x in ((setting.quiet_channels if setting else None) or [])}

        notify = NotificationService(self.session)
        inbox_sent = 0
        fallback = sorted({int(x) for x in (user_ids or []) if str(x).strip().isdigit()})

        if not rules:
            # 没有规则：至少把站内信发给兜底收件人，不让告警无声无息
            if fallback and inbox:
                inbox_sent += await notify.push(
                    title=title, content=content, user_ids=fallback, category=category,
                    level=level, biz_type=biz_type, biz_id=biz_id, link=link,
                )
            result["inbox"] = inbox_sent
            return result

        payload = {
            "title": title,
            "content": content or "",
            "link": link,
            "level": level,
            "event": event,
            "eventName": EVENT_LABELS.get(event, event),
            "extra": dict(extra or {}),
        }

        for rule in rules:
            channel = str(rule.channel or "INBOX").strip().upper()
            recipients = await self._resolve_users(rule.receivers)
            if channel == "INBOX":
                if not inbox:
                    continue  # 调用方已自行精确投递站内信
                targets = recipients or fallback
                if targets:
                    inbox_sent += await notify.push(
                        title=title, content=content, user_ids=targets, category=category,
                        level=level, biz_type=biz_type, biz_id=biz_id, link=link,
                    )
                result["channels"]["INBOX"] = {"status": STATUS_SUCCESS, "count": len(targets)}
                continue

            if channel not in EXTERNAL_CHANNELS:
                result["channels"][channel] = {"status": STATUS_SKIPPED, "reason": "未知通道"}
                continue
            if not settings.notify_external_enabled:
                self._record(
                    channel=channel, event=event, title=title, rule_id=rule.id,
                    status=STATUS_SKIPPED, error="外部推送总开关已关闭",
                    biz_type=biz_type, biz_id=biz_id,
                )
                result["channels"][channel] = {"status": STATUS_SKIPPED, "reason": "外部推送总开关已关闭"}
                continue
            row = channels.get(channel)
            if row is None or not row.enabled:
                self._record(
                    channel=channel, event=event, title=title, rule_id=rule.id,
                    status=STATUS_SKIPPED, error="通道未启用",
                    biz_type=biz_type, biz_id=biz_id,
                )
                result["channels"][channel] = {"status": STATUS_SKIPPED, "reason": "通道未启用"}
                continue
            if quiet and channel not in allowed:
                self._record(
                    channel=channel, event=event, title=title, rule_id=rule.id,
                    status=STATUS_SKIPPED, error="命中免打扰时段",
                    biz_type=biz_type, biz_id=biz_id,
                )
                result["channels"][channel] = {"status": STATUS_SKIPPED, "reason": "命中免打扰时段"}
                continue

            config = dict(row.config or {})
            target = str(config.get("webhookUrl") or config.get("fromAddr")
                         or config.get("signName") or "")[:255] or None
            status, http_status, error = await self._deliver(
                channel=channel, config=config, payload=payload
            )
            record = self._record(
                channel=channel, event=event, title=title, rule_id=rule.id,
                status=status, target=target, http_status=http_status, error=error,
                biz_type=biz_type, biz_id=biz_id,
            )
            result["channels"][channel] = {
                "status": status, "httpStatus": http_status, "error": error,
                "target": target, "deliveryId": None,
            }
            result["deliveries"].append(record)

        try:
            await self.session.flush()
        except Exception:  # noqa: BLE001 - 投递记录失败不影响主流程
            pass
        result["inbox"] = inbox_sent
        for item in result["deliveries"]:
            payload_ref = result["channels"].get(item.channel)
            if isinstance(payload_ref, dict):
                payload_ref["deliveryId"] = item.id
        result.pop("deliveries", None)
        return result

    # -------------------------------------------------------------- 连通性测试
    async def test_channel(self, code: str) -> dict[str, Any]:
        """给「发送测试」按钮用：立即投递一条测试消息并返回结果。"""
        channel = str(code or "").strip().upper()
        rows = await self._channels()
        row = rows.get(channel)
        if row is None:
            return {"code": channel, "status": STATUS_SKIPPED, "error": "通道不存在"}
        if not row.enabled:
            return {"code": channel, "status": STATUS_SKIPPED, "error": "通道未启用"}
        config = dict(row.config or {})
        payload = {
            "title": "通知通道连通性测试",
            "content": "这是一条来自黑湖小工单（AI 版）的测试消息，收到即代表通道可用。",
            "extra": {"时间": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
        }
        status, http_status, error = await self._deliver(
            channel=channel, config=config, payload=payload
        )
        self._record(
            channel=channel, event="system.test", title=payload["title"], rule_id=None,
            status=status, http_status=http_status, error=error,
            target=str(config.get("webhookUrl") or config.get("fromAddr") or "")[:255] or None,
            biz_type="system", biz_id=None,
        )
        try:
            await self.session.flush()
        except Exception:  # noqa: BLE001
            pass
        return {
            "code": channel,
            "status": status,
            "httpStatus": http_status,
            "error": error,
        }

    # -------------------------------------------------------------- 投递日志
    async def deliveries(self, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        from sqlalchemy import func, select

        params = params or {}
        page = max(1, int(params.get("page") or 1))
        page_size = min(200, max(1, int(params.get("pageSize") or 20)))
        stmt = select(NotificationDelivery).where(
            NotificationDelivery.tenant_id == self.tenant_id
        )
        channel = str(params.get("channel") or "").strip().upper()
        if channel:
            stmt = stmt.where(NotificationDelivery.channel == channel)
        status = str(params.get("status") or "").strip().upper()
        if status:
            stmt = stmt.where(NotificationDelivery.status == status)

        total = (await self.session.execute(
            select(func.count()).select_from(stmt.subquery())
        )).scalar_one()
        rows = list((await self.session.execute(
            stmt.order_by(NotificationDelivery.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )).scalars().all())
        return {
            "list": [
                {
                    "id": row.id,
                    "channel": row.channel,
                    "event": row.event,
                    "eventName": EVENT_LABELS.get(row.event, row.event),
                    "ruleId": row.rule_id,
                    "title": row.title,
                    "target": row.target,
                    "status": row.status,
                    "httpStatus": row.http_status,
                    "error": row.error,
                    "attempts": row.attempts,
                    "bizType": row.biz_type,
                    "bizId": row.biz_id,
                    "createdAt": row.created_at.strftime("%Y-%m-%d %H:%M:%S")
                    if isinstance(row.created_at, dt.datetime) else row.created_at,
                }
                for row in rows
            ],
            "total": int(total or 0),
            "page": page,
            "pageSize": page_size,
        }
