"""工序任务服务：派工、改派、领取、开工、完工、跳过。"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping, Sequence

from app.core.constants import label
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import Device, Employee, Process
from app.models.org import Team
from app.models.work_order import DispatchRecord, WorkOrder, WorkOrderTask
from app.repositories.master_repo import EmployeeRepo, ProcessRepo
from app.repositories.system_repo import TeamRepo
from app.repositories.production_repo import DispatchRecordRepo, ReportRepo, TaskRepo, WorkOrderRepo
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService, dec, get, q2, required
from app.services.master_service import rows_by_id
from app.services.state_machines import allowed_events, transit

TASK_TYPE_LABELS = {
    "NORMAL": "普通",
    "REWORK": "返工",
    "OUTSOURCE_RETURN": "委外回厂",
}

DISPATCH_ACTION_LABELS = {
    "DISPATCH": "派工",
    "REASSIGN": "改派",
    "CLAIM": "领取",
    "RELEASE": "释放",
    "SKIP": "跳过",
}


class TaskService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.tasks = TaskRepo(session)
        self.orders = WorkOrderRepo(session)
        self.reports = ReportRepo(session)
        self.records = DispatchRecordRepo(session)
        self.employees = EmployeeRepo(session)
        self.teams = TeamRepo(session)
        self.processes = ProcessRepo(session)

    # ------------------------------------------------------------------ 查询
    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """任务列表：补工单/产品/工序/状态标签与剩余可派数量（一次批量查询）。"""
        result = await self.tasks.paginate(params, scope=self.data_scope())
        items = serialize_list(result.items)
        await self._decorate_rows(items)
        return page_payload(items, result.total, result.page, result.page_size)

    async def _decorate_rows(self, items: list[dict]) -> None:
        orders = await rows_by_id(
            self.session, self.tenant_id, WorkOrder, [item.get("woId") for item in items]
        )
        processes = await rows_by_id(
            self.session, self.tenant_id, Process, [item.get("processId") for item in items]
        )
        for item in items:
            wo = orders.get(item.get("woId"))
            process = processes.get(item.get("processId"))
            status = str(item.get("status") or "")
            events = set(allowed_events("task", status))
            plan = dec(item.get("planQty"))
            good = dec(item.get("goodQty"))
            dispatched = dec(item.get("dispatchedQty"))
            item["woNo"] = wo.wo_no if wo else None
            item["productId"] = wo.product_id if wo else None
            item["productCode"] = wo.product_code if wo else None
            item["productName"] = wo.product_name if wo else None
            item["unitName"] = wo.unit_name if wo else None
            item["woStatus"] = wo.status if wo else None
            item["processName"] = item.get("processNameSnapshot") or (
                process.name if process else None
            )
            item["statusLabel"] = label("task", status) or status
            item["taskTypeLabel"] = TASK_TYPE_LABELS.get(
                str(item.get("taskType")), item.get("taskType")
            )
            item["remainingQty"] = float(plan - good)
            item["dispatchableQty"] = float(max(dec(0), plan - dispatched))
            item["allowedEvents"] = sorted(events)
            item["canDispatch"] = "DISPATCH" in events
            item["canStart"] = "START" in events
            item["canFinish"] = "FINISH" in events

    async def detail(self, task_id: int) -> dict:
        task = await self.tasks.require(task_id, message="任务不存在")
        data = serialize_row(task)
        # 与列表复用同一套派生字段（工序名、状态标签、可派/可开/可完工等）
        await self._decorate_rows([data])
        wo = await self.orders.get_by_id(task.wo_id)
        data["workOrder"] = {
            "id": wo.id,
            "woNo": wo.wo_no,
            "productName": wo.product_name,
            "planQty": float(dec(wo.plan_qty)),
            "status": wo.status,
            "statusLabel": label("work_order", wo.status) or wo.status,
            "priority": wo.priority,
        } if wo else None
        data["dispatchRecords"] = await self._decorate_records(
            await self.records.by_task(task_id)
        )
        return data

    async def _decorate_records(self, records: Sequence[DispatchRecord]) -> list[dict]:
        """派工记录补动作中文名与指派对象名称（三条批量查询，避免 N+1）。"""
        rows = serialize_list(list(records))
        ids: dict[str, set[int]] = {"EMPLOYEE": set(), "TEAM": set(), "DEVICE": set()}
        for row in rows:
            for prefix in ("from", "to"):
                kind = row.get(f"{prefix}Type")
                ident = row.get(f"{prefix}Id")
                if kind in ids and ident:
                    ids[kind].add(int(ident))
        buckets: dict[str, dict[int, Any]] = {
            "EMPLOYEE": await rows_by_id(self.session, self.tenant_id, Employee, ids["EMPLOYEE"]),
            "TEAM": await rows_by_id(self.session, self.tenant_id, Team, ids["TEAM"]),
            "DEVICE": await rows_by_id(self.session, self.tenant_id, Device, ids["DEVICE"]),
        }
        for row in rows:
            action = row.get("action") or ""
            row["actionLabel"] = DISPATCH_ACTION_LABELS.get(action, action)
            for prefix in ("from", "to"):
                kind = row.get(f"{prefix}Type")
                ident = row.get(f"{prefix}Id")
                target = buckets.get(kind, {}).get(int(ident)) if kind and ident else None
                row[f"{prefix}Name"] = getattr(target, "name", None) if target else None
        return rows

    async def mine(self, params: Mapping[str, Any]) -> dict:
        rows = await self.tasks.list_mine(self.employee_id, self.user_id)
        status = get(params, "status")
        if status:
            rows = [row for row in rows if row.status == status]
        items = serialize_list(rows)
        # 工人端卡片要显示「工单号 / 产品 / 工序 / 剩余量」，与列表页同一套派生字段
        await self._decorate_rows(items)
        return page_payload(
            items, len(items), int(get(params, "page", 1) or 1), len(items) or 1
        )

    async def available(self, params: Mapping[str, Any]) -> dict:
        """可领取任务：已就绪、未派工，且状态机允许 CLAIM。

        `PENDING`（还没排到下道工序）虽然也没派人，但列出来只会让工人点了报错，
        因此只取 `READY`，再按状态机的 CLAIM 事件兜底过滤。
        """
        stmt = self.tasks.query().where(
            WorkOrderTask.status == "READY",
            WorkOrderTask.assignee_id.is_(None),
            WorkOrderTask.claimed_by.is_(None),
        )
        rows = list((await self.session.execute(stmt.order_by(WorkOrderTask.id.asc()))).scalars().all())
        process_id = get(params, "processId")
        if process_id:
            rows = [row for row in rows if row.process_id == int(process_id)]
        items = serialize_list(
            [row for row in rows if "CLAIM" in set(allowed_events("task", row.status))]
        )
        # 移动端卡片要「工序 / 产品 / 还剩多少」，和列表页复用同一套派生字段。
        await self._decorate_rows(items)
        return page_payload(items, len(items), 1, max(len(items), 1))

    async def dispatch_records(self, task_id: int) -> list[dict]:
        await self.tasks.require(task_id, message="任务不存在")
        return await self._decorate_records(await self.records.by_task(task_id))

    # ------------------------------------------------------------------ 派工
    def _record(
        self,
        task: WorkOrderTask,
        action: str,
        *,
        to_type: str | None = None,
        to_id: int | None = None,
        qty: Any = None,
        reason: str | None = None,
    ) -> None:
        self.session.add(
            DispatchRecord(
                tenant_id=self.tenant_id,
                task_id=task.id,
                wo_id=task.wo_id,
                action=action,
                from_type=task.assignee_type,
                from_id=task.assignee_id,
                to_type=to_type,
                to_id=to_id,
                qty=dec(qty),
                reason=reason,
                operator_id=self.user_id,
            )
        )

    async def _resolve_assignee(self, assignee_type: str, assignee_id: int) -> str:
        if assignee_type == "EMPLOYEE":
            employee = await self.employees.require(assignee_id, message="员工不存在")
            return employee.name
        if assignee_type == "TEAM":
            team = await self.teams.require(assignee_id, message="班组不存在")
            return team.name
        if assignee_type == "DEVICE":
            from app.repositories.master_repo import DeviceRepo

            device = await DeviceRepo(self.session).require(assignee_id, message="设备不存在")
            return device.name
        raise AppError(ErrorCode.VALIDATION, f"不支持的指派对象类型：{assignee_type}")

    async def _sync_wo_dispatched(self, wo_id: int) -> None:
        """任务被指派后，把工单从「已排产」推进到「已派工」（失败不影响派工本身）。"""
        from app.services.work_order_service import WorkOrderService

        try:
            await WorkOrderService(self.session).maybe_mark_dispatched(wo_id)
        except AppError:
            return

    @transactional
    async def dispatch(self, task_id: int, payload: Mapping[str, Any]) -> dict:
        task = await self.tasks.require(task_id, message="任务不存在", for_update=True)
        assignee_type = str(get(payload, "assigneeType", "EMPLOYEE"))
        assignee_id = int(required(payload, "assigneeId", "指派对象"))
        name = await self._resolve_assignee(assignee_type, assignee_id)
        qty = dec(get(payload, "qty", 0)) or dec(task.plan_qty)
        remaining = dec(task.plan_qty) - dec(task.dispatched_qty)
        if qty > remaining:
            raise AppError(
                ErrorCode.QTY_RULE,
                "派工数量不能超过剩余可派工数量",
                detail={"dispatchable": float(remaining)},
            )
        new_status = transit("task", task.status, "DISPATCH")
        task.status = new_status
        task.assignee_type = assignee_type
        task.assignee_id = assignee_id
        task.assignee_name = name
        task.assigned_at = dt.datetime.now()
        task.dispatched_qty = q2(dec(task.dispatched_qty) + qty)
        if assignee_type == "DEVICE":
            task.device_id = assignee_id
        if get(payload, "planStartAt"):
            task.plan_start_at = get(payload, "planStartAt")
        if get(payload, "planEndAt"):
            task.plan_end_at = get(payload, "planEndAt")
        self._record(task, "DISPATCH", to_type=assignee_type, to_id=assignee_id, qty=qty)
        await self.session.flush()
        await self._sync_wo_dispatched(task.wo_id)
        return serialize_row(task)

    @transactional
    async def reassign(self, task_id: int, payload: Mapping[str, Any]) -> dict:
        task = await self.tasks.require(task_id, message="任务不存在", for_update=True)
        reason = get(payload, "reason")
        if not reason:
            raise AppError(ErrorCode.MISSING_PARAM, "改派原因必填", detail={"field": "reason"})
        assignee_type = str(get(payload, "assigneeType", "EMPLOYEE"))
        assignee_id = int(required(payload, "assigneeId", "指派对象"))
        name = await self._resolve_assignee(assignee_type, assignee_id)
        task.status = transit("task", task.status, "REASSIGN")
        task.assignee_type = assignee_type
        task.assignee_id = assignee_id
        task.assignee_name = name
        task.assigned_at = dt.datetime.now()
        task.claimed_by = None
        task.claimed_at = None
        self._record(
            task, "REASSIGN", to_type=assignee_type, to_id=assignee_id, qty=dec(task.plan_qty),
            reason=str(reason)[:255],
        )
        await self.session.flush()
        return serialize_row(task)

    @transactional
    async def claim(self, task_id: int) -> dict:
        task = await self.tasks.require(task_id, message="任务不存在", for_update=True)
        if task.claimed_by and task.claimed_by != self.user_id:
            raise AppError(ErrorCode.INVALID_STATE, "任务已被其他人员领取")
        if task.assignee_id and task.assignee_type == "EMPLOYEE" and self.employee_id != task.assignee_id:
            raise AppError(ErrorCode.FORBIDDEN_DATA_SCOPE, "任务已指派给其他人员")
        task.status = transit("task", task.status, "CLAIM")
        task.claimed_by = self.user_id
        task.claimed_at = dt.datetime.now()
        if not task.assignee_id and self.employee_id:
            task.assignee_type = "EMPLOYEE"
            task.assignee_id = self.employee_id
            task.assignee_name = (await self.employees.get_by_id(self.employee_id)).name
        self._record(task, "CLAIM", to_type=task.assignee_type, to_id=task.assignee_id)
        await self.session.flush()
        await self._sync_wo_dispatched(task.wo_id)
        return serialize_row(task)

    @transactional
    async def release(self, task_id: int) -> dict:
        task = await self.tasks.require(task_id, message="任务不存在", for_update=True)
        task.status = transit("task", task.status, "RELEASE")
        self._record(task, "RELEASE", to_type=None, to_id=None)
        task.assignee_type = None
        task.assignee_id = None
        task.assignee_name = None
        task.claimed_by = None
        task.claimed_at = None
        task.dispatched_qty = dec(0)
        await self.session.flush()
        return serialize_row(task)

    @transactional
    async def start(self, task_id: int, payload: Mapping[str, Any]) -> dict:
        task = await self.tasks.require(task_id, message="任务不存在", for_update=True)
        if not await self.tasks.predecessors_done(task) and not get(payload, "force"):
            raise AppError(ErrorCode.RULE_VIOLATION, "前置工序尚未完成")
        wo = await self.orders.require(task.wo_id, message="工单不存在")
        if wo.status not in ("RUNNING",):
            raise AppError(ErrorCode.INVALID_STATE, "工单未开工，无法开始工序")
        task.status = transit("task", task.status, "START")
        task.actual_start_at = dt.datetime.now()
        await self.session.flush()
        return serialize_row(task)

    @transactional
    async def finish(self, task_id: int, payload: Mapping[str, Any]) -> dict:
        task = await self.tasks.require(task_id, message="任务不存在", for_update=True)
        task.status = transit("task", task.status, "FINISH")
        task.actual_end_at = dt.datetime.now()
        good = get(payload, "goodQty")
        if good is not None:
            task.good_qty = q2(dec(good))
        await self.session.flush()
        await self._advance_next(task)
        return serialize_row(task)

    async def _advance_next(self, task: WorkOrderTask) -> None:
        """唤醒所有前置已满足的后继任务（支持并行分支与汇合节点）。"""
        for row in await self.tasks.successors(task):
            if row.status == "PENDING" and await self.tasks.predecessors_done(row):
                row.status = transit("task", row.status, "READY")

    @transactional
    async def skip(self, task_id: int, payload: Mapping[str, Any]) -> dict:
        task = await self.tasks.require(task_id, message="任务不存在", for_update=True)
        task.status = transit("task", task.status, "SKIP")
        task.actual_end_at = dt.datetime.now()
        self._record(task, "SKIP", reason=str(get(payload, "reason") or "")[:255] or None)
        await self.session.flush()
        await self._advance_next(task)
        return serialize_row(task)

    @transactional
    async def reopen(self, task_id: int) -> dict:
        task = await self.tasks.require(task_id, message="任务不存在", for_update=True)
        task.status = transit("task", task.status, "REOPEN")
        task.actual_end_at = None
        await self.session.flush()
        return serialize_row(task)

    @transactional
    async def reset(self, task_id: int) -> dict:
        task = await self.tasks.require(task_id, message="任务不存在", for_update=True)
        _report_qty, good_qty, _defect_qty = await self.reports.counted_sum_by_task(task_id)
        if dec(good_qty) > 0:
            raise AppError(ErrorCode.REFERENCED, "任务已有有效报工，不能重置")
        task.status = transit("task", task.status, "RESET")
        task.assignee_type = None
        task.assignee_id = None
        task.assignee_name = None
        task.claimed_by = None
        task.claimed_at = None
        task.dispatched_qty = dec(0)
        await self.session.flush()
        return serialize_row(task)

    @transactional
    async def batch_dispatch(self, payload: Mapping[str, Any]) -> dict:
        from app.services.base import as_id_list

        ids = as_id_list(get(payload, "taskIds") or get(payload, "ids"))
        success: list[int] = []
        failed: list[dict] = []
        for task_id in ids:
            try:
                await self.dispatch(task_id, payload)
                success.append(task_id)
            except AppError as exc:
                failed.append({"id": task_id, "code": int(exc.code), "message": exc.message})
        return {"success": success, "failed": failed}


__all__ = ["TaskService"]
