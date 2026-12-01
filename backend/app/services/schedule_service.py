"""排产甘特（MF-011~016）服务：产能日历、甘特数据、拖拽调整、规则排序、插单与 AI 建议。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.schedule import CapacityCalendar, CapacityException
from app.models.work_order import WorkOrder, WorkOrderTask
from app.repositories.schedule_repo import (
    CapacityCalendarRepo,
    CapacityExceptionRepo,
    ScheduleRunRepo,
)
from app.schemas.serializer import page_payload, serialize_row
from app.services.base import BaseService, as_id_list, get, num, required
from app.services.numbering import NumberService

settings = get_settings()

LANE_TYPES = {"DEVICE": "设备", "PROCESS": "工序", "TEAM": "班组", "WO": "工单"}
SCOPE_TYPES = {"FACTORY": "全厂", "DEPT": "部门", "DEVICE": "设备", "TEAM": "班组"}
EXCEPTION_KINDS = {
    "HOLIDAY": "放假",
    "OVERTIME": "加班",
    "DOWNTIME": "停机",
    "MAINTENANCE": "保养",
}
RULES = {
    "EDD": "最早交期优先",
    "PRIORITY": "优先级优先",
    "SPT": "最短工时优先",
    "CHANGEOVER": "最小换型",
}
MODE_LABELS = {"MANUAL": "手工调整", **RULES, "INSERT": "插单", "AI": "AI 建议"}
PRIORITY_WEIGHT = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}
TASK_STATUS_LABELS = {
    "PENDING": "待开始",
    "READY": "已派工",
    "RUNNING": "进行中",
    "PAUSED": "已暂停",
    "DONE": "已完工",
    "SKIPPED": "已跳过",
}
TASK_TONES = {
    "PENDING": "idle",
    "READY": "warning",
    "RUNNING": "running",
    "PAUSED": "delay",
    "DONE": "done",
    "SKIPPED": "neutral",
}
ACTIVE_TASK_STATUSES = ("PENDING", "READY", "RUNNING", "PAUSED")
ACTIVE_WO_STATUSES = ("PLANNED", "DISPATCHED", "RUNNING", "PAUSED")
#: 排产把每天的第一个工时槽固定从 08:00 开始（班次细化留给产能日历）
DAY_START_HOUR = 8


class ScheduleService(BaseService):
    """以「工序任务」为最小排产单位的日粒度排产引擎。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.calendars = CapacityCalendarRepo(session)
        self.exceptions = CapacityExceptionRepo(session)
        self.runs = ScheduleRunRepo(session)
        self.numbering = NumberService(session)
        self._calendar_cache: list[CapacityCalendar] | None = None
        self._capacity_cache: dict[dt.date, float] | None = None

    # ================================================================ 元数据
    async def meta(self) -> dict:
        calendars = await self._all_calendars()
        return {
            "laneBy": LANE_TYPES,
            "scopeType": SCOPE_TYPES,
            "exceptionKind": EXCEPTION_KINDS,
            "rule": RULES,
            "mode": MODE_LABELS,
            "taskStatus": TASK_STATUS_LABELS,
            "dayHours": float(settings.schedule_day_hours),
            "changeoverMinutes": int(settings.schedule_changeover_minutes),
            "capacityBlock": bool(settings.schedule_capacity_block),
            "aiRequiresConfirm": bool(settings.schedule_ai_apply_requires_confirm),
            "calendarCount": len(calendars),
            "defaultCalendar": next(
                (item.code for item in calendars if int(item.is_default or 0) == 1), None
            ),
        }

    # ================================================================ 产能日历
    async def calendar_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.calendars.paginate(params)
        items = [self._decorate_calendar(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    async def calendar_detail(self, calendar_id: int) -> dict:
        row = await self.calendars.require(calendar_id, message="产能日历不存在")
        data = self._decorate_calendar(row)
        rows = await self.exceptions.find_all(calendar_id=calendar_id, limit=200)
        data["exceptions"] = [self._decorate_exception(item) for item in rows]
        return data

    @transactional
    async def calendar_create(self, payload: Mapping[str, Any]) -> dict:
        code = str(required(payload, "code", "日历编码")).strip()
        await self._assert_calendar_code(code, None)
        row = self.calendars.new(
            code=code,
            name=str(required(payload, "name", "日历名称")).strip(),
            scope_type=self._enum(payload, "scopeType", SCOPE_TYPES, "FACTORY"),
            scope_id=get(payload, "scopeId"),
            scope_name=get(payload, "scopeName"),
            workdays=get(payload, "workdays") or [1, 2, 3, 4, 5, 6],
            shifts=get(payload, "shifts"),
            daily_hours=num(get(payload, "dailyHours")) or settings.schedule_day_hours,
            is_default=1 if get(payload, "isDefault") else 0,
            enabled=0 if get(payload, "enabled") is False else 1,
            status="ACTIVE",
            note=get(payload, "note"),
        )
        self.session.add(row)
        await self.session.flush()
        await self._reset_default(row)
        return self._decorate_calendar(row)

    @transactional
    async def calendar_update(self, calendar_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.calendars.require(calendar_id, message="产能日历不存在")
        if get(payload, "code") is not None:
            code = str(get(payload, "code") or "").strip()
            await self._assert_calendar_code(code, row.id)
            row.code = code
        if get(payload, "name") is not None:
            row.name = str(get(payload, "name") or "").strip()
        if get(payload, "scopeType") is not None:
            row.scope_type = self._enum(payload, "scopeType", SCOPE_TYPES, row.scope_type)
        for key, column in (("scopeId", "scope_id"), ("scopeName", "scope_name"),
                            ("workdays", "workdays"), ("shifts", "shifts"),
                            ("note", "note")):
            if get(payload, key) is not None:
                setattr(row, column, get(payload, key))
        if get(payload, "dailyHours") is not None:
            row.daily_hours = num(get(payload, "dailyHours"))
        if get(payload, "enabled") is not None:
            row.enabled = 1 if get(payload, "enabled") else 0
        if get(payload, "isDefault") is not None:
            row.is_default = 1 if get(payload, "isDefault") else 0
        await self.session.flush()
        await self._reset_default(row)
        self._calendar_cache = None
        return self._decorate_calendar(row)

    @transactional
    async def calendar_delete(self, calendar_id: int) -> dict:
        row = await self.calendars.require(calendar_id, message="产能日历不存在")
        items = await self.exceptions.find_all(calendar_id=calendar_id, limit=500)
        for item in items:
            await self.exceptions.soft_delete(item)
        await self.calendars.soft_delete(row)
        self._calendar_cache = None
        return {"success": True, "id": calendar_id}

    # ================================================================ 例外日
    async def exception_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.exceptions.paginate(params)
        items = [self._decorate_exception(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    @transactional
    async def exception_create(self, payload: Mapping[str, Any]) -> dict:
        kind = self._enum(payload, "kind", EXCEPTION_KINDS, "HOLIDAY")
        start_day = self._day(required(payload, "startDate", "开始日期"))
        end_day = self._day(get(payload, "endDate") or start_day)
        if end_day < start_day:
            raise AppError(ErrorCode.DATE_RANGE, "结束日期不能早于开始日期")
        calendar = await self._resolve_calendar_for_exception(payload)
        row = self.exceptions.new(
            calendar_id=calendar.id if calendar else None,
            scope_type=self._enum(payload, "scopeType", SCOPE_TYPES,
                                 calendar.scope_type if calendar else "FACTORY"),
            scope_id=get(payload, "scopeId") or (calendar.scope_id if calendar else None),
            start_date=start_day,
            end_date=end_day,
            kind=kind,
            hours=num(get(payload, "hours")) if kind == "OVERTIME" else 0,
            device_id=get(payload, "deviceId"),
            reason=get(payload, "reason"),
            note=get(payload, "note"),
        )
        self.session.add(row)
        await self.session.flush()
        return self._decorate_exception(row)

    @transactional
    async def exception_update(self, exception_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.exceptions.require(exception_id, message="产能例外不存在")
        if get(payload, "kind") is not None:
            row.kind = self._enum(payload, "kind", EXCEPTION_KINDS, row.kind)
        if get(payload, "startDate") is not None:
            row.start_date = self._day(get(payload, "startDate"))
        if get(payload, "endDate") is not None:
            row.end_date = self._day(get(payload, "endDate"))
        if row.end_date and row.start_date and row.end_date < row.start_date:
            raise AppError(ErrorCode.DATE_RANGE, "结束日期不能早于开始日期")
        for key, column in (("scopeType", "scope_type"), ("scopeId", "scope_id"),
                            ("deviceId", "device_id"), ("reason", "reason"),
                            ("note", "note")):
            if get(payload, key) is not None:
                setattr(row, column, get(payload, key))
        if get(payload, "hours") is not None:
            row.hours = num(get(payload, "hours"))
        await self.session.flush()
        return self._decorate_exception(row)

    @transactional
    async def exception_delete(self, exception_id: int) -> dict:
        row = await self.exceptions.require(exception_id, message="产能例外不存在")
        await self.exceptions.soft_delete(row)
        return {"success": True, "id": exception_id}

    # ================================================================ 产能计算
    async def capacity_of(
        self, *, scope_type: str = "FACTORY", scope_id: int | None = None,
        day: dt.date | None = None, device_id: int | None = None,
    ) -> float:
        """某天某范围可用工时（小时）。"""
        target = day or dt.date.today()
        calendar = await self._calendar_for(scope_type, scope_id)
        hours = float(calendar.daily_hours or settings.schedule_day_hours) if calendar else float(
            settings.schedule_day_hours
        )
        workdays = (calendar.workdays if calendar else None) or [1, 2, 3, 4, 5, 6, 7]
        if int(target.isoweekday()) not in {int(x) for x in workdays}:
            hours = 0.0
        rows = await self.exceptions.overlapping(target, target, device_id=device_id)
        for item in rows:
            if item.kind == "OVERTIME":
                hours += float(item.hours or 0)
            else:
                hours = 0.0
        return max(0.0, round(hours, 2))

    # ================================================================ 甘特
    async def gantt(self, params: Mapping[str, Any]) -> dict:
        start_day = self._day(get(params, "from") or dt.date.today())
        end_day = self._day(get(params, "to") or (start_day + dt.timedelta(days=6)))
        if end_day < start_day:
            raise AppError(ErrorCode.DATE_RANGE, "结束日期不能早于开始日期")
        lane_by = self._enum(params, "laneBy", LANE_TYPES, "DEVICE")
        pairs = await self._open_tasks()

        bars: list[dict] = []
        unscheduled: list[dict] = []
        lanes: dict[str, dict] = {}
        for task, wo in pairs:
            lane_key, lane_label = self._lane_of(task, wo, lane_by)
            lane = lanes.setdefault(
                lane_key,
                {"key": lane_key, "label": lane_label, "bars": 0, "hours": 0.0},
            )
            bar = self._bar(task, wo, lane_key, lane_label)
            if bar["startAt"] is None or bar["endAt"] is None:
                unscheduled.append(bar)
                continue
            if bar["endAt"] <= start_day.isoformat() or bar["startAt"] >= (
                end_day + dt.timedelta(days=1)
            ).isoformat():
                continue
            bars.append(bar)
            lane["bars"] += 1
            lane["hours"] = round(lane["hours"] + bar["hours"], 2)

        days = [
            start_day + dt.timedelta(days=offset)
            for offset in range((end_day - start_day).days + 1)
        ]
        capacity = await self._capacity_map(days, list(lanes.values()), lane_by, pairs)
        for lane in lanes.values():
            lane["capacity"] = capacity["byLane"].get(lane["key"], [])
            lane["overloaded"] = any(item["overload"] for item in lane["capacity"])
        ordered = sorted(lanes.values(), key=lambda item: (item["label"] or "", item["key"]))
        return {
            "from": start_day.isoformat(),
            "to": end_day.isoformat(),
            "laneBy": lane_by,
            "days": [day.isoformat() for day in days],
            "lanes": ordered,
            "bars": sorted(bars, key=lambda item: (item["startAt"], item["taskId"])),
            "unscheduled": unscheduled,
            "overload": [
                {"laneKey": lane["key"], "laneLabel": lane["label"], "date": item["date"],
                 "used": item["used"], "available": item["available"]}
                for lane in ordered for item in lane["capacity"] if item["overload"]
            ],
            "totals": {
                "bars": len(bars),
                "hours": round(sum(item["hours"] for item in bars), 2),
                "unscheduled": len(unscheduled),
                "days": len(days),
            },
            "runs": [serialize_row(row) for row in await self.runs.last_runs(3)],
        }

    async def load_summary(self, params: Mapping[str, Any]) -> dict:
        """产能负荷：按天汇总已排工时 / 可用工时。"""
        start_day = self._day(get(params, "from") or dt.date.today())
        end_day = self._day(get(params, "to") or (start_day + dt.timedelta(days=6)))
        if end_day < start_day:
            raise AppError(ErrorCode.DATE_RANGE, "结束日期不能早于开始日期")
        days = [
            start_day + dt.timedelta(days=offset)
            for offset in range((end_day - start_day).days + 1)
        ]
        pairs = await self._open_tasks()
        capacity = await self._capacity_map(days, [], "DEVICE", pairs)
        return {
            "from": start_day.isoformat(),
            "to": end_day.isoformat(),
            "days": capacity["days"],
            "totals": capacity["totals"],
            "overload": capacity["overload"],
        }

    # ================================================================ 拖拽调整
    @transactional
    async def drag_update(self, task_id: int, payload: Mapping[str, Any]) -> dict:
        task = await self._task(task_id)
        wo = await self._wo(task.wo_id)
        if task.status not in ACTIVE_TASK_STATUSES:
            raise AppError(ErrorCode.INVALID_STATE, f"{TASK_STATUS_LABELS.get(task.status, task.status)}"
                                                    "的任务不再参与排产")
        before = {"startAt": self._iso(task.plan_start_at), "endAt": self._iso(task.plan_end_at),
                  "deviceId": task.device_id}
        start_at = self._moment(get(payload, "planStartAt"))
        end_at = self._moment(get(payload, "planEndAt"))
        if start_at and end_at and end_at <= start_at:
            raise AppError(ErrorCode.VALIDATION, "结束时间必须晚于开始时间")
        if start_at:
            task.plan_start_at = start_at
        if end_at:
            task.plan_end_at = end_at
        if get(payload, "deviceId") is not None:
            task.device_id = get(payload, "deviceId") or None
        await self.session.flush()
        after = {"startAt": self._iso(task.plan_start_at), "endAt": self._iso(task.plan_end_at),
                 "deviceId": task.device_id}
        run = await self._log_run(
            mode="MANUAL", rule="MANUAL", affected=1,
            before=[{"taskId": task.id, **before}], after=[{"taskId": task.id, **after}],
            note=str(get(payload, "note") or "") or None,
        )
        return {"bar": self._bar(task, wo, *self._lane_of(task, wo, "DEVICE")),
                "run": serialize_row(run), "changeoverMinutes": int(
                    settings.schedule_changeover_minutes)}

    # ================================================================ 规则排序 / 应用
    async def auto_order(self, params: Mapping[str, Any]) -> dict:
        rule = self._enum(params, "rule", RULES, "EDD")
        wo_ids = as_id_list(get(params, "woIds"))
        start_day = self._day(get(params, "from") or dt.date.today())
        pairs = await self._open_tasks(wo_ids=wo_ids)
        ordered = self._sort_tasks(pairs, rule)
        plan, overflow = await self._pack(ordered, start_day)
        return {
            "rule": rule,
            "ruleLabel": RULES[rule],
            "from": start_day.isoformat(),
            "assignments": plan,
            "ordered": [item["taskId"] for item in plan],
            "overflow": overflow,
            "affected": len(plan),
            "apply": False,
            "preview": True,
            "reasons": [item["reason"] for item in plan],
        }

    @transactional
    async def apply_plan(self, payload: Mapping[str, Any]) -> dict:
        items = payload.get("assignments") or []
        if not isinstance(items, list) or not items:
            raise AppError(ErrorCode.MISSING_PARAM, "缺少排产结果（assignments）")
        rule = self._enum(payload, "rule", RULES, "EDD") if get(payload, "rule") else "MANUAL"
        before: list[dict] = []
        after: list[dict] = []
        for item in items:
            task_id = get(item, "taskId")
            if not task_id:
                continue
            task = await self._task(int(task_id))
            before.append({"taskId": task.id, "startAt": self._iso(task.plan_start_at),
                           "endAt": self._iso(task.plan_end_at), "deviceId": task.device_id})
            start_at = self._moment(get(item, "planStartAt"))
            end_at = self._moment(get(item, "planEndAt"))
            if start_at:
                task.plan_start_at = start_at
            if end_at:
                task.plan_end_at = end_at
            if get(item, "deviceId") is not None:
                task.device_id = get(item, "deviceId") or None
            after.append({"taskId": task.id, "startAt": self._iso(task.plan_start_at),
                          "endAt": self._iso(task.plan_end_at), "deviceId": task.device_id})
        await self._resync_work_orders({item["taskId"]: item for item in after})
        run = await self._log_run(
            mode="AI" if get(payload, "aiConfirmed") else rule,
            rule=rule, affected=len(after), before=before, after=after,
            note=get(payload, "note"),
        )
        return {"affected": len(after), "run": serialize_row(run), "assignments": after}

    @transactional
    async def insert_urgent(self, payload: Mapping[str, Any]) -> dict:
        wo_id = int(required(payload, "woId", "工单"))
        apply_now = bool(get(payload, "apply"))
        target = await self._wo(wo_id)
        pairs = [item for item in await self._open_tasks() if item[0].wo_id != wo_id]
        urgent = [item for item in await self._open_tasks(wo_ids=[wo_id])]
        if not urgent:
            raise AppError(ErrorCode.RULE_VIOLATION, "该工单没有可排产的工序任务")
        priority_order = sorted(urgent, key=lambda item: item[0].seq or 0)
        plan, overflow = await self._pack(
            priority_order + self._sort_tasks(pairs, "EDD"), dt.date.today()
        )
        urgent_ids = {item[0].id for item in urgent}
        conflicts = []
        for item in plan:
            if item["taskId"] in urgent_ids or not item.get("shifted"):
                continue
            conflicts.append({
                "taskId": item["taskId"], "woNo": item.get("woNo"),
                "processName": item.get("processName"),
                "from": item.get("originalStartAt"), "to": item.get("planStartAt"),
                "minutes": item.get("shiftMinutes", 0),
            })
        result = {
            "woId": wo_id,
            "woNo": target.wo_no,
            "urgent": [item for item in plan if item["taskId"] in urgent_ids],
            "conflicts": conflicts[:50],
            "conflictCount": len(conflicts),
            "overflow": overflow,
            "apply": apply_now,
            "suggestion": "紧急工单已前置，其余工单按最早交期顺延" if not overflow else
            "紧急工单已前置，但仍有任务超出计划期，请加班或增加设备",
        }
        if apply_now:
            applied = await self.apply_plan({"assignments": plan, "rule": "EDD",
                                             "note": f"插单 {target.wo_no}"})
            result["applied"] = applied["affected"]
            result["run"] = applied["run"]
        return result

    async def ai_suggest(self, params: Mapping[str, Any]) -> dict:
        wo_ids = as_id_list(get(params, "woIds"))
        start_day = self._day(get(params, "from") or dt.date.today())
        pairs = await self._open_tasks(wo_ids=wo_ids)
        if not pairs:
            return {"from": start_day.isoformat(), "suggestions": [], "affected": 0,
                    "requiresConfirm": bool(settings.schedule_ai_apply_requires_confirm),
                    "summary": "没有待排产任务"}
        scored: list[dict] = []
        now = dt.datetime.now()
        for task, wo in pairs:
            hours = self._hours_of(task)
            due = wo.plan_end_at
            risk = 0.0
            if due is not None:
                slack = (due - now).total_seconds() / 3600
                risk = 1.0 if slack <= 0 else max(0.0, min(1.0, 1 - slack / 72))
            priority = PRIORITY_WEIGHT.get(str(wo.priority or "NORMAL"), 2)
            priority_score = 1.0 - priority / 3
            kitting = 1.0 if wo.status in ("DISPATCHED", "RUNNING") else 0.6
            changeover = 0.2 if task.device_id else 0.6
            score = round(
                risk * 0.5 + priority_score * 0.2 + kitting * 0.2 + (1 - changeover) * 0.1, 4
            )
            reasons: list[str] = []
            if risk >= 0.9:
                reasons.append("交期已超期或 24h 内到期")
            elif risk > 0.4:
                reasons.append("交期临近")
            if priority <= 1:
                reasons.append(f"优先级 {wo.priority}")
            if task.device_id:
                reasons.append("已绑定设备，换型成本低")
            else:
                reasons.append("未绑定设备，建议先分配设备")
            scored.append({
                "taskId": task.id,
                "woId": task.wo_id,
                "woNo": wo.wo_no,
                "processName": task.process_name_snapshot,
                "planQty": float(task.plan_qty or 0),
                "hours": hours,
                "deviceId": task.device_id,
                "score": score,
                "risk": round(risk, 4),
                "reasons": reasons or ["常规排产"],
            })
        scored.sort(key=lambda item: (-item["score"], item["taskId"]))
        ordered = [
            next(item for item in pairs if item[0].id == entry["taskId"]) for entry in scored
        ]
        plan, overflow = await self._pack(ordered, start_day)
        return {
            "from": start_day.isoformat(),
            "suggestions": scored,
            "assignments": plan,
            "overflow": overflow,
            "affected": len(scored),
            "confidence": round(sum(item["score"] for item in scored) / len(scored), 4),
            "requiresConfirm": bool(settings.schedule_ai_apply_requires_confirm),
            "summary": f"建议先排 {scored[0]['woNo']}（评分 {scored[0]['score']}）",
        }

    async def run_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.runs.paginate(params)
        items = []
        for row in result.items:
            data = serialize_row(row)
            data["modeLabel"] = MODE_LABELS.get(row.mode or "", row.mode)
            data["ruleLabel"] = RULES.get(row.rule or "", row.rule)
            data["apply"] = int(row.apply or 0) == 1
            items.append(data)
        return page_payload(items, result.total, result.page, result.page_size)

    # ================================================================ 内部：数据
    async def _open_tasks(self, wo_ids: Sequence[int] | None = None) -> list[tuple]:
        stmt = (
            select(WorkOrderTask, WorkOrder)
            .join(WorkOrder, WorkOrder.id == WorkOrderTask.wo_id)
            .where(
                WorkOrderTask.tenant_id == self.tenant_id,
                WorkOrderTask.status.in_(ACTIVE_TASK_STATUSES),
                WorkOrder.tenant_id == self.tenant_id,
                WorkOrder.status.in_(ACTIVE_WO_STATUSES),
            )
            .order_by(WorkOrder.plan_end_at.asc(), WorkOrder.id.asc(),
                      WorkOrderTask.seq.asc(), WorkOrderTask.id.asc())
        )
        if wo_ids:
            stmt = stmt.where(WorkOrderTask.wo_id.in_([int(x) for x in wo_ids]))
        rows = (await self.session.execute(stmt.limit(500))).all()
        return [(row[0], row[1]) for row in rows]

    async def _task(self, task_id: int) -> WorkOrderTask:
        stmt = select(WorkOrderTask).where(
            WorkOrderTask.tenant_id == self.tenant_id, WorkOrderTask.id == int(task_id)
        )
        row = (await self.session.execute(stmt.limit(1))).scalars().first()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "工序任务不存在")
        return row

    async def _wo(self, wo_id: int) -> WorkOrder:
        stmt = select(WorkOrder).where(
            WorkOrder.tenant_id == self.tenant_id, WorkOrder.id == int(wo_id)
        )
        row = (await self.session.execute(stmt.limit(1))).scalars().first()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, "工单不存在")
        return row

    async def _resync_work_orders(self, tasks: Mapping[int, dict]) -> None:
        """任务排产变化后回写工单计划区间（取任务最早开始/最晚结束）。"""
        task_rows: list[WorkOrderTask] = []
        for task_id in tasks:
            task_rows.append(await self._task(int(task_id)))
        wo_ids = {int(task.wo_id) for task in task_rows}
        for wo_id in wo_ids:
            stmt = select(WorkOrderTask).where(
                WorkOrderTask.tenant_id == self.tenant_id, WorkOrderTask.wo_id == wo_id
            )
            siblings = list((await self.session.execute(stmt)).scalars().all())
            starts = [task.plan_start_at for task in siblings if task.plan_start_at]
            ends = [task.plan_end_at for task in siblings if task.plan_end_at]
            wo = await self._wo(wo_id)
            if starts:
                wo.plan_start_at = min(starts)
            if ends:
                wo.plan_end_at = max(ends)
        await self.session.flush()

    # ================================================================ 内部：排序与装箱
    def _sort_tasks(self, pairs: Iterable[tuple], rule: str) -> list[tuple]:
        items = list(pairs)
        if rule == "PRIORITY":
            return sorted(
                items,
                key=lambda item: (
                    PRIORITY_WEIGHT.get(str(item[1].priority or "NORMAL"), 2),
                    item[1].plan_end_at or dt.datetime.max,
                    item[0].seq or 0,
                ),
            )
        if rule == "SPT":
            return sorted(items, key=lambda item: (self._hours_of(item[0]), item[0].id))
        if rule == "CHANGEOVER":
            return sorted(
                items,
                key=lambda item: (
                    -1 if item[0].device_id else 0,
                    item[0].device_id or 0,
                    item[0].process_id or 0,
                    item[1].plan_end_at or dt.datetime.max,
                ),
            )
        return sorted(
            items,
            key=lambda item: (
                item[1].plan_end_at or dt.datetime.max,
                PRIORITY_WEIGHT.get(str(item[1].priority or "NORMAL"), 2),
                item[0].seq or 0,
                item[0].id,
            ),
        )

    async def _pack(self, pairs: Sequence[tuple], start_day: dt.date) -> tuple[list[dict], list[dict]]:
        """按泳道顺序装箱：每个泳道从当天 08:00 起顺序占用工时。

        2026-02 补充：装箱遵守产能日历（休息日/放假跳过、加班按加班工时放宽），
        超过 90 天窗口仍排不下的任务进入 ``overflow`` 而不是无限顺延。
        """
        lane_free: dict[str, dt.datetime] = {}
        plan: list[dict] = []
        overflow: list[dict] = []
        window_end = start_day + dt.timedelta(days=90)
        for order, (task, wo) in enumerate(pairs, start=1):
            lane_key, lane_label = self._lane_of(task, wo, "DEVICE")
            hours = self._hours_of(task)
            cursor = lane_free.get(lane_key)
            if cursor is None:
                cursor = dt.datetime.combine(start_day, dt.time(hour=DAY_START_HOUR))
            placed = False
            for _ in range(200):
                day = cursor.date()
                slot_start = dt.datetime.combine(day, dt.time(hour=DAY_START_HOUR))
                if cursor < slot_start:
                    cursor = slot_start
                capacity = await self._pack_capacity(day)
                if capacity > 0 and cursor + dt.timedelta(hours=hours) <= slot_start + dt.timedelta(
                    hours=capacity
                ):
                    placed = True
                    break
                cursor = dt.datetime.combine(
                    day + dt.timedelta(days=1), dt.time(hour=DAY_START_HOUR)
                )
            if not placed or cursor.date() > window_end:
                overflow.append({"taskId": task.id, "woNo": wo.wo_no,
                                 "reason": "90 天排产窗口内产能不足"})
                continue
            end = cursor + dt.timedelta(hours=hours)
            original = task.plan_start_at
            shifted_minutes = 0
            if original:
                shifted_minutes = int((cursor - original).total_seconds() // 60)
            plan.append({
                "order": order,
                "taskId": task.id,
                "woId": task.wo_id,
                "woNo": wo.wo_no,
                "processName": task.process_name_snapshot,
                "laneKey": lane_key,
                "laneLabel": lane_label,
                "deviceId": task.device_id,
                "planQty": float(task.plan_qty or 0),
                "hours": hours,
                "planStartAt": cursor.isoformat(timespec="minutes"),
                "planEndAt": end.isoformat(timespec="minutes"),
                "originalStartAt": self._iso(original),
                "shifted": bool(original and shifted_minutes != 0),
                "shiftMinutes": shifted_minutes,
                "reason": self._reason_of(wo, task, order),
            })
            lane_free[lane_key] = end
        return plan, overflow

    async def _pack_capacity(self, day: dt.date) -> float:
        """装箱用日产能（带进程内缓存，避免同一请求重复查日历）。"""
        if self._capacity_cache is None:
            self._capacity_cache = {}
        if day not in self._capacity_cache:
            self._capacity_cache[day] = await self.capacity_of(day=day)
        return self._capacity_cache[day]

    def _reason_of(self, wo: WorkOrder, task: WorkOrderTask, order: int) -> str:
        bits = [f"第 {order} 位"]
        if wo.plan_end_at:
            bits.append(f"交期 {wo.plan_end_at:%m-%d}")
        if wo.priority in ("URGENT", "HIGH"):
            bits.append(f"优先级 {wo.priority}")
        if task.device_id:
            bits.append("已绑定设备")
        return " · ".join(bits)

    def _hours_of(self, task: WorkOrderTask) -> float:
        if task.plan_start_at and task.plan_end_at:
            span = (task.plan_end_at - task.plan_start_at).total_seconds() / 3600
            if span > 0:
                return round(span, 2)
        minutes = Decimal(str(getattr(task, "standard_minutes", 0) or 0))
        qty = Decimal(str(task.plan_qty or 0))
        if minutes > 0 and qty > 0:
            return round(float(qty * minutes / 60), 2)
        return round(float(settings.schedule_day_hours) / 2, 2)

    def _lane_of(self, task: WorkOrderTask, wo: WorkOrder, lane_by: str) -> tuple[str, str]:
        if lane_by == "PROCESS":
            return (f"P{task.process_id}",
                    task.process_name_snapshot or f"工序 {task.process_id}")
        if lane_by == "TEAM":
            if task.assignee_type == "TEAM" and task.assignee_id:
                return f"T{task.assignee_id}", task.assignee_name or f"班组 {task.assignee_id}"
            return "T0", "未分班组"
        if lane_by == "WO":
            return f"W{wo.id}", wo.wo_no
        if task.device_id:
            return f"D{task.device_id}", f"设备 {task.device_id}"
        return "D0", "未分配设备"

    # ================================================================ 内部：产能
    async def _capacity_map(
        self, days: Sequence[dt.date], lanes: Sequence[dict], lane_by: str, pairs: Sequence[tuple]
    ) -> dict:
        day_available = {day: await self.capacity_of(day=day) for day in days}
        used: dict[str, dict[dt.date, float]] = {}
        for task, wo in pairs:
            lane_key, _ = self._lane_of(task, wo, lane_by)
            if task.plan_start_at is None or task.plan_end_at is None:
                continue
            hours = self._hours_of(task)
            day = task.plan_start_at.date()
            if day not in day_available:
                continue
            used.setdefault(lane_key, {})
            used[lane_key][day] = round(used[lane_key].get(day, 0.0) + hours, 2)
        by_lane: dict[str, list[dict]] = {}
        for lane in lanes:
            series: list[dict] = []
            for day in days:
                available = day_available[day]
                hours = used.get(lane["key"], {}).get(day, 0.0)
                series.append({
                    "date": day.isoformat(),
                    "available": available,
                    "used": hours,
                    "rate": round(hours / available, 4) if available else (1.0 if hours else 0.0),
                    "overload": bool(available and hours > available),
                })
            by_lane[lane["key"]] = series
        totals = {
            "available": round(sum(day_available.values()), 2),
            "used": round(sum(sum(v.values()) for v in used.values()), 2),
        }
        totals["rate"] = round(totals["used"] / totals["available"], 4) if totals["available"] else 0.0
        overload = [
            {"date": item["date"], "available": item["available"], "used": item["used"]}
            for item in ({"date": day.isoformat(), "available": day_available[day],
                          "used": round(sum(v.get(day, 0.0) for v in used.values()), 2)}
                         for day in days)
            if item["available"] and item["used"] > item["available"]
        ]
        return {
            "byLane": by_lane,
            "days": [{"date": day.isoformat(), "available": day_available[day]}
                     for day in days],
            "totals": totals,
            "overload": overload,
        }

    async def _all_calendars(self) -> list[CapacityCalendar]:
        if self._calendar_cache is None:
            stmt = select(CapacityCalendar).where(
                CapacityCalendar.tenant_id == self.tenant_id,
                CapacityCalendar.enabled == 1,
            ).order_by(CapacityCalendar.is_default.desc(), CapacityCalendar.id.asc())
            self._calendar_cache = list((await self.session.execute(stmt)).scalars().all())
        return self._calendar_cache

    async def _calendar_for(
        self, scope_type: str, scope_id: int | None
    ) -> CapacityCalendar | None:
        rows = await self._all_calendars()
        if not rows:
            return None
        for row in rows:
            if row.scope_type == scope_type and scope_id and row.scope_id and int(
                row.scope_id
            ) == int(scope_id):
                return row
        for row in rows:
            if row.scope_type == scope_type and not row.scope_id:
                return row
        return rows[0]

    async def _resolve_calendar_for_exception(
        self, payload: Mapping[str, Any]
    ) -> CapacityCalendar | None:
        calendar_id = get(payload, "calendarId")
        if calendar_id:
            return await self.calendars.require(int(calendar_id), message="产能日历不存在")
        return await self._calendar_for(
            self._enum(payload, "scopeType", SCOPE_TYPES, "FACTORY"), get(payload, "scopeId")
        )

    # ================================================================ 内部：杂项
    async def _log_run(
        self, *, mode: str, rule: str, affected: int, before: list[dict], after: list[dict],
        note: str | None = None,
    ):
        run_no = await self.numbering.generate("schedule_run")
        overload = 0
        if after:
            capacity = await self.capacity_of(day=dt.date.today())
            total = sum(
                self._hours_between(item.get("startAt"), item.get("endAt")) for item in after
            )
            overload = 1 if capacity and total > capacity else 0
        row = self.runs.new(
            run_no=run_no, mode=mode, rule=rule, apply=1, affected_count=affected,
            overload_count=overload, before=before, after=after,
            suggestions=None, operator_id=self.user_id,
            operator_name=await self._operator_name(), note=note,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    @staticmethod
    def _hours_between(start: Any, end: Any) -> float:
        if not start or not end:
            return 0.0
        try:
            left = dt.datetime.fromisoformat(str(start))
            right = dt.datetime.fromisoformat(str(end))
        except ValueError:
            return 0.0
        return max(0.0, (right - left).total_seconds() / 3600)

    async def _operator_name(self) -> str | None:
        if not self.user_id:
            return None
        from app.models.org import User

        stmt = select(User).where(User.id == int(self.user_id)).limit(1)
        user = (await self.session.execute(stmt)).scalars().first()
        return user.name if user is not None else None

    async def _assert_calendar_code(self, code: str, exclude_id: int | None) -> None:
        if not code:
            raise AppError(ErrorCode.MISSING_PARAM, "日历编码不能为空")
        stmt = select(CapacityCalendar).where(
            CapacityCalendar.tenant_id == self.tenant_id, CapacityCalendar.code == code
        )
        row = (await self.session.execute(stmt.limit(1))).scalars().first()
        if row is not None and (exclude_id is None or int(row.id) != int(exclude_id)):
            raise AppError(ErrorCode.CODE_DUPLICATED, f"日历编码已存在：{code}")

    async def _reset_default(self, row: CapacityCalendar) -> None:
        if int(row.is_default or 0) != 1:
            return
        stmt = select(CapacityCalendar).where(
            CapacityCalendar.tenant_id == self.tenant_id,
            CapacityCalendar.id != row.id,
        )
        for other in (await self.session.execute(stmt)).scalars().all():
            if int(other.is_default or 0) == 1:
                other.is_default = 0
        self._calendar_cache = None
        await self.session.flush()

    def _decorate_calendar(self, row: CapacityCalendar) -> dict:
        data = serialize_row(row)
        data["scopeTypeLabel"] = SCOPE_TYPES.get(row.scope_type or "", row.scope_type)
        workdays = row.workdays or [1, 2, 3, 4, 5, 6]
        data["workdayText"] = "、".join(
            ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][int(day) - 1]
            for day in sorted({int(x) for x in workdays}) if 1 <= int(day) <= 7
        )
        data["dailyHours"] = float(row.daily_hours or 0)
        data["isDefault"] = int(row.is_default or 0) == 1
        data["enabled"] = int(row.enabled or 0) == 1
        return data

    def _decorate_exception(self, row: CapacityException) -> dict:
        data = serialize_row(row)
        data["kindLabel"] = EXCEPTION_KINDS.get(row.kind or "", row.kind)
        data["hours"] = float(row.hours or 0)
        data["dayCount"] = (
            (row.end_date - row.start_date).days + 1
            if row.start_date and row.end_date else 0
        )
        return data

    def _bar(self, task: WorkOrderTask, wo: WorkOrder, lane_key: str, lane_label: str) -> dict:
        start_at = task.plan_start_at
        end_at = task.plan_end_at
        return {
            "taskId": task.id,
            "woId": task.wo_id,
            "woNo": wo.wo_no,
            "productName": wo.product_name,
            "processName": task.process_name_snapshot,
            "processId": task.process_id,
            "seq": task.seq,
            "planQty": float(task.plan_qty or 0),
            "goodQty": float(task.good_qty or 0),
            "status": task.status,
            "statusLabel": TASK_STATUS_LABELS.get(task.status or "", task.status),
            "tone": TASK_TONES.get(task.status or "", "neutral"),
            "laneKey": lane_key,
            "laneLabel": lane_label,
            "deviceId": task.device_id,
            "startAt": self._iso(start_at),
            "endAt": self._iso(end_at),
            "hours": self._hours_of(task),
            "priority": wo.priority,
            "dueAt": self._iso(wo.plan_end_at),
            "delayed": int(wo.is_delayed or 0) == 1,
        }

    @staticmethod
    def _iso(value: dt.datetime | None) -> str | None:
        return value.isoformat(timespec="minutes") if value else None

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
    def _day(value: Any) -> dt.date:
        if value in (None, ""):
            return dt.date.today()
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
