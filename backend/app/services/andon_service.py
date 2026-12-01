"""安灯异常（MF-055~059）服务：异常上报、响应处置、SLA 升级与看板统计。"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping, Sequence

from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.andon import AndonCall, AndonSlaRule
from app.models.work_order import WorkOrder, WorkOrderTask
from app.repositories.andon_repo import (
    OPEN_STATUSES,
    AndonActionRepo,
    AndonCallRepo,
    AndonSlaRuleRepo,
)
from app.schemas.serializer import page_payload, serialize_row
from app.services.base import BaseService, get, num, required
from app.services import anomaly_taxonomy
from app.services.numbering import NumberService
from app.services.state_machines import LABELS, allowed_events, transit

settings = get_settings()

CALL_TYPES = {
    "MATERIAL": "缺料",
    "EQUIPMENT": "设备故障",
    "QUALITY": "质量异常",
    "DRAWING": "图纸问题",
    "PROCESS": "工艺异常",
    "OTHER": "其他",
}
LEVELS = {"L1": "一级（班组）", "L2": "二级（车间）", "L3": "三级（厂部）"}
STATUS_LABELS = {
    "OPEN": "待响应",
    "ACK": "已响应",
    "HANDLING": "处理中",
    "RESOLVED": "已解决",
    "CLOSED": "已关闭",
    "CANCELLED": "已取消",
}
STATUS_TONES = {
    "OPEN": "delay",
    "ACK": "warning",
    "HANDLING": "running",
    "RESOLVED": "done",
    "CLOSED": "neutral",
    "CANCELLED": "neutral",
}
EVENT_ACTIONS = {
    "ACK": "ACK",
    "HANDLE": "HANDLE",
    "TRANSFER": "TRANSFER",
    "RESOLVE": "RESOLVE",
    "CLOSE": "CLOSE",
    "CANCEL": "CANCEL",
    "REOPEN": "REOPEN",
}
NEXT_LEVEL = {"L1": "L2", "L2": "L3", "L3": "L3"}


class AndonService(BaseService):
    """安灯：上报 → 响应 → 处置 → 解决 → 关闭，超时自动升级。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.calls = AndonCallRepo(session)
        self.actions = AndonActionRepo(session)
        self.rules = AndonSlaRuleRepo(session)
        self.numbering = NumberService(session)

    # ================================================================ 元数据
    async def meta(self) -> dict:
        rules = await self.rules.find_all(enabled=1, limit=200)
        return {
            "type": CALL_TYPES,
            "level": LEVELS,
            "status": STATUS_LABELS,
            "statusTones": STATUS_TONES,
            "eventLabel": {key: LABELS.get(key, key) for key in EVENT_ACTIONS},
            "defaultSlaMinutes": int(settings.andon_sla_default_minutes),
            "autoEscalate": bool(settings.andon_auto_escalate),
            "escalateRole": settings.andon_escalate_role,
            "ruleCount": len(rules),
            "openCount": await self.calls.count(status="OPEN"),
        }

    # ================================================================ 列表/详情
    async def page(self, params: Mapping[str, Any]) -> dict:
        result = await self.calls.paginate(params, scope=self.data_scope())
        items = [self._decorate(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, call_id: int) -> dict:
        row = await self.calls.require(call_id, message="安灯异常不存在")
        data = self._decorate(row)
        data["actions"] = [serialize_row(item) for item in await self.actions.of(call_id)]
        data["allowedEvents"] = allowed_events("andon", row.status)
        return data

    async def action_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.actions.paginate(params)
        return page_payload(
            [serialize_row(row) for row in result.items],
            result.total,
            result.page,
            result.page_size,
        )

    # ================================================================ 上报
    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        call_type = self._enum(payload, "type", CALL_TYPES, "MATERIAL")
        level = self._enum(payload, "level", LEVELS, "L1")
        reported_at = self._moment(get(payload, "reportedAt")) or dt.datetime.now()
        wo = None
        wo_id = get(payload, "woId")
        if wo_id:
            wo = await self._wo(int(wo_id))
        task = None
        task_id = get(payload, "taskId")
        if task_id:
            task = await self._task(int(task_id))
            if wo is None and task is not None:
                wo = await self._wo(int(task.wo_id))
        sla = await self._sla_of(call_type, level)
        response_minutes = int(
            get(payload, "responseMinutes")
            or (sla.response_minutes if sla else settings.andon_sla_default_minutes)
        )
        resolve_minutes = int(
            get(payload, "resolveMinutes")
            or (sla.resolve_minutes if sla else settings.andon_sla_default_minutes * 2)
        )
        andon_no = await self.numbering.generate("andon")
        is_line_stop = bool(get(payload, "isLineStop"))
        row = self.calls.new(
            andon_no=andon_no,
            type=call_type,
            level=level,
            title=str(get(payload, "title") or "") or f"{CALL_TYPES[call_type]}异常",
            description=get(payload, "description"),
            status="OPEN",
            wo_id=wo.id if wo else None,
            wo_no=wo.wo_no if wo else get(payload, "woNo"),
            task_id=task.id if task else None,
            process_id=task.process_id if task else get(payload, "processId"),
            process_name=task.process_name_snapshot if task else get(payload, "processName"),
            device_id=get(payload, "deviceId") or (task.device_id if task else None),
            device_name=get(payload, "deviceName"),
            team_id=get(payload, "teamId") or (
                task.assignee_id if task and task.assignee_type == "TEAM" else None
            ),
            team_name=get(payload, "teamName") or (
                task.assignee_name if task and task.assignee_type == "TEAM" else None
            ),
            dept_id=get(payload, "deptId"),
            dept_name=get(payload, "deptName"),
            reporter_id=self.user_id or get(payload, "reporterId"),
            reporter_name=get(payload, "reporterName") or await self._user_name(),
            reported_at=reported_at,
            response_due_at=reported_at + dt.timedelta(minutes=response_minutes),
            resolve_due_at=reported_at + dt.timedelta(minutes=resolve_minutes),
            escalated=0,
            is_line_stop=1 if is_line_stop else 0,
            line_stop_at=reported_at if is_line_stop else None,
            affect_qty=num(payload.get("affectQty")) if get(payload, "affectQty") else 0,
            photos=get(payload, "photos"),
            note=get(payload, "note"),
            category_5m1e=(str(get(payload, "category5m1e") or "").upper() or None),
            workstation=get(payload, "workstation"),
            knowledge_ids=get(payload, "knowledgeIds"),
            symptom_keywords=get(payload, "symptomKeywords"),
            voice_log_id=get(payload, "voiceLogId"),
            assignee_id=get(payload, "assigneeId"),
            assignee_name=get(payload, "assigneeName"),
        )
        self.session.add(row)
        await self.session.flush()
        await self._log(row, "REPORT", None, "OPEN", get(payload, "note"))
        await self._notify_escalation(row)
        self._invalidate_home()
        return self._decorate(row)

    # ------------------------------------------------------------ 站内信推送
    async def _notify_escalation(self, row: AndonCall) -> None:
        """上报后给「升级角色」推一条站内信，并尽力走外部通道。

        站内信写 ``notification`` 表（前端顶栏角标与 ``/sh/SH-05`` 消费）；
        外部通道（企业微信 / 短信 / 邮件）交给
        :class:`NotificationDispatchService` 按 ``notification_rule`` 投递，
        未配置时降级为「只发站内信」，绝不因为通知失败挡住上报。
        收件人按 ``settings.andon_escalate_role``（默认 ``R2`` 车间主管）解析，
        排除上报人自己；解析不到人时静默跳过。
        """
        from app.models.org import Role, User, UserRole

        try:
            stmt = (
                select(User.id)
                .join(UserRole, UserRole.user_id == User.id)
                .join(Role, Role.id == UserRole.role_id)
                .where(
                    User.tenant_id == self.tenant_id,
                    User.is_deleted == 0,
                    User.status == "ACTIVE",
                    Role.code == settings.andon_escalate_role,
                    UserRole.tenant_id == self.tenant_id,
                )
            )
            targets = {int(x) for x in (await self.session.execute(stmt)).scalars().all()}
        except Exception:  # noqa: BLE001 - 通知是增强，不是主链路
            return
        targets.discard(int(self.user_id or 0))
        # 5M1E 规则匹配到的责任人优先点名：他比角色成员更该第一时间知道
        if row.assignee_id:
            targets.add(int(row.assignee_id))
            targets.discard(int(self.user_id or 0))
        if not targets:
            return
        from app.services.system_service import NotificationService

        level = "ERROR" if row.level == "L3" else "WARN"
        title = f"安灯异常：{row.title}"
        content = (
            f"{CALL_TYPES.get(row.type, row.type)} · {LEVELS.get(row.level, row.level)}"
            f"，上报人 {row.reporter_name or '未知'}"
            f"，责任人 {row.assignee_name or '待指派'}，请尽快响应。"
        )
        await NotificationService(self.session).push(
            title=title,
            content=content,
            user_ids=sorted(targets),
            category="ANDON",
            level=level,
            biz_type="andon",
            biz_id=row.id,
            link=f"/mf/MF-03?id={row.id}",
        )
        # 站内信已精确投递，这里只补外部通道（企微/短信/邮件），避免重复打扰
        try:
            from app.services.notification_dispatch_service import NotificationDispatchService

            await NotificationDispatchService(self.session).dispatch(
                "andon.created",
                title=title,
                content=content,
                link=f"/mf/MF-03?id={row.id}",
                level=level,
                category="ANDON",
                biz_type="andon",
                biz_id=row.id,
                user_ids=sorted(targets),
                extra={"安灯编号": getattr(row, "code", None), "级别": row.level},
                inbox=False,
            )
        except Exception:  # noqa: BLE001 - 外部通道是增强，失败不影响上报
            pass

    # ================================================================ 流转
    @staticmethod
    def _invalidate_home() -> None:
        """安灯状态一变，首页驾驶舱与待办必须立刻反映（缓存 TTL 20s 太长）。"""
        try:
            from app.services.home_service import clear_cache

            clear_cache()
        except Exception:  # noqa: BLE001 - 缓存清理失败不该影响主流程
            pass

    @transactional
    async def do(self, call_id: int, event: str, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.calls.require(call_id, message="安灯异常不存在")
        action = EVENT_ACTIONS.get(event)
        if action is None:
            raise AppError(ErrorCode.VALIDATION, f"不支持的操作：{event}")
        before = row.status
        next_status = transit("andon", before, event)
        now = dt.datetime.now()
        handler_name = get(payload, "handlerName") or await self._user_name()

        if event == "ACK":
            row.acked_at = now
            row.handler_id = self.user_id or get(payload, "handlerId")
            row.handler_name = handler_name
        elif event == "HANDLE":
            row.handled_at = now
            if not row.handler_id:
                row.handler_id = self.user_id or get(payload, "handlerId")
                row.handler_name = handler_name
            if get(payload, "rootCause") is not None:
                row.root_cause = get(payload, "rootCause")
        elif event == "TRANSFER":
            target = get(payload, "handlerName") or get(payload, "escalateTo")
            if not target:
                raise AppError(ErrorCode.MISSING_PARAM, "转派必须指定接收人")
            row.handler_id = get(payload, "handlerId") or row.handler_id
            row.handler_name = str(target)
            if get(payload, "level") is not None:
                row.level = self._enum(payload, "level", LEVELS, row.level)
        elif event == "RESOLVE":
            row.resolved_at = now
            row.solution = get(payload, "solution") or row.solution
            if get(payload, "rootCause") is not None:
                row.root_cause = get(payload, "rootCause")
            if get(payload, "affectQty") is not None:
                row.affect_qty = num(payload.get("affectQty"))
            row.downtime_minutes = int(
                get(payload, "downtimeMinutes")
                or self._downtime_minutes(row, now)
            )
            if int(row.is_line_stop or 0) == 1 and row.line_resume_at is None:
                row.line_resume_at = now
            if get(payload, "handlerName"):
                row.handler_name = str(get(payload, "handlerName"))
        elif event == "CLOSE":
            row.closed_at = now
            if int(row.is_line_stop or 0) == 1 and row.line_resume_at is None:
                row.line_resume_at = now
        elif event == "REOPEN":
            row.resolved_at = None
            row.closed_at = None
            row.line_resume_at = None
            if not row.handler_id:
                row.handler_id = self.user_id
                row.handler_name = handler_name
        elif event == "CANCEL":
            if not get(payload, "note"):
                raise AppError(ErrorCode.MISSING_PARAM, "取消安灯必须填写原因")
            if int(row.is_line_stop or 0) == 1 and row.line_resume_at is None:
                row.line_resume_at = now
        row.status = next_status
        await self.session.flush()
        await self._log(row, action, before, next_status, get(payload, "note"))
        self._invalidate_home()
        data = self._decorate(row)
        data["allowedEvents"] = allowed_events("andon", row.status)
        return data

    # ================================================================ 升级
    @transactional
    async def escalate(self, call_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        row = await self.calls.require(call_id, message="安灯异常不存在")
        if row.status in ("CLOSED", "CANCELLED"):
            raise AppError(ErrorCode.INVALID_STATE, "已闭环的安灯不能升级")
        if int(row.escalated or 0) == 1:
            raise AppError(ErrorCode.RULE_VIOLATION, "该安灯已经升级过")
        rule = await self._sla_of(row.type or "MATERIAL", row.level or "L1")
        target = (
            get(payload, "escalateTo")
            or (rule.escalate_role if rule else None)
            or settings.andon_escalate_role
        )
        old_level = row.level
        row.escalated = 1
        row.escalated_at = dt.datetime.now()
        row.escalate_to = str(target)
        row.level = NEXT_LEVEL.get(row.level or "L1", "L3")
        await self.session.flush()
        await self._log(
            row, "ESCALATE", row.status, row.status,
            str(get(payload, "note") or f"{LEVELS[old_level]} 超时升级至 {row.escalate_to}"),
        )
        data = self._decorate(row)
        data["escalateTo"] = row.escalate_to
        self._invalidate_home()
        return data

    @transactional
    async def escalate_scan(self) -> dict:
        """定时扫描：超过响应/解决时限且未升级的安灯自动升级。"""
        if not settings.andon_auto_escalate:
            return {"enabled": False, "escalated": 0, "items": []}
        rows = await self.calls.overdue()
        done: list[dict] = []
        for row in rows:
            try:
                data = await self.escalate(row.id, {"note": "SLA 超时自动升级"})
            except AppError:
                continue
            done.append({"id": row.id, "andonNo": row.andon_no, "level": data["level"],
                         "escalateTo": data.get("escalateTo")})
        return {"enabled": True, "escalated": len(done), "items": done}

    # ================================================================ 看板
    async def board(self) -> dict:
        now = dt.datetime.now()
        rows = list(await self.calls.open_calls(300))
        calls = [self._decorate(row, now=now) for row in rows]
        by_type: dict[str, int] = {key: 0 for key in CALL_TYPES}
        by_level: dict[str, int] = {key: 0 for key in LEVELS}
        by_dept: dict[str, dict] = {}
        for item in calls:
            by_type[item["type"]] = by_type.get(item["type"], 0) + 1
            by_level[item["level"]] = by_level.get(item["level"], 0) + 1
            key = item.get("deptName") or "未归属部门"
            bucket = by_dept.setdefault(key, {"deptName": key, "total": 0, "lineStop": 0,
                                             "overdue": 0})
            bucket["total"] += 1
            bucket["lineStop"] += 1 if item["isLineStop"] else 0
            bucket["overdue"] += 1 if item["overdue"] else 0
        cards = [
            {"key": "total", "label": "未闭环", "value": len(calls), "tone": "running"},
            {"key": "open", "label": "待响应", "value": sum(
                1 for item in calls if item["status"] == "OPEN"), "tone": "delay"},
            {"key": "handling", "label": "处理中", "value": sum(
                1 for item in calls if item["status"] in ("ACK", "HANDLING")),
                "tone": "warning"},
            {"key": "overdue", "label": "已超时", "value": sum(
                1 for item in calls if item["overdue"]), "tone": "delay"},
            {"key": "lineStop", "label": "停线中", "value": sum(
                1 for item in calls if item["isLineStop"]), "tone": "delay"},
            {"key": "resolved", "label": "待关闭", "value": sum(
                1 for item in calls if item["status"] == "RESOLVED"), "tone": "done"},
        ]
        return {
            "generatedAt": now.isoformat(timespec="seconds"),
            "cards": cards,
            "calls": calls,
            "byType": [{"key": key, "label": label, "value": by_type.get(key, 0)}
                        for key, label in CALL_TYPES.items()],
            "byLevel": [{"key": key, "label": label, "value": by_level.get(key, 0)}
                         for key, label in LEVELS.items()],
            "byDept": sorted(by_dept.values(), key=lambda item: (-item["total"], item["deptName"])),
            "avgResponseMinutes": self._avg_minutes(calls, "reportedAt", "ackedAt"),
            "recentClosed": [self._decorate(row) for row in await self._recent_closed(5)],
        }

    # ================================================================ 统计
    async def stats(self, params: Mapping[str, Any] | None = None) -> dict:
        params = params or {}
        start_day = self._day(get(params, "from")) or (dt.date.today() - dt.timedelta(days=29))
        end_day = self._day(get(params, "to")) or dt.date.today()
        if end_day < start_day:
            raise AppError(ErrorCode.DATE_RANGE, "结束日期不能早于开始日期")
        stmt = select(AndonCall).where(
            AndonCall.tenant_id == self.tenant_id,
            AndonCall.reported_at >= dt.datetime.combine(start_day, dt.time.min),
            AndonCall.reported_at <= dt.datetime.combine(end_day, dt.time.max),
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        total = len(rows)
        by_status = {key: 0 for key in STATUS_LABELS}
        by_type = {key: 0 for key in CALL_TYPES}
        by_level = {key: 0 for key in LEVELS}
        by_day: dict[str, dict] = {}
        response_minutes: list[float] = []
        resolve_minutes: list[float] = []
        for row in rows:
            by_status[row.status] = by_status.get(row.status, 0) + 1
            by_type[row.type] = by_type.get(row.type, 0) + 1
            by_level[row.level] = by_level.get(row.level, 0) + 1
            day_key = row.reported_at.date().isoformat() if row.reported_at else None
            if day_key:
                bucket = by_day.setdefault(day_key, {"date": day_key, "total": 0, "closed": 0})
                bucket["total"] += 1
                if row.status in ("CLOSED", "CANCELLED"):
                    bucket["closed"] += 1
            if row.reported_at and row.acked_at:
                response_minutes.append(
                    (row.acked_at - row.reported_at).total_seconds() / 60
                )
            if row.reported_at and row.resolved_at:
                resolve_minutes.append(
                    (row.resolved_at - row.reported_at).total_seconds() / 60
                )
        return {
            "from": start_day.isoformat(),
            "to": end_day.isoformat(),
            "total": total,
            "open": sum(by_status.get(key, 0) for key in OPEN_STATUSES),
            "escalated": sum(1 for row in rows if int(row.escalated or 0) == 1),
            "lineStop": sum(1 for row in rows if int(row.is_line_stop or 0) == 1),
            "downtimeMinutes": sum(int(row.downtime_minutes or 0) for row in rows),
            "byStatus": [{"key": key, "label": label, "value": by_status.get(key, 0)}
                          for key, label in STATUS_LABELS.items()],
            "byType": [{"key": key, "label": label, "value": by_type.get(key, 0)}
                        for key, label in CALL_TYPES.items()],
            "byLevel": [{"key": key, "label": label, "value": by_level.get(key, 0)}
                         for key, label in LEVELS.items()],
            "byDay": [by_day[key] for key in sorted(by_day)],
            "avgResponseMinutes": round(sum(response_minutes) / len(response_minutes), 1)
            if response_minutes else 0,
            "avgResolveMinutes": round(sum(resolve_minutes) / len(resolve_minutes), 1)
            if resolve_minutes else 0,
        }

    # ================================================================ SLA 规则
    async def sla_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.rules.paginate(params)
        return page_payload(
            [self._decorate_rule(row) for row in result.items],
            result.total,
            result.page,
            result.page_size,
        )

    @transactional
    async def sla_create(self, payload: Mapping[str, Any]) -> dict:
        call_type = str(get(payload, "type") or "*").strip().upper()
        if call_type not in ("*", *CALL_TYPES.keys()):
            raise AppError(ErrorCode.ENUM_INVALID, f"异常类型不合法：{call_type}",
                           detail={"allowed": ["*", *CALL_TYPES.keys()]})
        level = self._enum(payload, "level", LEVELS, "L1")
        exists = await self.rules.find_one(type=call_type, level=level)
        if exists is not None:
            raise AppError(ErrorCode.CODE_DUPLICATED, "该类型 + 级别的 SLA 规则已存在")
        row = self.rules.new(
            type=call_type,
            level=level,
            response_minutes=int(get(payload, "responseMinutes") or 30),
            resolve_minutes=int(get(payload, "resolveMinutes") or 120),
            escalate_role=get(payload, "escalateRole") or settings.andon_escalate_role,
            enabled=0 if get(payload, "enabled") is False else 1,
            status="ACTIVE",
            remark=get(payload, "note"),
        )
        self.session.add(row)
        await self.session.flush()
        return self._decorate_rule(row)

    @transactional
    async def sla_update(self, rule_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.rules.require(rule_id, message="SLA 规则不存在")
        if get(payload, "type") is not None:
            call_type = str(get(payload, "type") or "*").strip().upper()
            if call_type not in ("*", *CALL_TYPES.keys()):
                raise AppError(ErrorCode.ENUM_INVALID, f"异常类型不合法：{call_type}")
            row.type = call_type
        if get(payload, "level") is not None:
            row.level = self._enum(payload, "level", LEVELS, row.level)
        if get(payload, "responseMinutes") is not None:
            row.response_minutes = int(get(payload, "responseMinutes") or 0)
        if get(payload, "resolveMinutes") is not None:
            row.resolve_minutes = int(get(payload, "resolveMinutes") or 0)
        if get(payload, "escalateRole") is not None:
            row.escalate_role = get(payload, "escalateRole")
        if get(payload, "enabled") is not None:
            row.enabled = 1 if get(payload, "enabled") else 0
        if get(payload, "note") is not None:
            row.remark = get(payload, "note")
        await self.session.flush()
        return self._decorate_rule(row)

    @transactional
    async def sla_delete(self, rule_id: int) -> dict:
        row = await self.rules.require(rule_id, message="SLA 规则不存在")
        await self.rules.soft_delete(row)
        return {"success": True, "id": rule_id}

    # ================================================================ 内部
    async def _sla_of(self, call_type: str, level: str) -> AndonSlaRule | None:
        return await self.rules.match(call_type, level)

    async def _log(
        self, row: AndonCall, action: str, from_status: str | None, to_status: str | None,
        note: str | None = None,
    ) -> None:
        self.session.add(
            self.actions.new(
                andon_id=row.id,
                action=action,
                from_status=from_status,
                to_status=to_status,
                user_id=self.user_id,
                user_name=await self._user_name(),
                note=(str(note) if note else None),
            )
        )
        await self.session.flush()

    async def _user_name(self) -> str | None:
        if not self.user_id:
            return None
        from app.models.org import User

        stmt = select(User).where(User.id == int(self.user_id)).limit(1)
        user = (await self.session.execute(stmt)).scalars().first()
        return user.name if user is not None else None

    async def _wo(self, wo_id: int) -> WorkOrder:
        stmt = select(WorkOrder).where(
            WorkOrder.tenant_id == self.tenant_id, WorkOrder.id == int(wo_id)
        )
        row = (await self.session.execute(stmt.limit(1))).scalars().first()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "工单不存在")
        return row

    async def _task(self, task_id: int) -> WorkOrderTask:
        stmt = select(WorkOrderTask).where(
            WorkOrderTask.tenant_id == self.tenant_id, WorkOrderTask.id == int(task_id)
        )
        row = (await self.session.execute(stmt.limit(1))).scalars().first()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "工序任务不存在")
        return row

    async def _recent_closed(self, limit: int) -> Sequence[AndonCall]:
        stmt = (
            select(AndonCall)
            .where(
                AndonCall.tenant_id == self.tenant_id,
                AndonCall.status.in_(("CLOSED", "RESOLVED")),
            )
            .order_by(AndonCall.closed_at.desc(), AndonCall.resolved_at.desc(),
                      AndonCall.id.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    @staticmethod
    def _downtime_minutes(row: AndonCall, now: dt.datetime) -> int:
        start = row.line_stop_at or row.reported_at
        if not start:
            return 0
        return max(0, int((now - start).total_seconds() // 60))

    @staticmethod
    def _avg_minutes(items: Sequence[Mapping[str, Any]], start_key: str, end_key: str) -> float:
        spans: list[float] = []
        for item in items:
            start, end = item.get(start_key), item.get(end_key)
            if not start or not end:
                continue
            try:
                left = dt.datetime.fromisoformat(str(start))
                right = dt.datetime.fromisoformat(str(end))
            except ValueError:
                continue
            spans.append((right - left).total_seconds() / 60)
        return round(sum(spans) / len(spans), 1) if spans else 0.0

    def _decorate(self, row: AndonCall, *, now: dt.datetime | None = None) -> dict:
        data = serialize_row(row)
        moment = now or dt.datetime.now()
        data["typeLabel"] = CALL_TYPES.get(row.type or "", row.type)
        data["levelLabel"] = LEVELS.get(row.level or "", row.level)
        data["statusLabel"] = STATUS_LABELS.get(row.status or "", row.status)
        data["tone"] = STATUS_TONES.get(row.status or "", "neutral")
        data["escalated"] = int(row.escalated or 0) == 1
        data["isLineStop"] = int(row.is_line_stop or 0) == 1
        data["affectQty"] = float(row.affect_qty or 0)
        data["downtimeMinutes"] = int(row.downtime_minutes or 0)
        data["pendingMinutes"] = (
            int((moment - row.reported_at).total_seconds() // 60) if row.reported_at else 0
        )
        response_due = row.response_due_at
        resolve_due = row.resolve_due_at
        data["responseOverdue"] = bool(
            row.acked_at is None and response_due and response_due <= moment
        )
        data["resolveOverdue"] = bool(
            row.resolved_at is None and resolve_due and resolve_due <= moment
        )
        data["overdue"] = bool(data["responseOverdue"] or data["resolveOverdue"])
        data["allowedEvents"] = allowed_events("andon", row.status)
        # ---- 5M1E 与语音入口：报异常时自动带出的分类/责任人/知识
        category = str(row.category_5m1e or "").upper()
        data["category5m1e"] = category or None
        data["categoryLabel"] = (
            anomaly_taxonomy.CATEGORY_LABELS.get(category) if category else None
        )
        data["symptomKeywords"] = list(row.symptom_keywords or [])
        data["knowledgeIds"] = list(row.knowledge_ids or [])
        data["voiceLogId"] = row.voice_log_id
        data["assigneeId"] = row.assignee_id
        data["assigneeName"] = row.assignee_name
        data["workstation"] = row.workstation
        return data

    def _decorate_rule(self, row: AndonSlaRule) -> dict:
        data = serialize_row(row)
        data["typeLabel"] = CALL_TYPES.get(row.type or "", "全部类型")
        data["levelLabel"] = LEVELS.get(row.level or "", row.level)
        data["enabled"] = int(row.enabled or 0) == 1
        return data

    @staticmethod
    def _moment(value: Any) -> dt.datetime | None:
        if value in (None, ""):
            return None
        if isinstance(value, dt.datetime):
            return value.replace(tzinfo=None)
        try:
            return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(
                tzinfo=None
            )
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION, f"时间格式不合法：{value}") from exc

    @staticmethod
    def _day(value: Any) -> dt.date | None:
        if value in (None, ""):
            return None
        if isinstance(value, dt.datetime):
            return value.date()
        if isinstance(value, dt.date):
            return value
        try:
            return dt.date.fromisoformat(str(value)[:10])
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION, f"日期格式不合法：{value}") from exc

    @staticmethod
    def _enum(
        payload: Mapping[str, Any] | None, key: str, labels: Mapping[str, str], default: str
    ) -> str:
        value = str(get(payload, key) or default).strip().upper()
        if value not in labels:
            raise AppError(ErrorCode.ENUM_INVALID, f"取值不合法：{value}",
                           detail={"allowed": sorted(labels)})
        return value


__all__ = ["AndonService", "CALL_TYPES", "LEVELS", "STATUS_LABELS"]
