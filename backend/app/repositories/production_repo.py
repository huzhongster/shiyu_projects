"""生产域仓储：工单、任务、派工记录、报工、外协。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import and_, func, select

from app.models.work_order import DispatchRecord, OutsourceOrder, WorkOrder, WorkOrderTask
from app.models.work_report import ReportAuditLog, ReportDefect, WorkReport
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec

#: 「计入累计」的报工口径：未删除、非冲销、已生效（免审或已审批通过）
COUNTED_STATUSES = ("NONE", "APPROVED")
#: 不计入工序产出累计的来源：返工回填只算工时与返工成本（BR-QC-010）
NON_COUNTED_SOURCES = ("REWORK",)


def counted_report_clause():
    return and_(
        WorkReport.is_deleted == 0,
        WorkReport.is_reverse == 0,
        WorkReport.approve_status.in_(COUNTED_STATUSES),
        func.coalesce(WorkReport.source, "").notin_(NON_COUNTED_SOURCES),
    )


def counted_flag(
    approve_status: str | None, is_reverse: int | None, source: str | None = None
) -> int:
    """冗余字段 ``is_counted`` 的唯一口径 —— 必须与 ``counted_report_clause()`` 一致。

    冗余标记如果靠散落的字面量维护就一定会漂移（历史数据已出现 8 行不一致），
    所以把判定收成一个函数：所有改 ``approve_status``/``is_reverse``/``source``
    的地方都调它。
    """
    if is_reverse or (source or "") in NON_COUNTED_SOURCES:
        return 0
    return 1 if approve_status in COUNTED_STATUSES else 0


class WorkOrderRepo(BaseRepository):
    model = WorkOrder
    entity = "生产工单"
    spec = SearchSpec(
        model=WorkOrder,
        filters={
            "id": "id",
            "ids": "id",
            "woNo": "wo_no",
            "status": "status",
            "statusNot": "status",
            "productId": "product_id",
            "productCode": "product_code",
            "customerId": "customer_id",
            "priority": "priority",
            "routeId": "route_id",
            "bomId": "bom_id",
            "ownerUserId": "owner_user_id",
            "deptId": "dept_id",
            "source": "source",
            "isDelayed": "is_delayed",
            "planStartAt": "plan_start_at",
            "planEndAt": "plan_end_at",
            "createdAt": "created_at",
            "salesOrderId": "sales_order_id",
        },
        sorts={
            "createdAt": "created_at",
            "planStartAt": "plan_start_at",
            "planEndAt": "plan_end_at",
            "woNo": "wo_no",
            "priority": "priority",
            "status": "status",
            "planQty": "plan_qty",
            "updatedAt": "updated_at",
        },
        keyword_columns=("wo_no", "product_code", "product_name", "customer_name"),
        default_sort=("-created_at",),
        date_columns=("plan_start_at", "plan_end_at", "created_at"),
    )

    async def by_no(self, wo_no: str) -> WorkOrder | None:
        return await self.find_one(wo_no=wo_no)

    async def exists_no(self, wo_no: str) -> bool:
        return await self.exists(wo_no=wo_no)

    async def next_index_no(self) -> str:
        """仅用于导入占位，正常新增走 NumberService。"""
        return f"TMP{await self.max_int('id') + 1}"


class TaskRepo(BaseRepository):
    model = WorkOrderTask
    entity = "工序任务"
    spec = SearchSpec(
        model=WorkOrderTask,
        filters={
            "id": "id",
            "ids": "id",
            "woId": "wo_id",
            "processId": "process_id",
            "status": "status",
            "taskType": "task_type",
            "assigneeType": "assignee_type",
            "assigneeId": "assignee_id",
            "deviceId": "device_id",
            "isLast": "is_last",
            "claimedBy": "claimed_by",
        },
        sorts={"seq": "seq", "planStartAt": "plan_start_at", "planEndAt": "plan_end_at", "id": "id"},
        keyword_columns=(
            "process_name_snapshot",
            "process_code_snapshot",
            "assignee_name",
        ),
        default_sort=("seq", "id"),
        date_columns=("plan_start_at", "plan_end_at"),
    )

    async def by_wo(self, wo_id: int) -> list[WorkOrderTask]:
        stmt = (
            self.query()
            .where(WorkOrderTask.wo_id == wo_id)
            .order_by(WorkOrderTask.seq.asc(), WorkOrderTask.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def ids_by_wo(self, wo_ids: list[int]) -> list[WorkOrderTask]:
        if not wo_ids:
            return []
        stmt = self.query().where(WorkOrderTask.wo_id.in_(wo_ids))
        return list((await self.session.execute(stmt)).scalars().all())

    async def next_seq(self, wo_id: int) -> int:
        stmt = select(func.max(WorkOrderTask.seq)).where(
            WorkOrderTask.tenant_id == self.tenant_id, WorkOrderTask.wo_id == wo_id
        )
        return int((await self.session.execute(stmt)).scalar() or 0) + 1

    async def last_task(self, wo_id: int) -> WorkOrderTask | None:
        stmt = self.query().where(WorkOrderTask.wo_id == wo_id).order_by(WorkOrderTask.seq.desc())
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    async def predecessors_done(self, task: WorkOrderTask) -> bool:
        """前置任务是否全部完成（BR-PLT-043）。

        ``pre_task_ids`` 非空/空列表都代表工序图已显式给出前置关系，此时**不再**
        退回「seq 更小者必须已完成」的旧串行口径，否则并行分支会被永久卡住。
        """
        for pre_id in task.pre_task_ids or []:
            pre = await self.get_by_id(int(pre_id))
            if pre is None or pre.status not in ("DONE", "SKIPPED"):
                return False
        if task.pre_task_ids is None and task.seq > 1:
            stmt = self.query().where(
                WorkOrderTask.wo_id == task.wo_id,
                WorkOrderTask.seq < task.seq,
                WorkOrderTask.status.notin_(("DONE", "SKIPPED")),
            )
            if (await self.session.execute(stmt.with_only_columns(WorkOrderTask.id).limit(1))).first():
                return False
        return True

    async def successors(self, task: WorkOrderTask) -> list[WorkOrderTask]:
        """所有以本任务为前置的后续任务（含并行分支与汇合节点）。"""
        rows = await self.by_wo(task.wo_id)
        return [
            row
            for row in rows
            if row.id != task.id and task.id in (row.pre_task_ids or [])
        ]

    async def dispatchable(self, wo_id: int) -> list[WorkOrderTask]:
        stmt = (
            self.query()
            .where(
                WorkOrderTask.wo_id == wo_id,
                WorkOrderTask.status.in_(("PENDING", "READY")),
            )
            .order_by(WorkOrderTask.seq.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_mine(self, employee_id: int | None, user_id: int | None) -> list[WorkOrderTask]:
        """「我的任务」：指派给我（员工）或我领取的任务。"""
        conditions = []
        if employee_id:
            conditions.append(
                and_(WorkOrderTask.assignee_type == "EMPLOYEE", WorkOrderTask.assignee_id == employee_id)
            )
        if user_id:
            conditions.append(WorkOrderTask.claimed_by == user_id)
        if not conditions:
            return []
        stmt = (
            self.query()
            .where(
                WorkOrderTask.status.in_(("READY", "DISPATCHED", "RUNNING")),
                conditions[0] if len(conditions) == 1 else (conditions[0] | conditions[1]),
            )
            .order_by(WorkOrderTask.plan_start_at.asc().nulls_last(), WorkOrderTask.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class DispatchRecordRepo(BaseRepository):
    model = DispatchRecord
    entity = "派工记录"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=DispatchRecord,
        filters={"taskId": "task_id", "woId": "wo_id", "action": "action", "operatorId": "operator_id"},
        sorts={"createdAt": "created_at"},
        default_sort=("-id",),
    )

    async def by_task(self, task_id: int) -> list[DispatchRecord]:
        stmt = self.query().where(DispatchRecord.task_id == task_id).order_by(DispatchRecord.id.desc())
        return list((await self.session.execute(stmt)).scalars().all())


class ReportRepo(BaseRepository):
    model = WorkReport
    entity = "报工单"
    #: 「我的报工」按报工人收窄：报工是代录场景最多单据（班组长代工人录），
    #: 用 created_by 收窄会让车间工人登录后看到「暂无报工记录」。
    scope_user_column = "reporter_user_id"
    spec = SearchSpec(
        model=WorkReport,
        filters={
            "id": "id",
            "ids": "id",
            "reportNo": "report_no",
            "woId": "wo_id",
            "woNo": "wo_no",
            "taskId": "task_id",
            "processId": "process_id",
            "productId": "product_id",
            "reporterId": "reporter_id",
            "reporterUserId": "reporter_user_id",
            "approveStatus": "approve_status",
            "source": "source",
            "isReverse": "is_reverse",
            "isCounted": "is_counted",
            "clientUuid": "client_uuid",
            "startAt": "start_at",
            "endAt": "end_at",
            "createdAt": "created_at",
            "importBatchNo": "import_batch_no",
        },
        sorts={
            "createdAt": "created_at",
            "reportQty": "report_qty",
            "wageAmount": "wage_amount",
            "startAt": "start_at",
            "endAt": "end_at",
            "reportNo": "report_no",
        },
        keyword_columns=("report_no", "wo_no", "reporter_name"),
        default_sort=("-created_at",),
        date_columns=("start_at", "end_at", "created_at"),
    )

    async def by_uuid(self, client_uuid: str) -> WorkReport | None:
        return await self.find_one(client_uuid=client_uuid)

    async def counted_sum_by_task(self, task_id: int) -> tuple[float, float, float]:
        stmt = select(
            func.coalesce(func.sum(WorkReport.report_qty), 0),
            func.coalesce(func.sum(WorkReport.good_qty), 0),
            func.coalesce(func.sum(WorkReport.defect_qty), 0),
        ).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.task_id == task_id,
            counted_report_clause(),
        )
        report_qty, good_qty, defect_qty = (await self.session.execute(stmt)).one()
        return float(report_qty or 0), float(good_qty or 0), float(defect_qty or 0)

    async def submitted_count_by_task(self, task_id: int) -> int:
        """该任务已提交的报工笔数（含待审批，排除删除/冲销）。

        首件检验卡点（QM-008）判断「是否已经有第一笔报工」时必须用它：
        报工可能需要审批，尚未通过审批的首件也属于「已发生的第一笔」，
        用 ``counted_sum_by_task`` 会因待审批被过滤而永远算作首件。
        """
        stmt = select(func.count(WorkReport.id)).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.task_id == task_id,
            WorkReport.is_deleted == 0,
            WorkReport.is_reverse == 0,
        )
        return int((await self.session.execute(stmt)).scalar() or 0)

    async def counted_sum_by_wo(self, wo_id: int) -> tuple[float, float, float]:
        stmt = select(
            func.coalesce(func.sum(WorkReport.report_qty), 0),
            func.coalesce(func.sum(WorkReport.good_qty), 0),
            func.coalesce(func.sum(WorkReport.defect_qty), 0),
        ).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.wo_id == wo_id,
            counted_report_clause(),
        )
        report_qty, good_qty, defect_qty = (await self.session.execute(stmt)).one()
        return float(report_qty or 0), float(good_qty or 0), float(defect_qty or 0)

    async def counted_sum_by_last_step(self, wo_id: int) -> tuple[float, float, float]:
        """只汇总末道任务上「计入产出」的报工（BR-PLT-047 末道汇聚口径）。

        无末道任务（无路线直接报工）时退回全工序汇总，避免产出恒为 0。
        """

        last_ids = select(WorkOrderTask.id).where(
            WorkOrderTask.tenant_id == self.tenant_id,
            WorkOrderTask.wo_id == wo_id,
            WorkOrderTask.is_last == 1,
            WorkOrderTask.is_deleted == 0,
        )
        has_last = (await self.session.execute(last_ids.limit(1))).first() is not None
        if not has_last:
            return await self.counted_sum_by_wo(wo_id)
        stmt = select(
            func.coalesce(func.sum(WorkReport.report_qty), 0),
            func.coalesce(func.sum(WorkReport.good_qty), 0),
            func.coalesce(func.sum(WorkReport.defect_qty), 0),
        ).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.wo_id == wo_id,
            counted_report_clause(),
            WorkReport.task_id.in_(last_ids),
        )
        report_qty, good_qty, defect_qty = (await self.session.execute(stmt)).one()
        return float(report_qty or 0), float(good_qty or 0), float(defect_qty or 0)

    async def counted_metric_sum(
        self,
        *,
        employee_id: int | None = None,
        report_date: dt.date | None = None,
        period_month: str | None = None,
        wo_id: int | None = None,
        process_id: int | None = None,
        exclude_id: int | None = None,
    ) -> Decimal:
        """按累计口径汇总计量值（BR-PLT-004 阶梯累计 / BR-PLT-007 计量维度）。

        只统计「计入产出」的报工，冲销单通过 ``is_reverse=0`` 自动排除。
        """
        stmt = select(func.coalesce(func.sum(WorkReport.metric_value), 0)).where(
            WorkReport.tenant_id == self.tenant_id,
            counted_report_clause(),
        )
        if employee_id is not None:
            stmt = stmt.where(WorkReport.reporter_id == employee_id)
        if report_date is not None:
            stmt = stmt.where(WorkReport.report_date == report_date)
        if period_month:
            first = dt.date.fromisoformat(f"{period_month}-01")
            last = dt.date(first.year + (first.month // 12), (first.month % 12) + 1, 1)
            stmt = stmt.where(
                WorkReport.report_date >= first, WorkReport.report_date < last
            )
        if wo_id is not None:
            stmt = stmt.where(WorkReport.wo_id == wo_id)
        if process_id is not None:
            stmt = stmt.where(WorkReport.process_id == process_id)
        if exclude_id is not None:
            stmt = stmt.where(WorkReport.id != exclude_id)
        total = (await self.session.execute(stmt)).scalar() or 0
        return Decimal(str(total))

    async def count_by_wo(self, wo_id: int) -> int:
        stmt = select(func.count(WorkReport.id)).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.wo_id == wo_id,
            counted_report_clause(),
        )
        return int((await self.session.execute(stmt)).scalar() or 0)

    async def exists_for_wo(self, wo_id: int) -> bool:
        return (await self.count_by_wo(wo_id)) > 0

    async def by_task(self, task_id: int) -> list[WorkReport]:
        stmt = (
            self.query()
            .where(WorkReport.task_id == task_id)
            .order_by(WorkReport.id.desc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def wage_sum(self, employee_id: int, date_from: dt.date, date_to: dt.date) -> float:
        stmt = select(func.coalesce(func.sum(WorkReport.wage_amount), 0)).where(
            WorkReport.tenant_id == self.tenant_id,
            WorkReport.reporter_id == employee_id,
            counted_report_clause(),
            WorkReport.end_at >= dt.datetime.combine(date_from, dt.time.min),
            WorkReport.end_at < dt.datetime.combine(date_to, dt.time.min) + dt.timedelta(days=1),
        )
        return float((await self.session.execute(stmt)).scalar() or 0)

    async def recent_for_employee(self, employee_id: int, limit: int = 10) -> list[WorkReport]:
        stmt = (
            self.query()
            .where(WorkReport.reporter_id == employee_id)
            .order_by(WorkReport.id.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())


class ReportDefectRepo(BaseRepository):
    model = ReportDefect
    entity = "报工不良明细"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=ReportDefect,
        filters={"reportId": "report_id", "defectItemId": "defect_item_id"},
        default_sort=("id",),
    )

    async def by_report(self, report_id: int) -> list[ReportDefect]:
        stmt = select(ReportDefect).where(
            ReportDefect.tenant_id == self.tenant_id, ReportDefect.report_id == report_id
        )
        return list((await self.session.execute(stmt)).scalars().all())


class ReportAuditLogRepo(BaseRepository):
    model = ReportAuditLog
    entity = "报工审批日志"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=ReportAuditLog,
        filters={"reportId": "report_id", "action": "action"},
        default_sort=("id",),
    )

    async def by_report(self, report_id: int) -> list[ReportAuditLog]:
        stmt = (
            self.query()
            .where(ReportAuditLog.report_id == report_id)
            .order_by(ReportAuditLog.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class OutsourceOrderRepo(BaseRepository):
    model = OutsourceOrder
    entity = "外协单"
    spec = SearchSpec(
        model=OutsourceOrder,
        filters={
            "id": "id",
            "osNo": "os_no",
            "taskId": "task_id",
            "woId": "wo_id",
            "supplierId": "supplier_id",
            "processId": "process_id",
            "status": "status",
            "statusNot": "status",
            "sentAt": "sent_at",
            "expectReturnAt": "expect_return_at",
            "returnedAt": "returned_at",
            "createdAt": "created_at",
        },
        sorts={
            "createdAt": "created_at",
            "osNo": "os_no",
            "qty": "qty",
            "expectReturnAt": "expect_return_at",
        },
        keyword_columns=("os_no", "supplier_name"),
        default_sort=("-created_at",),
        date_columns=("created_at", "sent_at", "expect_return_at", "returned_at"),
    )
