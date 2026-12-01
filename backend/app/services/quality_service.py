"""质量服务：不良品记录与处置、返工单、检验单、批次正反向追溯。

业务规则（对齐 ``prd/08_PRD_质量追溯与设备.md``）：

* BR-QC-001 不良记录来源可以是报工（``REPORT``）、手工登记（``MANUAL``）或返工（``REWORK``）
* BR-QC-004 不良记录/检验单作废一律不物理删除，写 ``voided_at`` / ``void_reason`` / ``voided_by``
* BR-QC-010 返工完成后可「回填报工」，生成一条 ``source=REWORK`` 的报工单用于工时统计
* BR-QC-011 返工支持拆分多道返工工序（``rework_process``）
* BR-QC-012 返工完成时「合格数 + 报废数 = 返工数量」，工时与成本随手工录入
* BR-QC-020 检验单支持合格数、处置方式与附件；状态 ``DRAFT``→``ARCHIVED``→``VOID``
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.quality import (
    DefectRecord,
    Inspection,
    InspectionTemplateItem,
    ReworkOrder,
    ReworkProcess,
    TraceLink,
)
from app.models.work_report import WorkReport
from app.repositories.master_repo import (
    DefectItemRepo,
    EmployeeRepo,
    ProcessRepo,
    ProductRepo,
)
from app.repositories.production_repo import counted_flag
from app.repositories.trade_repo import (
    DefectRecordRepo,
    InspectionRepo,
    InspectionTemplateRepo,
    ReworkOrderRepo,
    ReworkProcessRepo,
    TraceLinkRepo,
)
from app.repositories.wage_repo import WagePeriodRepo
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService, ZERO, dec, get, q2, q4, required
from app.services.numbering import NumberService
from app.services.sampling import (
    SamplingService,
    acceptance_number,
    inspection_sampling_summary,
    judge as aql_judge,
    key_item_failed,
)
from app.services.state_machines import transit

DEFECT_HANDLING = {"REWORK": "返工", "SCRAP": "报废", "CONCESSION": "让步接收", "RETURN": "退货"}
DEFECT_STATUS = {"OPEN": "待处理", "HANDLING": "处理中", "CLOSED": "已关闭", "VOID": "已作废"}
DEFECT_SOURCE = {"REPORT": "报工", "MANUAL": "手工登记", "REWORK": "返工"}
REWORK_STATUS = {
    "PENDING": "待开始",
    "IN_PROGRESS": "返工中",
    "COMPLETED": "已完成",
    "SCRAPPED": "已报废",
}
INSPECTION_STATUS = {"DRAFT": "草稿", "ARCHIVED": "已归档", "VOID": "已作废"}
INSPECTION_DISPOSAL = {
    "ACCEPT": "接收",
    "REJECT": "拒收",
    "SORT": "全检挑拣",
    "SCRAP": "报废",
}
INSPECTION_RESULT = {"PASS": "合格", "FAIL": "不合格", "CONCESSION": "让步接收"}
#: 检验类型 → 卡点环节（QM-010/011）。IPQC 是过程巡检，不做卡点。
GATE_SCOPE_OF_TYPE = {
    "IQC": "IQC",
    "FQC": "FQC",
    "OQC": "OQC",
    "FIRST": "FIRST",
    "FIRST_ARTICLE": "FIRST",
    "IPQC": "NONE",
    "FINAL": "FQC",
}


def _inspection_out(row) -> dict:
    """检验单序列化：``key_failed`` 用布尔值对外，避免 0/1 混淆前端判定。"""
    data = serialize_row(row)
    if "keyFailed" in data:
        data["keyFailed"] = bool(row.key_failed)
    return data


class QualityService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.defects = DefectRecordRepo(session)
        self.reworks = ReworkOrderRepo(session)
        self.rework_processes = ReworkProcessRepo(session)
        self.inspections = InspectionRepo(session)
        self.templates = InspectionTemplateRepo(session)
        self.traces = TraceLinkRepo(session)
        self.defect_items = DefectItemRepo(session)
        self.employees = EmployeeRepo(session)
        self.products = ProductRepo(session)
        self.processes = ProcessRepo(session)
        self.numbering = NumberService(session)
        self.sampling = SamplingService(session)

    # ================================================================ 元数据
    async def meta(self) -> dict:
        """枚举字典：前端下拉与标签文案统一来源。"""
        return {
            "defectStatus": DEFECT_STATUS,
            "defectHandling": DEFECT_HANDLING,
            "defectSource": DEFECT_SOURCE,
            "reworkStatus": REWORK_STATUS,
            "inspectionStatus": INSPECTION_STATUS,
            "inspectionDisposal": INSPECTION_DISPOSAL,
            "inspectionResult": INSPECTION_RESULT,
            "gateScope": {
                "NONE": "不卡点",
                "IQC": "来料检验放行",
                "FQC": "完工检验放行",
                "OQC": "出货检验放行",
                "FIRST": "首件检验放行",
            },
            "judgementSource": {
                "AUTO": "AQL 自动判定",
                "MANUAL": "人工判定",
                "CONCESSION": "让步放行",
            },
            "samplingLevel": {
                "I": "水平 I",
                "II": "水平 II",
                "III": "水平 III",
                "AQL": "AQL 优先",
                "FULL": "全检",
                "FIXED": "固定抽样",
            },
        }

    # ================================================================ 不良品
    async def defect_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.defects.paginate(params, scope=self.data_scope())
        items = serialize_list(result.items)
        for item in items:
            item["handlingLabel"] = DEFECT_HANDLING.get(item.get("handling") or "")
            item["statusLabel"] = DEFECT_STATUS.get(item.get("status") or "")
            item["sourceLabel"] = DEFECT_SOURCE.get(item.get("source") or "")
        return page_payload(items, result.total, result.page, result.page_size)

    async def defect_detail(self, defect_id: int) -> dict:
        row = await self.defects.require(defect_id, message="不良品记录不存在")
        data = serialize_row(row)
        data["handlingLabel"] = DEFECT_HANDLING.get(data.get("handling") or "")
        data["statusLabel"] = DEFECT_STATUS.get(data.get("status") or "")
        data["sourceLabel"] = DEFECT_SOURCE.get(data.get("source") or "")
        reworks = await self.reworks.find_all(defect_record_id=defect_id, limit=20)
        data["reworks"] = serialize_list(reworks)
        return data

    @transactional
    async def create_defect(self, payload: Mapping[str, Any]) -> dict:
        item = await self.defect_items.require(
            required(payload, "defectItemId", "不良项"), message="不良项不存在"
        )
        qty = q4(get(payload, "qty", 0))
        if qty <= 0:
            raise AppError(ErrorCode.QTY_RULE, "不良数量必须大于 0")
        product_id = get(payload, "productId")
        process_id = get(payload, "processId")
        product = await self.products.get_by_id(product_id) if product_id else None
        process = await self.processes.get_by_id(process_id) if process_id else None
        finder_id = get(payload, "finderId") or self.employee_id
        finder = await self.employees.get_by_id(finder_id) if finder_id else None
        source = str(get(payload, "source") or ("REPORT" if get(payload, "reportId") else "MANUAL"))
        record = DefectRecord(
            tenant_id=self.tenant_id,
            wo_id=get(payload, "woId"),
            wo_no=get(payload, "woNo"),
            task_id=get(payload, "taskId"),
            report_id=get(payload, "reportId"),
            process_id=process_id,
            process_name=get(payload, "processName") or (process.name if process else None),
            product_id=product_id,
            product_name=get(payload, "productName") or (product.name if product else None),
            defect_item_id=item.id,
            defect_item_name=item.name,
            qty=qty,
            responsibility=get(payload, "responsibility") or item.responsibility,
            handler_employee_id=get(payload, "handlerEmployeeId"),
            status="OPEN",
            handling=get(payload, "handling"),
            note=get(payload, "note"),
            remark=get(payload, "remark"),
            source=source,
            finder_id=finder_id,
            finder_name=finder.name if finder else get(payload, "finderName"),
            occurred_at=dt.datetime.now(),
            photo_urls=get(payload, "photoUrls") or [],
            created_by=self.user_id,
        )
        self.session.add(record)
        await self.session.flush()
        return serialize_row(record)

    @transactional
    async def update_defect(self, defect_id: int, payload: Mapping[str, Any]) -> dict:
        record = await self.defects.require(defect_id, message="不良品记录不存在")
        if record.status != "OPEN":
            raise AppError(ErrorCode.INVALID_STATE, "仅「待处理」的不良记录可以编辑")
        if get(payload, "defectItemId") not in (None, ""):
            item = await self.defect_items.require(
                get(payload, "defectItemId"), message="不良项不存在"
            )
            record.defect_item_id = item.id
            record.defect_item_name = item.name
            record.responsibility = get(payload, "responsibility") or item.responsibility
        if get(payload, "qty") is not None:
            qty = q4(get(payload, "qty"))
            if qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "不良数量必须大于 0")
            record.qty = qty
        for field in ("responsibility", "note", "remark", "handlerEmployeeId"):
            value = get(payload, field)
            if value is not None:
                setattr(record, "handler_employee_id" if field == "handlerEmployeeId" else field, value)
        if get(payload, "photoUrls") is not None:
            record.photo_urls = get(payload, "photoUrls") or []
        if get(payload, "occurredAt"):
            record.occurred_at = dt.datetime.fromisoformat(
                str(get(payload, "occurredAt")).replace("Z", "")
            )
        await self.session.flush()
        return serialize_row(record)

    @transactional
    async def void_defect(self, defect_id: int, payload: Mapping[str, Any]) -> dict:
        """作废不良记录（BR-QC-004）：不删除数据，只留痕。"""
        record = await self.defects.require(defect_id, message="不良品记录不存在")
        if record.status == "VOID":
            raise AppError(ErrorCode.INVALID_STATE, "该不良记录已作废")
        if record.handling == "REWORK":
            reworks = await self.reworks.find_all(defect_record_id=defect_id, limit=20)
            blocked = [row for row in reworks if row.status in ("IN_PROGRESS", "COMPLETED")]
            if blocked:
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "已关联进行中/已完成的返工单，请先作废返工单",
                    detail={"reworkNos": [row.rw_no for row in blocked]},
                )
        reason = str(get(payload, "reason") or "").strip()
        if not reason:
            raise AppError(
                ErrorCode.VALIDATION,
                "作废原因必填",
                detail={"field": "reason"},
                errors=[{"field": "reason", "message": "作废原因必填"}],
            )
        record.status = "VOID"
        record.voided_at = dt.datetime.now()
        record.void_reason = reason
        record.voided_by = self.user_id
        await self.session.flush()
        return serialize_row(record)

    @transactional
    async def handle_defect(self, defect_id: int, payload: Mapping[str, Any]) -> dict:
        record = await self.defects.require(defect_id, message="不良品记录不存在")
        if record.status != "OPEN":
            raise AppError(ErrorCode.INVALID_STATE, "该不良品记录已处理")
        handling = str(get(payload, "handling", "REWORK")).upper()
        if handling not in DEFECT_HANDLING:
            raise AppError(ErrorCode.ENUM_INVALID, "处置方式不合法", detail={"field": "handling"})
        record.handling = handling
        record.status = "CLOSED" if handling in ("SCRAP", "CONCESSION", "RETURN") else "HANDLING"
        record.handled_at = dt.datetime.now()
        record.handler_employee_id = get(payload, "handlerEmployeeId") or self.employee_id
        handler = (
            await self.employees.get_by_id(record.handler_employee_id)
            if record.handler_employee_id
            else None
        )
        record.handler_name = handler.name if handler else get(payload, "handlerName")
        record.note = get(payload, "note") or record.note
        if handling == "REWORK":
            await self._create_rework(record, payload)
        await self.session.flush()
        return serialize_row(record)

    async def _create_rework(self, record: DefectRecord, payload: Mapping[str, Any]) -> ReworkOrder:
        assignee_id = get(payload, "assigneeEmployeeId")
        assignee = await self.employees.get_by_id(assignee_id) if assignee_id else None
        rework = ReworkOrder(
            tenant_id=self.tenant_id,
            rw_no=await self.numbering.generate("rework_order"),
            defect_record_id=record.id,
            wo_id=record.wo_id,
            wo_no=record.wo_no,
            task_id=record.task_id,
            process_id=record.process_id,
            process_name=record.process_name,
            product_id=record.product_id,
            product_name=record.product_name,
            defect_item_name=record.defect_item_name,
            qty=q4(get(payload, "reworkQty", record.qty)),
            done_qty=ZERO,
            scrap_qty=ZERO,
            status="PENDING",
            assignee_employee_id=assignee_id,
            assignee_name=assignee.name if assignee else None,
            owner_process_id=get(payload, "ownerProcessId") or record.process_id,
            plan_finish_at=get(payload, "planFinishAt"),
            reason=get(payload, "reason") or f"{record.defect_item_name}返工",
            created_by=self.user_id,
        )
        self.session.add(rework)
        await self.session.flush()
        await self._write_rework_processes(rework, get(payload, "processes") or [])
        return rework

    async def _write_rework_processes(self, rework: ReworkOrder,
                                      processes: list[Mapping[str, Any]]) -> None:
        """返工工序拆分（BR-QC-011）：全量覆盖写入。"""
        for row in await self.rework_processes.of_rework(rework.id):
            await self.rework_processes.soft_delete(row)
        for seq, line in enumerate(processes, start=1):
            process_id = get(line, "processId")
            process = await self.processes.get_by_id(process_id) if process_id else None
            self.session.add(
                ReworkProcess(
                    tenant_id=self.tenant_id,
                    rework_id=rework.id,
                    seq=int(get(line, "seq", seq) or seq),
                    process_id=process_id,
                    process_name=get(line, "processName") or (process.name if process else None),
                    plan_qty=q4(get(line, "planQty", rework.qty)),
                    status=str(get(line, "status", "PENDING")),
                    note=get(line, "note"),
                )
            )

    async def defect_stats(self, params: Mapping[str, Any]) -> dict:
        stmt = select(DefectRecord.defect_item_name, func.sum(DefectRecord.qty)).where(
            DefectRecord.tenant_id == self.tenant_id, DefectRecord.is_deleted == 0
        )
        if get(params, "woId"):
            stmt = stmt.where(DefectRecord.wo_id == int(get(params, "woId")))
        rows = (await self.session.execute(stmt.group_by(DefectRecord.defect_item_name))).all()
        items = [{"name": name, "qty": float(dec(qty))} for name, qty in rows]
        items.sort(key=lambda row: row["qty"], reverse=True)
        return {"total": len(items), "list": items}

    # ================================================================ 返工单
    async def rework_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.reworks.paginate(params, scope=self.data_scope())
        items = serialize_list(result.items)
        for item in items:
            item["statusLabel"] = REWORK_STATUS.get(item.get("status") or "")
        return page_payload(items, result.total, result.page, result.page_size)

    async def rework_detail(self, rework_id: int) -> dict:
        row = await self.reworks.require(rework_id, message="返工单不存在")
        data = serialize_row(row)
        data["statusLabel"] = REWORK_STATUS.get(data.get("status") or "")
        data["processes"] = serialize_list(await self.rework_processes.of_rework(rework_id))
        return data

    @transactional
    async def create_rework(self, payload: Mapping[str, Any]) -> dict:
        """手工新建返工单（不依赖不良记录）。"""
        qty = q4(required(payload, "qty", "返工数量"))
        if qty <= 0:
            raise AppError(ErrorCode.QTY_RULE, "返工数量必须大于 0")
        product_id = get(payload, "productId")
        process_id = get(payload, "processId")
        product = await self.products.get_by_id(product_id) if product_id else None
        process = await self.processes.get_by_id(process_id) if process_id else None
        assignee_id = get(payload, "assigneeEmployeeId")
        assignee = await self.employees.get_by_id(assignee_id) if assignee_id else None
        rework = ReworkOrder(
            tenant_id=self.tenant_id,
            rw_no=await self.numbering.generate("rework_order"),
            defect_record_id=get(payload, "defectRecordId"),
            wo_id=get(payload, "woId"),
            wo_no=get(payload, "woNo"),
            task_id=get(payload, "taskId"),
            process_id=process_id,
            process_name=get(payload, "processName") or (process.name if process else None),
            product_id=product_id,
            product_name=get(payload, "productName") or (product.name if product else None),
            defect_item_name=get(payload, "defectItemName"),
            qty=qty,
            done_qty=ZERO,
            scrap_qty=ZERO,
            status="PENDING",
            assignee_employee_id=assignee_id,
            assignee_name=assignee.name if assignee else None,
            owner_process_id=get(payload, "ownerProcessId") or process_id,
            plan_finish_at=get(payload, "planFinishAt"),
            reason=get(payload, "reason"),
            created_by=self.user_id,
        )
        self.session.add(rework)
        await self.session.flush()
        await self._write_rework_processes(rework, get(payload, "processes") or [])
        return await self.rework_detail(rework.id)

    @transactional
    async def update_rework(self, rework_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.reworks.require(rework_id, message="返工单不存在")
        if row.status not in ("PENDING", "IN_PROGRESS"):
            raise AppError(ErrorCode.INVALID_STATE, "已完成/已报废的返工单不可修改")
        if get(payload, "qty") is not None and row.status == "PENDING":
            qty = q4(get(payload, "qty"))
            if qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "返工数量必须大于 0")
            row.qty = qty
        assignee_id = get(payload, "assigneeEmployeeId")
        if assignee_id is not None:
            assignee = await self.employees.get_by_id(assignee_id) if assignee_id else None
            row.assignee_employee_id = assignee_id or None
            row.assignee_name = assignee.name if assignee else None
        for field, column in (
            ("reason", "reason"),
            ("ownerProcessId", "owner_process_id"),
            ("planFinishAt", "plan_finish_at"),
        ):
            value = get(payload, field)
            if value is not None:
                setattr(row, column, value)
        if get(payload, "processes") is not None:
            await self._write_rework_processes(row, get(payload, "processes") or [])
        await self.session.flush()
        return await self.rework_detail(rework_id)

    @transactional
    async def start_rework(self, rework_id: int) -> dict:
        row = await self.reworks.require(rework_id, message="返工单不存在")
        row.status = transit("rework", row.status, "START")
        row.started_at = dt.datetime.now()
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def finish_rework(self, rework_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.reworks.require(rework_id, message="返工单不存在")
        done = q4(get(payload, "doneQty", row.qty))
        scrap = q4(get(payload, "scrapQty", 0))
        if done < 0 or scrap < 0:
            raise AppError(ErrorCode.QTY_RULE, "合格数、报废数不能为负数")
        if done + scrap > dec(row.qty):
            raise AppError(
                ErrorCode.QTY_RULE, "返工完成数 + 报废数不能超过返工数量",
                detail={"qty": float(dec(row.qty)), "doneQty": float(done), "scrapQty": float(scrap)},
            )
        if done + scrap != dec(row.qty):
            # BR-QC-012：返工必须交代清楚每一件的去向
            raise AppError(
                ErrorCode.QTY_RULE, "返工完成数 + 报废数必须等于返工数量",
                detail={"qty": float(dec(row.qty)), "doneQty": float(done), "scrapQty": float(scrap)},
            )
        row.done_qty = done
        row.scrap_qty = scrap
        row.hours = q2(get(payload, "hours", row.hours))
        row.cost = q2(get(payload, "cost", row.cost))
        row.scrap_reason = get(payload, "scrapReason") or row.scrap_reason
        row.status = transit("rework", row.status, "FINISH")
        row.finished_at = dt.datetime.now()
        if row.defect_record_id:
            record = await self.defects.get_by_id(row.defect_record_id)
            if record is not None:
                record.status = "CLOSED"
                record.handled_at = record.handled_at or dt.datetime.now()
        await self.session.flush()
        return await self.rework_detail(rework_id)

    @transactional
    async def scrap_rework(self, rework_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.reworks.require(rework_id, message="返工单不存在")
        row.scrap_qty = q4(get(payload, "scrapQty", row.qty))
        row.scrap_reason = get(payload, "scrapReason") or row.scrap_reason
        row.status = transit("rework", row.status, "SCRAP")
        row.finished_at = dt.datetime.now()
        if row.defect_record_id:
            record = await self.defects.get_by_id(row.defect_record_id)
            if record is not None:
                record.status = "CLOSED"
                record.handled_at = record.handled_at or dt.datetime.now()
        await self.session.flush()
        return await self.rework_detail(rework_id)

    @transactional
    async def backfill_rework(self, rework_id: int,
                              payload: Mapping[str, Any] | None = None) -> dict:
        """返工回填报工（BR-QC-010）。

        生成一条 ``source=REWORK`` 的报工单，数量取返工完成数，工时可从
        ``hours`` 换算；该报工单 ``is_counted=0``，不参与工序产出累计，
        仅用于工时与返工成本统计。
        """
        payload = payload or {}
        row = await self.reworks.require(rework_id, message="返工单不存在")
        if row.status != "COMPLETED":
            raise AppError(ErrorCode.INVALID_STATE, "只有已完成的返工单可以回填报工")
        if row.backfilled:
            raise AppError(ErrorCode.INVALID_STATE, "该返工单已回填报工")
        if not row.task_id:
            raise AppError(ErrorCode.RULE_VIOLATION, "返工单缺少关联工序任务，无法回填报工")
        # BR-WAGE-009 与正常报工同口径：工资期间锁定后不得再产生新的报工记录，
        # 否则「锁定即冻结工资成本」会被返工回填这条旁路绕过。
        if await WagePeriodRepo(self.session).is_locked(
            dt.date.today().strftime("%Y-%m")
        ):
            raise AppError(ErrorCode.PERIOD_LOCKED, "当月工资期间已锁定，不能回填报工",
                           detail={"field": "month"})
        good_qty = q4(get(payload, "goodQty", row.done_qty))
        if good_qty <= 0:
            raise AppError(ErrorCode.QTY_RULE, "回填数量必须大于 0")
        hours = dec(row.hours)
        duration = q2(hours * 60) if hours else q2(get(payload, "durationMin", 0))
        report = WorkReport(
            tenant_id=self.tenant_id,
            report_no=await self.numbering.generate("work_report"),
            wo_id=int(row.wo_id or 0),
            wo_no=row.wo_no,
            task_id=int(row.task_id),
            process_id=row.process_id,
            product_id=row.product_id,
            reporter_id=row.assignee_employee_id or self.employee_id,
            reporter_name=row.assignee_name,
            reporter_user_id=self.user_id,
            report_qty=good_qty,
            good_qty=good_qty,
            defect_qty=ZERO,
            defect_items=[],
            end_at=dt.datetime.now(),
            duration_min=duration,
            pricing_type="PIECE",
            unit_price=ZERO,
            point_qty=ZERO,
            metric_value=good_qty,
            wage_amount=ZERO,
            price_missing=1,
            approve_status="NONE",
            is_counted=counted_flag("NONE", 0, "REWORK"),
            source="REWORK",
            device=self.ctx.device,
            created_by=self.user_id,
        )
        self.session.add(report)
        await self.session.flush()
        row.backfilled = 1
        row.backfilled_at = dt.datetime.now()
        row.backfill_report_id = report.id
        await self.session.flush()
        data = await self.rework_detail(rework_id)
        data["reportId"] = report.id
        data["reportNo"] = report.report_no
        data["report"] = serialize_row(report)
        return data

    # ================================================================ 检验单
    async def inspection_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.inspections.paginate(params, scope=self.data_scope())
        items = serialize_list(result.items)
        for item in items:
            item["statusLabel"] = INSPECTION_STATUS.get(item.get("status") or "")
            item["resultLabel"] = INSPECTION_RESULT.get(item.get("result") or "")
            item["disposalLabel"] = INSPECTION_DISPOSAL.get(item.get("disposal") or "")
        return page_payload(items, result.total, result.page, result.page_size)

    async def inspection_detail(self, inspection_id: int) -> dict:
        row = await self.inspections.require(inspection_id, message="检验单不存在")
        data = _inspection_out(row)
        data["statusLabel"] = INSPECTION_STATUS.get(data.get("status") or "")
        data["resultLabel"] = INSPECTION_RESULT.get(data.get("result") or "")
        data["disposalLabel"] = INSPECTION_DISPOSAL.get(data.get("disposal") or "")
        data["sampling"] = inspection_sampling_summary(row)
        return data

    async def inspection_templates(self, params: Mapping[str, Any] | None = None) -> list[dict]:
        params = params or {}
        rows = await self.templates.find_all(
            type=get(params, "type"),
            product_id=get(params, "productId"),
            process_id=get(params, "processId"),
            status="ACTIVE",
            limit=int(get(params, "limit", 100) or 100),
        )
        items = serialize_list(rows)
        for item in items:
            stmt = (
                select(InspectionTemplateItem)
                .where(
                    InspectionTemplateItem.tenant_id == self.tenant_id,
                    InspectionTemplateItem.template_id == item["id"],
                    InspectionTemplateItem.is_deleted == 0,
                )
                .order_by(InspectionTemplateItem.seq.asc(), InspectionTemplateItem.id.asc())
            )
            item["items"] = serialize_list(list((await self.session.execute(stmt)).scalars().all()))
        return items

    async def _inspection_defaults(self, payload: Mapping[str, Any]) -> dict:
        product_id = get(payload, "productId")
        process_id = get(payload, "processId")
        product = await self.products.get_by_id(product_id) if product_id else None
        process = await self.processes.get_by_id(process_id) if process_id else None
        inspector_id = get(payload, "inspectorId") or self.employee_id
        inspector = await self.employees.get_by_id(inspector_id) if inspector_id else None
        return {
            "product_name": get(payload, "productName") or (product.name if product else None),
            "process_name": get(payload, "processName") or (process.name if process else None),
            "inspector_id": inspector_id,
            "inspector_name": inspector.name if inspector else get(payload, "inspectorName"),
        }

    @transactional
    async def create_inspection(self, payload: Mapping[str, Any]) -> dict:
        inspection_type = str(get(payload, "type") or "FINAL").upper()
        gate_scope = str(get(payload, "gateScope") or GATE_SCOPE_OF_TYPE.get(inspection_type, "NONE")).upper()
        sampling = await self.sampling.resolve(payload, scope=gate_scope)
        explicit_sample = get(payload, "sampleQty")
        if explicit_sample not in (None, ""):
            sample_qty = q4(explicit_sample)
        elif sampling:
            sample_qty = q4(sampling["sampleSize"])
        else:
            sample_qty = q4(required(payload, "sampleQty", "抽检数量"))
        defect_qty = q4(get(payload, "defectQty", 0))
        if defect_qty > sample_qty:
            raise AppError(ErrorCode.QTY_RULE, "不良数不能大于抽检数")
        qualified_qty = q4(get(payload, "qualifiedQty", dec(sample_qty) - dec(defect_qty)))
        if qualified_qty < 0 or qualified_qty + defect_qty > sample_qty:
            raise AppError(ErrorCode.QTY_RULE, "合格数 + 不合格数不能超过抽样数")

        items = get(payload, "items")
        key_failed = key_item_failed(items or get(payload, "inspectionItems"))
        lot_size = q4(get(payload, "lotSize") or (sampling or {}).get("lotSize") or sample_qty)
        ac, re_, aql, level, plan_id, judge_source = await self._sampling_numbers(
            payload, sampling, sample_qty, lot_size
        )
        result = str(get(payload, "result") or "").upper()
        if not result:
            # CTQ 关键项不合格时无论计数是否在 Ac 内一律判 FAIL（QM-003）
            result = "FAIL" if key_failed else aql_judge(defect_qty, ac)
        elif key_failed:
            result = "FAIL"
        names = await self._inspection_defaults(payload)
        status = str(get(payload, "status") or "ARCHIVED").upper()
        if status not in INSPECTION_STATUS:
            raise AppError(ErrorCode.ENUM_INVALID, "检验单状态不合法", detail={"field": "status"})
        row = Inspection(
            tenant_id=self.tenant_id,
            ins_no=await self.numbering.generate("inspection"),
            type=inspection_type,
            status=status,
            wo_id=get(payload, "woId"),
            wo_no=get(payload, "woNo"),
            task_id=get(payload, "taskId"),
            process_id=get(payload, "processId"),
            process_name=names["process_name"],
            product_id=get(payload, "productId"),
            product_name=names["product_name"],
            batch_no=get(payload, "batchNo"),
            sample_qty=sample_qty,
            defect_qty=defect_qty,
            qualified_qty=qualified_qty,
            result=result,
            disposal=get(payload, "disposal"),
            disposition_note=get(payload, "dispositionNote"),
            inspector_id=names["inspector_id"],
            inspector_name=names["inspector_name"],
            inspected_at=dt.datetime.now(),
            items=items,
            attachment_urls=get(payload, "attachmentUrls") or [],
            template_id=get(payload, "templateId"),
            receipt_id=get(payload, "receiptId"),
            receipt_no=get(payload, "receiptNo"),
            shipment_id=get(payload, "shipmentId"),
            shipment_no=get(payload, "shipmentNo"),
            note=get(payload, "note"),
            # ---- AQL 抽样（QM-003）----
            lot_size=lot_size,
            sampling_plan_id=plan_id,
            sampling_level=level,
            aql=aql,
            sample_size=int(sample_qty),
            ac=ac,
            re=re_,
            judgement_source=judge_source,
            gate_scope=gate_scope,
            key_failed=1 if key_failed else 0,
            concession_id=get(payload, "concessionId"),
            created_by=self.user_id,
        )
        self.session.add(row)
        await self.session.flush()
        # IF-22：检验不合格事件推送
        if result == "FAIL":
            from app.services.webhook_service import WebhookService

            await WebhookService(self.session).emit(
                "inspection.failed", entity="inspection", entity_id=row.id,
                data={
                    "insNo": row.ins_no,
                    "woNo": row.wo_no,
                    "type": row.type,
                    "defectQty": float(row.defect_qty or 0),
                },
            )
        return _inspection_out(row)

    async def _sampling_numbers(
        self,
        payload: Mapping[str, Any],
        sampling: Mapping[str, Any] | None,
        sample_qty: Any,
        lot_size: Any,
    ) -> tuple[int, int, Any, Any, Any, str]:
        """解析 ac/re：优先手填 → 方案值 → 按实际抽样数反解。"""
        manual_ac = get(payload, "ac")
        plan_id = get(payload, "samplingPlanId") or (sampling or {}).get("planId")
        level = get(payload, "samplingLevel") or (sampling or {}).get("level")
        aql = get(payload, "aql") or (sampling or {}).get("aql")
        aql = q4(aql) if aql not in (None, "") else None
        if manual_ac not in (None, ""):
            ac = int(dec(manual_ac))
            re_ = int(dec(get(payload, "re") or ac + 1))
            return ac, re_, aql, level, plan_id, str(get(payload, "judgementSource") or "MANUAL").upper()
        if sampling:
            same = int(dec(sample_qty)) == int(sampling["sampleSize"])
            if same:
                return sampling["ac"], sampling["re"], aql, level, plan_id, "AUTO"
            ac, _ = acceptance_number(int(dec(sample_qty)), float(dec(aql or 1.0)))
            return ac, ac + 1, aql, level, plan_id, "AUTO"
        if aql not in (None, ""):
            ac, _ = acceptance_number(int(dec(sample_qty)), float(dec(aql)))
            return ac, ac + 1, aql, level, plan_id, "MANUAL"
        # 无抽样方案的历史用法：Ac=0，即只要出现不良就判不合格
        return 0, 1, None, level, plan_id, "MANUAL"

    @transactional
    async def judge_inspection(self, inspection_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """待判检验单出结论：``PENDING`` → ``ARCHIVED``（QM-010）。"""
        payload = payload or {}
        row = await self.inspections.require(inspection_id, message="检验单不存在")
        transit("INSPECTION", row.status, "JUDGE")
        ac = int(row.ac or 0)
        if get(payload, "ac") not in (None, ""):
            ac = int(dec(get(payload, "ac")))
        defect_qty = q4(get(payload, "defectQty", row.defect_qty))
        if get(payload, "defectQty") is not None and defect_qty > dec(row.sample_qty):
            raise AppError(ErrorCode.QTY_RULE, "不良数不能大于抽检数")
        row.defect_qty = defect_qty
        row.qualified_qty = q4(dec(row.sample_qty) - dec(defect_qty))
        row.ac = ac
        row.re = ac + 1 if get(payload, "re") in (None, "") else int(dec(get(payload, "re")))
        key_failed = key_item_failed(get(payload, "items") or row.items)
        if get(payload, "keyFailed") is not None:
            key_failed = bool(get(payload, "keyFailed"))
        row.key_failed = 1 if key_failed else 0
        result = str(get(payload, "result") or "").upper()
        if not result:
            result = "FAIL" if key_failed else aql_judge(defect_qty, ac)
        elif key_failed:
            result = "FAIL"
        row.result = result
        if get(payload, "disposal") is not None:
            row.disposal = get(payload, "disposal")
        if get(payload, "dispositionNote") is not None:
            row.disposition_note = get(payload, "dispositionNote")
        row.judgement_source = str(get(payload, "judgementSource") or "AUTO").upper()
        row.status = "ARCHIVED"
        row.inspected_at = row.inspected_at or dt.datetime.now()
        row.closed_at = dt.datetime.now()
        await self.session.flush()
        return _inspection_out(row)

    # ---------------------------------------------------------------- 卡点建单
    async def from_receipt(self, receipt_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """按采购收货单发起 IQC 检验（QM-011）。"""
        from app.models.purchase import PurchaseReceipt, PurchaseReceiptLine

        payload = dict(payload or {})
        stmt = select(PurchaseReceipt).where(
            PurchaseReceipt.tenant_id == self.tenant_id,
            PurchaseReceipt.id == receipt_id,
            PurchaseReceipt.is_deleted == 0,
        )
        receipt = (await self.session.execute(stmt)).scalars().first()
        if receipt is None:
            raise AppError(ErrorCode.NOT_FOUND, "收货单不存在")
        lines = (
            await self.session.execute(
                select(PurchaseReceiptLine).where(
                    PurchaseReceiptLine.tenant_id == self.tenant_id,
                    PurchaseReceiptLine.receipt_id == receipt_id,
                    PurchaseReceiptLine.is_deleted == 0,
                )
            )
        ).scalars().all()
        line = lines[0] if lines else None
        payload.setdefault("type", "IQC")
        payload.setdefault("gateScope", "IQC")
        payload.setdefault("receiptId", receipt_id)
        payload.setdefault("receiptNo", receipt.receipt_no)
        if line is not None:
            payload.setdefault("productId", line.product_id)
            payload.setdefault("productName", line.product_name)
            payload.setdefault("batchNo", line.batch_no)
            payload.setdefault("lotSize", str(dec(line.qty)))
        payload.setdefault("useSampling", True)
        payload.setdefault("defectQty", 0)
        return await self.create_inspection(payload)

    async def from_shipment(self, shipment_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """按销售发货单发起 OQC 检验（QM-011）。"""
        from app.models.sales import Shipment, ShipmentLine

        payload = dict(payload or {})
        stmt = select(Shipment).where(
            Shipment.tenant_id == self.tenant_id,
            Shipment.id == shipment_id,
            Shipment.is_deleted == 0,
        )
        shipment = (await self.session.execute(stmt)).scalars().first()
        if shipment is None:
            raise AppError(ErrorCode.NOT_FOUND, "发货单不存在")
        lines = (
            await self.session.execute(
                select(ShipmentLine).where(
                    ShipmentLine.tenant_id == self.tenant_id,
                    ShipmentLine.shipment_id == shipment_id,
                    ShipmentLine.is_deleted == 0,
                )
            )
        ).scalars().all()
        line = lines[0] if lines else None
        payload.setdefault("type", "OQC")
        payload.setdefault("gateScope", "OQC")
        payload.setdefault("shipmentId", shipment_id)
        payload.setdefault("shipmentNo", getattr(shipment, "shipment_no", None))
        if line is not None:
            payload.setdefault("productId", line.product_id)
            payload.setdefault("productName", line.product_name)
            payload.setdefault("batchNo", getattr(line, "batch_no", None))
            payload.setdefault("lotSize", str(dec(getattr(line, "qty", 0))))
        payload.setdefault("useSampling", True)
        payload.setdefault("defectQty", 0)
        return await self.create_inspection(payload)

    async def from_work_order(self, wo_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """按工单发起完工检验（FQC）。"""
        from app.models.work_order import WorkOrder

        payload = dict(payload or {})
        stmt = select(WorkOrder).where(
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.id == wo_id,
            WorkOrder.is_deleted == 0,
        )
        wo = (await self.session.execute(stmt)).scalars().first()
        if wo is None:
            raise AppError(ErrorCode.NOT_FOUND, "工单不存在")
        payload.setdefault("type", "FQC")
        payload.setdefault("gateScope", "FQC")
        payload.setdefault("woId", wo.id)
        payload.setdefault("woNo", wo.wo_no)
        payload.setdefault("productId", wo.product_id)
        payload.setdefault("productName", wo.product_name)
        payload.setdefault("lotSize", str(dec(getattr(wo, "plan_qty", 0))))
        payload.setdefault("useSampling", True)
        payload.setdefault("defectQty", 0)
        return await self.create_inspection(payload)

    async def from_batch(self, batch_no: str, payload: Mapping[str, Any] | None = None) -> dict:
        """按批次号发起检验：批量取自该批次当前结存。"""
        from app.models.stock import Batch

        payload = dict(payload or {})
        stmt = (
            select(Batch)
            .where(
                Batch.tenant_id == self.tenant_id,
                Batch.batch_no == batch_no,
            )
            .order_by(Batch.id.desc())
            .limit(1)
        )
        batch = (await self.session.execute(stmt)).scalars().first()
        if batch is None:
            raise AppError(ErrorCode.NOT_FOUND, f"批次 {batch_no} 不存在")
        payload.setdefault("type", str(get(payload, "type") or "FQC"))
        payload.setdefault("batchNo", batch_no)
        payload.setdefault("productId", batch.product_id)
        payload.setdefault("lotSize", str(dec(batch.qty)))
        payload.setdefault("useSampling", True)
        payload.setdefault("defectQty", 0)
        return await self.create_inspection(payload)


    @transactional
    async def update_inspection(self, inspection_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.inspections.require(inspection_id, message="检验单不存在")
        if row.status == "VOID":
            raise AppError(ErrorCode.INVALID_STATE, "已作废的检验单不可修改")
        sample_qty = q4(get(payload, "sampleQty", row.sample_qty))
        defect_qty = q4(get(payload, "defectQty", row.defect_qty))
        if defect_qty > sample_qty:
            raise AppError(ErrorCode.QTY_RULE, "不良数不能大于抽检数")
        qualified_qty = q4(get(payload, "qualifiedQty", dec(sample_qty) - dec(defect_qty)))
        if qualified_qty < 0 or qualified_qty + defect_qty > sample_qty:
            raise AppError(ErrorCode.QTY_RULE, "合格数 + 不合格数不能超过抽样数")
        row.sample_qty = sample_qty
        row.defect_qty = defect_qty
        row.qualified_qty = qualified_qty
        row.result = str(get(payload, "result") or row.result)
        for field, column in (
            ("type", "type"),
            ("disposal", "disposal"),
            ("dispositionNote", "disposition_note"),
            ("note", "note"),
            ("batchNo", "batch_no"),
        ):
            value = get(payload, field)
            if value is not None:
                setattr(row, column, value)
        if get(payload, "items") is not None:
            row.items = get(payload, "items")
        if get(payload, "attachmentUrls") is not None:
            row.attachment_urls = get(payload, "attachmentUrls") or []
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def submit_inspection(self, inspection_id: int) -> dict:
        """草稿提交归档：``DRAFT`` → ``ARCHIVED``。"""
        row = await self.inspections.require(inspection_id, message="检验单不存在")
        if row.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿状态的检验单可以提交归档")
        row.status = "ARCHIVED"
        row.inspected_at = row.inspected_at or dt.datetime.now()
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def void_inspection(self, inspection_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.inspections.require(inspection_id, message="检验单不存在")
        if row.status == "VOID":
            raise AppError(ErrorCode.INVALID_STATE, "该检验单已作废")
        reason = str(get(payload, "reason") or "").strip()
        if not reason:
            raise AppError(
                ErrorCode.VALIDATION,
                "作废原因必填",
                detail={"field": "reason"},
                errors=[{"field": "reason", "message": "作废原因必填"}],
            )
        row.status = "VOID"
        row.voided_at = dt.datetime.now()
        row.void_reason = reason
        row.voided_by = self.user_id
        await self.session.flush()
        return serialize_row(row)

    # ================================================================ 追溯
    async def trace_batch(self, batch_no: str, *, direction: str = "BACKWARD") -> dict:
        if not batch_no:
            raise AppError(ErrorCode.MISSING_PARAM, "批次号必填", detail={"field": "batchNo"})
        links = (
            await self.traces.forward(batch_no)
            if direction == "FORWARD"
            else await self.traces.find_all(batch_no=batch_no)
        )
        from app.repositories.stock_repo import StockTxnRepo

        txns = await StockTxnRepo(self.session).find_all(batch_no=batch_no, limit=200)
        return {
            "batchNo": batch_no,
            "direction": direction,
            "links": serialize_list(links),
            "txns": serialize_list(txns),
        }

    @transactional
    async def link_trace(self, payload: Mapping[str, Any]) -> dict:
        link = TraceLink(
            tenant_id=self.tenant_id,
            product_id=int(required(payload, "productId", "物料")),
            batch_no=str(required(payload, "batchNo", "批次号")),
            src_type=get(payload, "srcType"),
            src_id=get(payload, "srcId"),
            dst_type=get(payload, "dstType"),
            dst_id=get(payload, "dstId"),
            qty=q4(get(payload, "qty", 0)),
            level=int(get(payload, "level", 1)),
            is_reverse=1 if get(payload, "isReverse") else 0,
        )
        self.session.add(link)
        await self.session.flush()
        return serialize_row(link)


__all__ = [
    "QualityService",
    "DEFECT_HANDLING",
    "DEFECT_STATUS",
    "DEFECT_SOURCE",
    "REWORK_STATUS",
    "INSPECTION_STATUS",
    "INSPECTION_DISPOSAL",
    "INSPECTION_RESULT",
]
