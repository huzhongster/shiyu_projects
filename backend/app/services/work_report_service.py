"""报工服务：录入、审批、冲销、计薪落账。

关键规则（``docs/05``）：
- ``report_qty`` 由服务端计算 = ``good_qty + defect_qty``；
- 不良明细数量之和必须等于 ``defect_qty``，否则 40019；
- 有效报工 = ``approve_status in ('NONE','APPROVED') and is_reverse = 0``；
- 累计量一律以「有效报工」重新汇总，避免增量误差。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Mapping, Sequence

from sqlalchemy import delete, func

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import Employee, Process
from app.models.org import Team
from app.models.wage import WageDetail
from app.models.work_order import WorkOrderTask
from app.models.work_report import ReportAuditLog, ReportDefect, WorkReport
from app.repositories.master_repo import (
    DefectItemRepo,
    EmployeeRepo,
    ProcessRepo,
    ProductRepo,
)
from app.repositories.production_repo import (
    ReportAuditLogRepo,
    ReportDefectRepo,
    ReportRepo,
    TaskRepo,
    WorkOrderRepo,
    counted_flag,
)
from app.repositories.system_repo import TenantRepo
from app.repositories.wage_repo import WageDetailRepo, WagePeriodRepo
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService, as_id_list, dec, get, parse_datetime, q2, q4, required
from app.services.master_service import PaySchemeService, rows_by_id
from app.services.numbering import NumberService
from app.services.pay_engine import PayInput, apply_clamp, calculate, money, split_amount
from app.services.state_machines import transit
from app.services.uom import UnitConverter

COUNTED = ("NONE", "APPROVED")

APPROVE_STATUS_LABELS = {
    "NONE": "免审计入",
    "PENDING": "待审批",
    "APPROVED": "已通过",
    "REJECTED": "已驳回",
    "REVERSED": "已冲销",
}

SOURCE_LABELS = {
    "WEB": "网页",
    "MOBILE": "移动端",
    "PDA": "PDA",
    "KIOSK": "工位机",
    "IMPORT": "导入",
    "OUTSOURCE": "委外",
    "SEED": "演示数据",
}

DEVICE_LABELS = {
    "WEB": "网页",
    "MOBILE": "移动端",
    "PDA": "PDA",
    "KIOSK": "工位机",
    "SCREEN": "大屏",
    "API": "接口",
}


class WorkReportService(BaseService):
    # 自定义字段（EAV）的实体名，与 `cf_registry.ENTITY_MODELS` 保持一致
    ENTITY_CODE = "work_report"

    def custom_fields(self):
        """自定义字段读写入口（惰性导入，避免服务间循环依赖）。"""
        from app.services.custom_field_service import CustomFieldService

        return CustomFieldService(self.session)

    def __init__(self, session) -> None:
        super().__init__(session)
        self.reports = ReportRepo(session)
        self.defects = ReportDefectRepo(session)
        self.audits = ReportAuditLogRepo(session)
        self.tasks = TaskRepo(session)
        self.orders = WorkOrderRepo(session)
        self.employees = EmployeeRepo(session)
        self.products = ProductRepo(session)
        self.processes = ProcessRepo(session)
        self.defect_items = DefectItemRepo(session)
        self.wage_details = WageDetailRepo(session)
        self.wage_periods = WagePeriodRepo(session)
        self.schemes = PaySchemeService(session)
        self.numbering = NumberService(session)
        self.uom = UnitConverter(session, self.tenant_id)

    # ------------------------------------------------------------------ 查询
    @staticmethod
    def _wants_mine(params: Mapping[str, Any]) -> bool:
        return str(get(params, "mine") or "").strip().lower() in {"1", "true", "yes", "y"}

    def _mine_params(self, params: Mapping[str, Any]) -> dict | None:
        """把 ``mine=1`` 翻译成「只看自己」的筛选条件。

        返回 ``None`` 表示当前账号既没有绑定员工也没有用户级报工记录可归属，
        调用方应当返回空列表而不是全租户数据（越权）。
        """
        scoped = {k: v for k, v in params.items() if k != "mine"}
        if self.employee_id:
            scoped["reporterId"] = self.employee_id
            return scoped
        if self.user_id:
            scoped["reporterUserId"] = self.user_id
            return scoped
        return None

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """报工列表：补审批/来源/设备标签与「是否计入」口径。"""
        scope = self.data_scope()
        if self._wants_mine(params):
            scoped = self._mine_params(params)
            if scoped is None:
                page_no = int(get(params, "page") or 1)
                size = int(get(params, "pageSize") or 20)
                return page_payload([], 0, page_no, size)
            params = scoped
            # 「只看自己」已经是收窄条件，不再叠加角色数据范围，
            # 否则历史报工（报工人与账号不同人）会被二次过滤掉，列表与首页数字不一致。
            scope = None
        result = await self.reports.paginate(params, scope=scope)
        items = serialize_list(result.items)
        await self._attach_names(items)
        for item in items:
            item["approveStatusLabel"] = APPROVE_STATUS_LABELS.get(
                str(item.get("approveStatus")), item.get("approveStatus")
            )
            item["sourceLabel"] = SOURCE_LABELS.get(str(item.get("source")), item.get("source"))
            item["deviceLabel"] = DEVICE_LABELS.get(str(item.get("device")), item.get("device"))
            item["counted"] = bool(
                counted_flag(item.get("approveStatus"), item.get("isReverse"), item.get("source"))
            )
            item["statusText"] = self._status_text(item)
        # 自定义字段投影：与工单列表一致，一次批量读，禁止逐行 N+1
        ids = [int(item["id"]) for item in items if item.get("id")]
        custom = await self.custom_fields().read_many(self.ENTITY_CODE, ids) if ids else {}
        for item in items:
            values = custom.get(int(item["id"])) if item.get("id") else None
            if values:
                item["customFields"] = dict(values)
        return page_payload(items, result.total, result.page, result.page_size)

    async def _attach_names(self, items: Sequence[dict]) -> None:
        """批量补工序名称与报工人所属班组名称（一次查询，避免 N+1）。"""
        process_ids = {item.get("processId") for item in items if item.get("processId")}
        reporter_ids = {item.get("reporterId") for item in items if item.get("reporterId")}
        processes = await rows_by_id(self.session, self.tenant_id, Process, process_ids)
        employees = await rows_by_id(self.session, self.tenant_id, Employee, reporter_ids)
        team_ids = {row.team_id for row in employees.values() if row.team_id}
        teams = await rows_by_id(self.session, self.tenant_id, Team, team_ids)
        for item in items:
            process = processes.get(item.get("processId"))  # type: ignore[arg-type]
            item["processName"] = process.name if process else None
            employee = employees.get(item.get("reporterId"))  # type: ignore[arg-type]
            team = teams.get(employee.team_id) if employee and employee.team_id else None
            item["teamName"] = team.name if team else None

    @staticmethod
    def _status_text(item: Mapping[str, Any]) -> str:
        """列表展示用的一句话状态：冲销单 > 已计入 > 待审批 > 其余按审批状态。"""
        if item.get("isReverse"):
            return "冲销单"
        if item.get("counted"):
            return "已计入"
        if item.get("approveStatus") == "PENDING":
            return "待审批"
        return str(item.get("approveStatusLabel") or "")

    async def detail(self, report_id: int) -> dict:
        report = await self.reports.require(report_id, message="报工单不存在")
        data = serialize_row(report)
        data["customFields"] = await self.read_custom_fields(self.ENTITY_CODE, report_id)
        await self._attach_names([data])
        data["defects"] = serialize_list(await self.defects.by_report(report_id))
        data["auditLogs"] = serialize_list(await self.audits.by_report(report_id))
        data["approveStatusLabel"] = APPROVE_STATUS_LABELS.get(
            report.approve_status, report.approve_status
        )
        data["sourceLabel"] = SOURCE_LABELS.get(report.source, report.source)
        data["deviceLabel"] = DEVICE_LABELS.get(str(report.device), report.device)
        data["counted"] = report.approve_status in COUNTED and not report.is_reverse
        data["statusText"] = self._status_text(data)
        return data

    async def reportable_tasks(self, params: Mapping[str, Any]) -> list[dict]:
        stmt = (
            self.tasks.query()
            .where(WorkOrderTask.status.in_(("READY", "DISPATCHED", "RUNNING")))
            .order_by(WorkOrderTask.id.asc())
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        wo_id = get(params, "woId")
        if wo_id:
            rows = [row for row in rows if row.wo_id == int(wo_id)]
        result: list[dict] = []
        for task in rows:
            wo = await self.orders.get_by_id(task.wo_id)
            if wo is None or wo.status != "RUNNING":
                continue
            if task.assignee_id and task.assignee_type == "EMPLOYEE" and self.employee_id:
                if task.assignee_id != self.employee_id:
                    continue
            _, good, _defect = await self.reports.counted_sum_by_task(task.id)
            result.append(
                {
                    "taskId": task.id,
                    "woId": task.wo_id,
                    "woNo": wo.wo_no if wo else None,
                    "productName": wo.product_name if wo else None,
                    "processId": task.process_id,
                    "processName": task.process_name_snapshot,
                    "status": task.status,
                    "planQty": float(dec(task.plan_qty)),
                    "reportedQty": good,
                    "remainingQty": float(dec(task.plan_qty) - dec(good)),
                }
            )
        return result

    async def recent(self, limit: int = 10) -> list[dict]:
        """最近的报工单（严格限本人工牌，未绑定则按报工用户兜底）。"""
        if self.employee_id:
            return serialize_list(await self.reports.recent_for_employee(self.employee_id, limit))
        if not self.user_id:
            return []
        stmt = (
            self.reports.query()
            .where(WorkReport.reporter_user_id == self.user_id)
            .order_by(WorkReport.id.desc())
            .limit(limit)
        )
        return serialize_list(list((await self.session.execute(stmt)).scalars().all()))

    async def my_wage_summary(
        self, *, employee_id: int, month_start: dt.date, today: dt.date
    ) -> dict:
        """工人端首页「今天挣了多少」：按本人报工单直接聚合（无 N+1、不越权）。"""
        mine = (
            WorkReport.reporter_id == int(employee_id),
            WorkReport.is_reverse == 0,
            WorkReport.report_date >= month_start,
            WorkReport.report_date <= today,
        )
        rows = (
            await self.session.execute(
                self.reports.query()
                .where(*mine)
                .with_only_columns(
                    WorkReport.report_date,
                    func.coalesce(func.sum(WorkReport.wage_amount), 0),
                    func.count(WorkReport.id),
                )
                .group_by(WorkReport.report_date)
            )
        ).all()
        today_amount = 0.0
        month_amount = 0.0
        report_count = 0
        for report_date, amount, count in rows:
            value = float(dec(amount))
            month_amount += value
            report_count += int(count or 0)
            if report_date == today:
                today_amount += value
        pending = (
            await self.session.execute(
                self.reports.query()
                .where(*mine, WorkReport.approve_status == "PENDING")
                .with_only_columns(func.count(WorkReport.id))
            )
        ).scalar_one()
        return {
            "today": round(today_amount, 2),
            "month": round(month_amount, 2),
            "reportCount": report_count,
            "pendingApprovals": int(pending or 0),
        }

    # ------------------------------------------------------------------ 计薪
    #: 计量维度中文名（BR-PLT-007 提示语）
    METRIC_LABELS = {
        "QTY": "数量",
        "WEIGHT": "重量",
        "LENGTH": "长度",
        "AREA": "面积",
        "TIME": "工时",
        "CYCLE": "模次",
        "POINT": "点数",
        "BATCH": "批次",
    }
    #: 直接取「合格数量」的维度（含历史默认值 ``good_qty``）
    QTY_METRICS = frozenset({"", "QTY", "GOOD_QTY"})

    async def _resolve_price(
        self, *, product_id: int | None, process_id: int | None, employee_id: int | None
    ) -> dict:
        resolved = await self.schemes.resolve(
            product_id=product_id, process_id=process_id, employee_id=employee_id
        )
        if resolved is None:
            return {"scheme": None, "tiers": [], "splits": [], "unit_price": Decimal("0")}
        scheme = resolved["scheme"]
        return {**resolved, "unit_price": dec(scheme.unit_price)}

    async def _resolve_metric(
        self,
        *,
        resolved: Mapping[str, Any],
        product_id: int | None,
        good_qty: Decimal,
        report_qty: Decimal,
        duration_min: Decimal,
        metric_qty: Any = None,
        metric_unit_id: Any = None,
        employee_id: int | None = None,
        wo_id: int | None = None,
        process_id: int | None = None,
        report_date: dt.date | None = None,
        exclude_report_id: int | None = None,
    ) -> dict:
        """解析本单的计量值与阶梯累计偏移。

        规则（PRD-15 F-PLT-001 / BR-PLT-007 / BR-PLT-024）：
        - 维度为 QTY/TIME/POINT 时直接取报工自身字段；
        - 其余维度（计重/计米/模次等）必须显式采集计量值，缺失即报错；
        - 计量单位与方案计价单位不一致时按产品换算率折算（4 位小数）；
        - 计量值与数量差异 >10% 只给 warn，不拦截。
        """
        scheme = resolved.get("scheme")
        mode = str(getattr(scheme, "metric", "") or "").strip().upper()
        scope = str(getattr(scheme, "tier_scope", "NONE") or "NONE").strip().upper()
        tier_mode = str(getattr(scheme, "tier_mode", "FLAT") or "FLAT").strip().upper()
        unit_id = getattr(scheme, "metric_unit_id", None)
        product = await self.products.get_by_id(product_id) if product_id else None
        warnings: list[str] = []

        if mode in self.QTY_METRICS:
            mode = "QTY"
            value = good_qty
        elif mode == "TIME":
            value = duration_min
        elif mode == "POINT":
            value = report_qty
        else:
            if metric_qty in (None, ""):
                raise AppError(
                    ErrorCode.MISSING_PARAM,
                    f"该计价方案按「{self.METRIC_LABELS.get(mode, mode)}」计价，请填写计量值",
                    detail={"field": "metricQty", "metric": mode},
                )
            value = q4(dec(metric_qty))
            if value <= 0:
                raise AppError(
                    ErrorCode.QTY_RULE, "计量值必须大于 0", detail={"field": "metricQty"}
                )
            source_unit = (
                int(metric_unit_id) if metric_unit_id not in (None, "") else unit_id
            )
            if unit_id and source_unit and int(source_unit) != int(unit_id) and product is not None:
                value = await self.uom.convert_to(
                    product, value, from_unit_id=int(source_unit), to_unit_id=int(unit_id)
                )
            if good_qty > 0:
                diff = abs(value - good_qty) / good_qty
                if diff > Decimal("0.1"):
                    warnings.append(
                        f"数量与{self.METRIC_LABELS.get(mode, mode)}不匹配"
                        f"（差异 {float(diff) * 100:.1f}%）"
                    )

        unit_name = None
        if unit_id is None and product is not None:
            unit_id = product.unit_id
            unit_name = getattr(product, "unit_name", None)
        elif unit_id is not None and product is not None:
            try:
                unit_name = (await self.uom.spec(product, int(unit_id))).name
            except AppError:
                unit_name = None

        offset = Decimal("0")
        if scheme is not None and scope != "NONE" and employee_id:
            offset = await self.reports.counted_metric_sum(
                employee_id=employee_id,
                report_date=report_date if scope == "DAY" else None,
                period_month=(
                    report_date.strftime("%Y-%m")
                    if scope == "MONTH" and report_date is not None
                    else None
                ),
                wo_id=wo_id if scope in ("ORDER", "BATCH") else None,
                process_id=process_id if scope == "BATCH" else None,
                exclude_id=exclude_report_id,
            )

        return {
            "mode": mode,
            "value": q4(value),
            "unitId": unit_id,
            "unitName": unit_name,
            "scope": scope,
            "tierMode": tier_mode,
            "offset": offset,
            "warnings": warnings,
        }

    def _compute(
        self,
        *,
        resolved: Mapping[str, Any],
        good_qty: Decimal,
        defect_qty: Decimal,
        report_qty: Decimal,
        duration_min: Decimal,
        expression: str | None,
        metric: Mapping[str, Any] | None = None,
    ) -> tuple[Decimal, dict, Decimal]:
        scheme = resolved.get("scheme")
        template = getattr(scheme, "template", None) or "PIECE"
        expression = expression or getattr(scheme, "expression", None)
        metric = metric or {}
        payload = PayInput(
            good_qty=good_qty,
            defect_qty=defect_qty,
            report_qty=report_qty,
            duration_min=duration_min,
            point_qty=q2(report_qty),
            metric_value=dec(metric.get("value", good_qty)),
            unit_price=dec(resolved.get("unit_price")),
            template=template,
            expression=expression,
            tiers=resolved.get("tiers") or (),
            defect_pricing=getattr(scheme, "defect_pricing", "ZERO") or "ZERO",
            rework_pricing=getattr(scheme, "rework_pricing", "ZERO") or "ZERO",
            metric=str(metric.get("mode") or ""),
            metric_unit_id=metric.get("unitId"),
            tier_scope=str(metric.get("scope") or "NONE"),
            tier_mode=str(metric.get("tierMode") or "FLAT"),
            tier_offset=dec(metric.get("offset", 0)),
        )
        result = calculate(payload)
        amount = apply_clamp(
            result.amount,
            getattr(scheme, "min_amount", None),
            getattr(scheme, "max_amount", None),
        )
        tier_applied = None
        if result.tier_min_qty is not None:
            tier_applied = {
                "scope": payload.tier_scope,
                "mode": payload.tier_mode,
                "offset": float(payload.tier_offset),
                "tierMin": float(result.tier_min_qty),
                "tierPrice": float(result.breakdown.get("tierPrice") or 0),
            }
        snapshot = {
            "schemeId": getattr(scheme, "id", None),
            "schemeName": getattr(scheme, "name", None),
            "template": template,
            "expression": expression,
            **result.breakdown,
            "tierApplied": tier_applied,
        }
        return amount, snapshot, result.unit_price

    # ------------------------------------------------------------------ 新增
    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        client_uuid = get(payload, "clientUuid")
        if client_uuid:
            existing = await self.reports.by_uuid(str(client_uuid))
            if existing is not None:
                # 幂等命中：不新增、不改产量，只把首次结果回给客户端
                replay = await self.detail(existing.id)
                replay["duplicated"] = True
                return replay

        task_id = int(required(payload, "taskId", "工序任务"))
        task = await self.tasks.require(task_id, message="工序任务不存在", for_update=True)
        wo = await self.orders.require(task.wo_id, message="工单不存在")
        if wo.status != "RUNNING":
            raise AppError(ErrorCode.INVALID_STATE, "工单未开工，不能报工")
        if task.status in ("PENDING", "READY"):
            task.status = transit("task", task.status, "DISPATCH") if task.status == "PENDING" else transit(
                "task", task.status, "START"
            )
            if task.status == "DISPATCHED":
                task.status = transit("task", task.status, "START")
        if await self.wage_periods.is_locked(dt.date.today().strftime("%Y-%m")):
            raise AppError(ErrorCode.PERIOD_LOCKED, "当月工资期间已锁定，不能新增报工")

        good_qty = dec(get(payload, "goodQty", 0))
        defect_qty = dec(get(payload, "defectQty", 0))
        report_qty = q2(good_qty + defect_qty)
        if report_qty <= 0:
            raise AppError(ErrorCode.QTY_RULE, "报工数量必须大于 0")
        if good_qty < 0 or defect_qty < 0:
            raise AppError(ErrorCode.QTY_RULE, "合格数、不良数不能为负数")

        # 录入单位换算（BR-PLT-024）：报工按录入单位填写，落库统一为主单位
        product = await self.products.get_by_id(wo.product_id)
        conv: dict[str, Any] = {}
        if get(payload, "unitId") not in (None, "") and product is not None:
            conv = await self.uom.snapshot(
                product, q2(good_qty + defect_qty), int(get(payload, "unitId"))
            )
            rate = dec(conv["unit_rate_snapshot"])
            good_qty = q4(good_qty * rate)
            defect_qty = q4(defect_qty * rate)
            report_qty = q2(good_qty + defect_qty)
        elif product is not None and product.unit_id:
            conv = {
                "qty": report_qty,
                "unit_id": product.unit_id,
                "unit_name": getattr(product, "unit_name", None),
                "input_qty": report_qty,
                "input_unit_id": product.unit_id,
                "input_unit_name": getattr(product, "unit_name", None),
                "unit_rate_snapshot": Decimal("1"),
            }

        defect_lines = await self._normalize_defects(
            get(payload, "defectItems") or get(payload, "defects") or [], defect_qty
        )

        remaining = dec(task.plan_qty) - dec((await self.reports.counted_sum_by_task(task_id))[1])
        if good_qty > remaining:
            if settings.over_report_policy == "BLOCK":
                raise AppError(
                    ErrorCode.REPORT_QTY_EXCEEDED,
                    "报工数量超过剩余可报工数量",
                    detail={"remaining": float(remaining), "requested": float(good_qty)},
                )
            process = await self.processes.get_by_id(task.process_id)
            allow = getattr(process, "allow_over_report", 0) if process else 0
            if settings.over_report_policy == "WARN" and not allow:
                # WARN 策略：允许落库，但记录标记供看板提示
                pass

        reporter = await self._resolve_reporter(payload)
        start_at = parse_datetime(get(payload, "startAt"), "开始时间")
        end_at = parse_datetime(get(payload, "endAt"), "结束时间") or dt.datetime.now()
        if start_at and end_at and end_at < start_at:
            raise AppError(ErrorCode.DATE_RANGE, "结束时间不能早于开始时间")
        duration = q2(dec(get(payload, "durationMin", 0)))
        if not duration and start_at:
            duration = q2(dec((end_at - start_at).total_seconds() / 60))
        report_date = (end_at or dt.datetime.now()).date()

        resolved = await self._resolve_price(
            product_id=wo.product_id, process_id=task.process_id, employee_id=reporter["id"]
        )
        metric = await self._resolve_metric(
            resolved=resolved,
            product_id=wo.product_id,
            good_qty=good_qty,
            report_qty=report_qty,
            duration_min=duration,
            metric_qty=(
                get(payload, "metricQty")
                if get(payload, "metricQty") not in (None, "")
                else get(payload, "metricValue")
            ),
            metric_unit_id=get(payload, "metricUnitId"),
            employee_id=reporter["id"],
            wo_id=wo.id,
            process_id=task.process_id,
            report_date=report_date,
        )
        amount, snapshot, unit_price = self._compute(
            resolved=resolved,
            good_qty=good_qty,
            defect_qty=defect_qty,
            report_qty=report_qty,
            duration_min=duration,
            expression=get(payload, "expression"),
            metric=metric,
        )
        price_missing = 1 if resolved.get("scheme") is None and not unit_price else 0

        process = await self.processes.get_by_id(task.process_id)
        need_approve = bool(getattr(process, "require_approve", 0)) or settings.report_approve_required
        status = "PENDING" if need_approve else "NONE"

        # E-SOP 门禁（BR-QC-030）：工序要求先阅读 SOP 时，未确认阅读不允许报工
        if int(getattr(process, "require_sop", 0) or 0) == 1 and not get(payload, "sopAcknowledged"):
            from app.services.sop_service import SopService

            sop = SopService(self.session)
            gate = await sop.gate(process_id=task.process_id, product_id=wo.product_id)
            if gate["required"]:
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    await sop.missing_message(
                        process_id=task.process_id, product_id=wo.product_id
                    ),
                    detail=gate,
                )

        # 首件检验卡点（QM-008）：工序要求首检时，第二笔及以后的报工必须先有合格首检
        if int(getattr(process, "require_first_inspection", 0) or 0) == 1:
            submitted = await self.reports.submitted_count_by_task(task.id)
            if submitted > 0:
                from app.services.qc_gate_service import override_from, require_gate

                await require_gate(
                    self.session,
                    scope="FIRST",
                    tenant_id=self.tenant_id,
                    wo_id=wo.id,
                    product_id=wo.product_id,
                    override_reason=override_from(payload),
                )

        report = self.reports.new(
            report_no=await self.numbering.generate("work_report"),
            wo_id=wo.id,
            wo_no=wo.wo_no,
            task_id=task.id,
            process_id=task.process_id,
            product_id=wo.product_id,
            reporter_id=reporter["id"],
            reporter_name=reporter["name"],
            reporter_user_id=self.user_id,
            report_qty=report_qty,
            good_qty=good_qty,
            defect_qty=defect_qty,
            defect_items=[item["dict"] for item in defect_lines],
            start_at=start_at,
            end_at=end_at,
            duration_min=duration,
            pricing_type=str(getattr(resolved.get("scheme"), "template", "PIECE") or "PIECE"),
            unit_price=unit_price,
            point_qty=q2(report_qty),
            metric_value=metric["value"],
            metric_unit_id=metric.get("unitId"),
            metric_unit_name=metric.get("unitName"),
            report_date=report_date,
            input_qty=dec(conv.get("input_qty", report_qty)),
            input_unit_id=conv.get("input_unit_id"),
            input_unit_name=conv.get("input_unit_name"),
            unit_rate_snapshot=dec(conv.get("unit_rate_snapshot", 1)),
            wage_amount=amount,
            pay_snapshot=snapshot,
            price_missing=price_missing,
            approve_status=status,
            is_counted=counted_flag(status, 0, str(get(payload, "source", "WEB"))),
            source=str(get(payload, "source", "WEB")),
            device=self.ctx.device,
            device_id=(
                int(get(payload, "deviceId")) if get(payload, "deviceId") not in (None, "") else None
            ),
            client_uuid=str(client_uuid) if client_uuid else None,
        )
        await self.session.flush()
        for item in defect_lines:
            self.session.add(
                ReportDefect(
                    tenant_id=self.tenant_id,
                    report_id=report.id,
                    defect_item_id=item["item"].id,
                    defect_item_name=item["item"].name,
                    qty=item["qty"],
                    responsibility=item["item"].responsibility,
                )
            )
        await self._audit(report, "SUBMIT", None, status, get(payload, "remark"))
        await self._split_wage(report, resolved)
        await self.session.flush()
        await self._recount(task, wo)
        await self._apply_wage(report, sign=1)
        await self.session.flush()
        # 自定义字段：新建时按必填校验写入（缺省=不提交，{} = 显式清空）
        await self.write_custom_fields(
            self.ENTITY_CODE, report.id, payload, enforce_required=True
        )
        created = await self.detail(report.id)
        created["duplicated"] = False
        if metric.get("warnings"):
            created["warnings"] = list(metric["warnings"])
        return created

    async def _split_wage(self, report: WorkReport, resolved: Mapping[str, Any]) -> None:
        splits = resolved.get("splits") or []
        if len(splits) <= 1:
            return
        amounts = split_amount(dec(report.wage_amount), [row.ratio for row in splits])
        report.pay_snapshot = {**(report.pay_snapshot or {}), "allocations": [
            {"employeeId": row.employee_id, "ratio": float(dec(row.ratio)), "amount": float(amount)}
            for row, amount in zip(splits, amounts)
        ]}

    async def _normalize_defects(
        self, items: Sequence[Mapping[str, Any]], defect_qty: Decimal
    ) -> list[dict]:
        if not items:
            if defect_qty > 0:
                raise AppError(
                    ErrorCode.DEFECT_SUM_MISMATCH,
                    "存在不良数量时必须填写不良明细",
                    detail={"defectQty": float(defect_qty), "sum": 0},
                )
            return []
        catalog = {row.id: row for row in await self.defect_items.find_all()}
        result: list[dict] = []
        total = Decimal("0")
        for item in items:
            defect_item_id = get(item, "defectItemId") or get(item, "id")
            if not defect_item_id:
                raise AppError(ErrorCode.MISSING_PARAM, "不良明细缺少 defectItemId")
            defect_item = catalog.get(int(defect_item_id))
            if defect_item is None:
                raise AppError(ErrorCode.VALIDATION, f"不良项不存在：{defect_item_id}")
            qty_value = dec(get(item, "qty", 0))
            if qty_value <= 0:
                raise AppError(ErrorCode.QTY_RULE, "不良明细数量必须大于 0")
            total += qty_value
            result.append(
                {
                    "item": defect_item,
                    "qty": q4(qty_value),
                    "dict": {"defectItemId": defect_item.id, "qty": float(qty_value)},
                }
            )
        if q4(total) != q4(defect_qty):
            raise AppError(
                ErrorCode.DEFECT_SUM_MISMATCH,
                "不良明细数量之和与不良数量不一致",
                detail={"defectQty": float(defect_qty), "sum": float(total)},
            )
        return result

    async def _resolve_reporter(self, payload: Mapping[str, Any]) -> dict:
        reporter_id = get(payload, "reporterId") or self.employee_id
        if reporter_id:
            employee = await self.employees.get_by_id(int(reporter_id))
            if employee is not None:
                return {"id": employee.id, "name": employee.name}
        # 管理员代报工且未绑定员工：使用当前用户兜底
        if not self.employee_id:
            raise AppError(
                ErrorCode.MISSING_PARAM, "请指定报工员工", detail={"field": "reporterId"}
            )
        employee = await self.employees.require(self.employee_id, message="员工不存在")
        return {"id": employee.id, "name": employee.name}

    async def _audit(
        self,
        report: WorkReport,
        action: str,
        from_status: str | None,
        to_status: str | None,
        reason: str | None = None,
    ) -> None:
        self.session.add(
            ReportAuditLog(
                tenant_id=self.tenant_id,
                report_id=report.id,
                action=action,
                from_status=from_status,
                to_status=to_status,
                operator_id=self.user_id,
                reason=(str(reason)[:255] if reason else None),
            )
        )

    # ------------------------------------------------------------------ 累计
    async def _recount(self, task: WorkOrderTask, wo) -> None:
        _rq, good, defect = await self.reports.counted_sum_by_task(task.id)
        task.good_qty = q2(dec(good))
        task.defect_qty = q2(dec(defect))
        if dec(good) >= dec(task.plan_qty) > 0 and task.status in ("RUNNING", "DISPATCHED", "READY"):
            task.status = transit("task", task.status, "FINISH") if task.status == "RUNNING" else task.status
            task.actual_end_at = task.actual_end_at or dt.datetime.now()
            if task.status == "DONE":
                await self.session.flush()
                await self._advance_next(task)
        wo_good = q2(dec((await self.reports.counted_sum_by_wo(wo.id))[1]))
        wo_defect = q2(dec((await self.reports.counted_sum_by_wo(wo.id))[2]))
        wo.output_qty_total = q2(dec((await self.reports.counted_sum_by_last_step(wo.id))[1]))
        wo.good_qty_total = wo_good
        wo.defect_qty_total = wo_defect
        wo.report_count = await self.reports.count_by_wo(wo.id)
        await self.session.flush()
        await self._maybe_auto_receive(wo.id)

    async def _advance_next(self, task: WorkOrderTask) -> None:
        """报工把工序自动做完后，唤醒后继工序（与 ``TaskService._advance_next`` 一致）。"""
        from app.services.task_service import TaskService

        try:
            await TaskService(self.session)._advance_next(task)
        except AppError:
            return

    async def _maybe_auto_receive(self, wo_id: int) -> None:
        """末道工序报工完成 → 自动生成完工入库单 + 成品批次（WM-009）。

        入库属于**附带收益**：缺成品仓、批次能力未开、库存写入失败都不应该让报工失败，
        因此这里只吞业务异常；其余异常照常抛出（便于发现真正的 bug）。
        """
        from app.services.work_order_service import WorkOrderService

        try:
            await WorkOrderService(self.session).maybe_auto_receive(wo_id)
        except AppError:
            return

    async def _apply_wage(self, report: WorkReport, *, sign: int) -> None:
        if not report.reporter_id:
            return
        work_date = (report.end_at or report.created_at or dt.datetime.now()).date()
        detail = await self.wage_details.by_key(report.reporter_id, work_date)
        if detail is None:
            detail = WageDetail(
                tenant_id=self.tenant_id,
                employee_id=report.reporter_id,
                employee_name=report.reporter_name,
                work_date=work_date,
                period_month=work_date.strftime("%Y-%m"),
                piece_qty=Decimal("0"),
                piece_amount=Decimal("0"),
                time_minutes=Decimal("0"),
                time_amount=Decimal("0"),
                point_qty=Decimal("0"),
                point_amount=Decimal("0"),
                metric_value=Decimal("0"),
                adjust_amount=Decimal("0"),
                deduct_amount=Decimal("0"),
                round_adjust=Decimal("0"),
                total_amount=Decimal("0"),
                report_count=0,
            )
            self.session.add(detail)
            await self.session.flush()
        if detail.locked:
            raise AppError(ErrorCode.PERIOD_LOCKED, "该日期工资已锁定，不能变更报工")
        amount = money(dec(report.wage_amount) * sign)
        if report.pricing_type == "TIME":
            detail.time_minutes = q2(dec(detail.time_minutes) + dec(report.duration_min) * sign)
            detail.time_amount = money(dec(detail.time_amount) + amount)
        elif report.pricing_type == "POINT":
            detail.point_qty = q2(dec(detail.point_qty) + dec(report.point_qty) * sign)
            detail.point_amount = money(dec(detail.point_amount) + amount)
        else:
            detail.piece_qty = q2(dec(detail.piece_qty) + dec(report.good_qty) * sign)
            detail.piece_amount = money(dec(detail.piece_amount) + amount)
        detail.metric_value = q2(dec(detail.metric_value) + dec(report.metric_value) * sign)
        detail.report_count = int(detail.report_count or 0) + sign
        # BR-PLT-008：把命中的阶梯与累计口径快照留痕，便于对账时复现定价
        tier_applied = (report.pay_snapshot or {}).get("tierApplied")
        if sign > 0 and tier_applied:
            detail.tier_applied = tier_applied
        detail.total_amount = money(
            dec(detail.piece_amount)
            + dec(detail.time_amount)
            + dec(detail.point_amount)
            + dec(detail.adjust_amount)
            - dec(detail.deduct_amount)
            + dec(detail.round_adjust)
        )

    # ------------------------------------------------------------------ 审批
    async def _load_for_approve(self, report_id: int) -> WorkReport:
        report = await self.reports.require(report_id, message="报工单不存在", for_update=True)
        if report.is_reverse:
            raise AppError(ErrorCode.RULE_VIOLATION, "冲销单不允许审批")
        return report

    @transactional
    async def submit(self, report_id: int) -> dict:
        report = await self._load_for_approve(report_id)
        if report.approve_status != "PENDING":
            raise AppError(ErrorCode.INVALID_STATE, "仅待审批报工单允许提交")
        return await self.detail(report_id)

    @transactional
    async def approve(self, report_id: int, payload: Mapping[str, Any]) -> dict:
        report = await self._load_for_approve(report_id)
        await self._ensure_can_approve(report)
        before = report.approve_status
        if before == "APPROVED":
            return await self.detail(report_id)
        report.approve_status = transit("report", before, "APPROVE")
        report.approver_id = self.employee_id or self.user_id
        report.approver_name = (await self.employees.get_by_id(self.employee_id)).name if self.employee_id else None
        report.approved_at = dt.datetime.now()
        report.is_counted = counted_flag(report.approve_status, report.is_reverse, report.source)
        await self._audit(report, "APPROVE", before, report.approve_status, get(payload, "remark"))
        await self.session.flush()
        task = await self.tasks.require(report.task_id, message="工序任务不存在")
        wo = await self.orders.require(report.wo_id, message="工单不存在")
        await self._recount(task, wo)
        return await self.detail(report_id)

    async def _ensure_can_approve(self, report: WorkReport) -> None:
        if self.ctx.is_admin or self.ctx.has("work_report:approve"):
            return
        raise AppError(
            ErrorCode.FORBIDDEN_PERMISSION,
            "没有报工审批权限",
            detail={"required": ["work_report:approve"]},
        )

    @transactional
    async def reject(self, report_id: int, payload: Mapping[str, Any]) -> dict:
        report = await self._load_for_approve(report_id)
        await self._ensure_can_approve(report)
        reason = get(payload, "reason") or get(payload, "rejectReason")
        if not reason:
            raise AppError(ErrorCode.MISSING_PARAM, "驳回原因必填", detail={"field": "reason"})
        before = report.approve_status
        if before != "PENDING":
            raise AppError(ErrorCode.INVALID_STATE, "仅待审批报工单允许驳回")
        report.approve_status = transit("report", before, "REJECT")
        report.reject_reason = str(reason)[:255]
        report.is_counted = counted_flag(report.approve_status, report.is_reverse, report.source)
        await self._audit(report, "REJECT", before, report.approve_status, reason)
        if before in COUNTED:
            await self._apply_wage(report, sign=-1)
        await self.session.flush()
        task = await self.tasks.require(report.task_id, message="工序任务不存在")
        wo = await self.orders.require(report.wo_id, message="工单不存在")
        await self._recount(task, wo)
        return await self.detail(report_id)

    @transactional
    async def batch_approve(self, payload: Mapping[str, Any]) -> dict:
        ids = as_id_list(get(payload, "ids"))
        if not ids:
            raise AppError(ErrorCode.MISSING_PARAM, "请选择报工单", detail={"field": "ids"})
        success: list[int] = []
        failed: list[dict] = []
        for report_id in ids:
            try:
                await self.approve(report_id, payload)
                success.append(report_id)
            except AppError as exc:
                failed.append({"id": report_id, "code": int(exc.code), "message": exc.message})
        return {"success": success, "failed": failed}

    # ------------------------------------------------------------------ 冲销
    @transactional
    async def reverse(self, report_id: int, payload: Mapping[str, Any]) -> dict:
        report = await self.reports.require(report_id, message="报工单不存在", for_update=True)
        if report.is_reverse:
            raise AppError(ErrorCode.REPORT_ALREADY_REVERSED, "该单据为冲销单，不能再次冲销")
        if report.reversed_by:
            raise AppError(ErrorCode.REPORT_ALREADY_REVERSED, "该报工单已冲销")
        reason_code = get(payload, "reasonCode") or get(payload, "reverseReasonCode")
        reason = get(payload, "reason") or get(payload, "reverseReason")
        if not reason and not reason_code:
            raise AppError(ErrorCode.MISSING_PARAM, "冲销原因必填", detail={"field": "reason"})
        work_date = (report.end_at or report.created_at or dt.datetime.now()).date()
        if await self.wage_periods.is_locked(work_date.strftime("%Y-%m")) or report.wage_locked:
            raise AppError(ErrorCode.PERIOD_LOCKED, "工资期间已锁定，不能冲销")

        counted_before = report.approve_status in COUNTED
        if counted_before:
            await self._apply_wage(report, sign=-1)
        report.approve_status = transit("report", report.approve_status, "REVERSE")
        report.is_counted = counted_flag(report.approve_status, 1, report.source)
        report.reversed_by = self.user_id
        report.reverse_reason_code = str(reason_code)[:32] if reason_code else None

        negative = self.reports.new(
            report_no=await self.numbering.generate("work_report"),
            wo_id=report.wo_id,
            wo_no=report.wo_no,
            task_id=report.task_id,
            process_id=report.process_id,
            product_id=report.product_id,
            reporter_id=report.reporter_id,
            reporter_name=report.reporter_name,
            reporter_user_id=self.user_id,
            report_qty=q2(-dec(report.report_qty)),
            good_qty=q2(-dec(report.good_qty)),
            defect_qty=q2(-dec(report.defect_qty)),
            start_at=report.start_at,
            end_at=report.end_at,
            duration_min=q2(-dec(report.duration_min)),
            pricing_type=report.pricing_type,
            unit_price=report.unit_price,
            point_qty=q2(-dec(report.point_qty)),
            metric_value=q2(-dec(report.metric_value)),
            metric_unit_id=report.metric_unit_id,
            metric_unit_name=report.metric_unit_name,
            report_date=report.report_date,
            input_qty=(q4(-dec(report.input_qty)) if report.input_qty is not None else None),
            input_unit_id=report.input_unit_id,
            input_unit_name=report.input_unit_name,
            unit_rate_snapshot=dec(report.unit_rate_snapshot or 1),
            wage_amount=money(-dec(report.wage_amount)),
            pay_snapshot={**(report.pay_snapshot or {}), "reverseOf": report.report_no},
            approve_status="NONE",
            is_counted=counted_flag("NONE", 1),
            is_reverse=1,
            reverses_id=report.id,
            reverse_reason=str(reason)[:255] if reason else None,
            reverse_reason_code=report.reverse_reason_code,
            source=str(get(payload, "source", "WEB")),
        )
        await self.session.flush()
        report.reverses_id = None
        await self._audit(negative, "REVERSE", report.approve_status, "REVERSED", reason)
        await self._apply_wage(negative, sign=1)
        task = await self.tasks.require(report.task_id, message="工序任务不存在")
        wo = await self.orders.require(report.wo_id, message="工单不存在")
        await self._recount(task, wo)
        return await self.detail(negative.id)

    # ------------------------------------------------------------------ 辅助能力
    @transactional
    async def update(self, report_id: int, payload: Mapping[str, Any]) -> dict:
        report = await self.reports.require(report_id, message="报工单不存在", for_update=True)
        if report.is_reverse:
            raise AppError(ErrorCode.RULE_VIOLATION, "冲销单不允许修改")
        if report.approve_status == "APPROVED":
            raise AppError(ErrorCode.REPORT_APPROVED_LOCKED, "已审批报工单不允许修改")
        created = report.created_at or dt.datetime.now()
        if (dt.datetime.now() - created).days > settings.edit_window_days:
            raise AppError(
                ErrorCode.FIELD_NOT_EDITABLE,
                f"超出 {settings.edit_window_days} 天可编辑窗口",
            )
        old = (dec(report.good_qty), dec(report.defect_qty), dec(report.wage_amount))
        if dec(report.wage_amount) and report.approve_status in COUNTED:
            await self._apply_wage(report, sign=-1)
        good_qty = dec(get(payload, "goodQty", report.good_qty))
        defect_qty = dec(get(payload, "defectQty", report.defect_qty))
        if good_qty < 0 or defect_qty < 0:
            raise AppError(ErrorCode.QTY_RULE, "数量不能为负数")
        defect_lines = await self._normalize_defects(
            get(payload, "defectItems") or [], defect_qty
        )
        report.good_qty = q2(good_qty)
        report.defect_qty = q2(defect_qty)
        report.report_qty = q2(good_qty + defect_qty)
        report.defect_items = [item["dict"] for item in defect_lines]
        if get(payload, "startAt") is not None:
            report.start_at = parse_datetime(get(payload, "startAt"))
        if get(payload, "endAt") is not None:
            report.end_at = parse_datetime(get(payload, "endAt"))
        resolved = await self._resolve_price(
            product_id=report.product_id, process_id=report.process_id, employee_id=report.reporter_id
        )
        report_date = report.report_date or (
            report.end_at or report.created_at or dt.datetime.now()
        ).date()
        metric = await self._resolve_metric(
            resolved=resolved,
            product_id=report.product_id,
            good_qty=dec(report.good_qty),
            report_qty=dec(report.report_qty),
            duration_min=dec(report.duration_min),
            metric_qty=(
                get(payload, "metricQty")
                if get(payload, "metricQty") not in (None, "")
                else (get(payload, "metricValue") or report.metric_value)
            ),
            metric_unit_id=get(payload, "metricUnitId") or report.metric_unit_id,
            employee_id=report.reporter_id,
            wo_id=report.wo_id,
            process_id=report.process_id,
            report_date=report_date,
            exclude_report_id=report.id,
        )
        amount, snapshot, unit_price = self._compute(
            resolved=resolved,
            good_qty=report.good_qty,
            defect_qty=report.defect_qty,
            report_qty=report.report_qty,
            duration_min=dec(report.duration_min),
            expression=get(payload, "expression"),
            metric=metric,
        )
        report.wage_amount = amount
        report.unit_price = unit_price
        report.pay_snapshot = snapshot
        report.metric_value = metric["value"]
        report.metric_unit_id = metric.get("unitId")
        report.metric_unit_name = metric.get("unitName")
        report.report_date = report_date
        await self.session.execute(
            delete(ReportDefect).where(
                ReportDefect.tenant_id == self.tenant_id, ReportDefect.report_id == report_id
            )
        )
        for item in defect_lines:
            self.session.add(
                ReportDefect(
                    tenant_id=self.tenant_id,
                    report_id=report.id,
                    defect_item_id=item["item"].id,
                    defect_item_name=item["item"].name,
                    qty=item["qty"],
                    responsibility=item["item"].responsibility,
                )
            )
        await self._audit(report, "UPDATE", report.approve_status, report.approve_status)
        await self._apply_wage(report, sign=1)
        await self.session.flush()
        task = await self.tasks.require(report.task_id, message="工序任务不存在")
        wo = await self.orders.require(report.wo_id, message="工单不存在")
        await self._recount(task, wo)
        # 自定义字段：已提交则覆盖，未提交（None）保持原值
        await self.write_custom_fields(self.ENTITY_CODE, report.id, payload)
        _ = old
        return await self.detail(report_id)

    @transactional
    async def delete(self, report_id: int) -> dict:
        report = await self.reports.require(report_id, message="报工单不存在", for_update=True)
        if report.approve_status == "APPROVED" or report.is_reverse:
            raise AppError(ErrorCode.REPORT_APPROVED_LOCKED, "已审批或冲销类报工单不允许删除")
        if report.approve_status in COUNTED:
            await self._apply_wage(report, sign=-1)
        report.is_counted = counted_flag(report.approve_status, report.is_reverse, report.source)
        await self.reports.soft_delete(report)
        # 手工删除路径易漏：不清 EAV 会留下孤儿值，按自定义字段做的统计/报表
        # 就会把已删除的报工单算进来
        await self.clear_custom_fields(self.ENTITY_CODE, report_id)
        task = await self.tasks.require(report.task_id, message="工序任务不存在")
        wo = await self.orders.require(report.wo_id, message="工单不存在")
        await self._recount(task, wo)
        return {"success": True, "id": report_id}

    @transactional
    async def mark_sop_viewed(self, report_id: int) -> dict:
        report = await self.reports.require(report_id, message="报工单不存在")
        report.sop_viewed_at = dt.datetime.now()
        await self.session.flush()
        return {"success": True, "sopViewedAt": report.sop_viewed_at}

    async def preview(self, payload: Mapping[str, Any]) -> dict:
        task_id = int(required(payload, "taskId", "工序任务"))
        task = await self.tasks.require(task_id, message="工序任务不存在")
        wo = await self.orders.require(task.wo_id, message="工单不存在")
        good_qty = dec(get(payload, "goodQty", 0))
        defect_qty = dec(get(payload, "defectQty", 0))
        report_qty = q2(good_qty + defect_qty)
        reporter = await self._resolve_reporter(payload)
        resolved = await self._resolve_price(
            product_id=wo.product_id, process_id=task.process_id, employee_id=reporter["id"]
        )
        amount, snapshot, _unit = self._compute(
            resolved=resolved,
            good_qty=good_qty,
            defect_qty=defect_qty,
            report_qty=report_qty,
            duration_min=dec(get(payload, "durationMin", 0)),
            expression=get(payload, "expression"),
        )
        remaining = dec(task.plan_qty) - dec((await self.reports.counted_sum_by_task(task_id))[1])
        return {
            "reportQty": float(report_qty),
            "wageAmount": float(amount),
            "priceMissing": resolved.get("scheme") is None,
            "remainingQty": float(remaining),
            "overReport": good_qty > remaining,
            "paySnapshot": snapshot,
        }

    async def scan(self, code: str) -> dict:
        from app.core.security import parse_qr_payload

        kind, tenant_code, business_code = parse_qr_payload(code)
        tenant = await TenantRepo(self.session).get_by_id(self.tenant_id)
        if tenant is not None and tenant.code != tenant_code:
            # 跨租户二维码：不暴露存在性
            raise AppError(ErrorCode.NOT_FOUND, "工单不存在", detail={"code": business_code})
        if kind == "WO":
            wo = await self.orders.by_no(business_code)
            if wo is None:
                raise AppError(ErrorCode.NOT_FOUND, "工单不存在",
                               detail={"code": business_code})
            tasks = await self.tasks.by_wo(wo.id)
            return {
                "type": "WORK_ORDER",
                "workOrder": serialize_row(wo),
                "tasks": serialize_list(tasks),
            }
        if kind == "EMP":
            employee = await self.employees.by_no(business_code)
            if employee is None:
                raise AppError(ErrorCode.NOT_FOUND, "员工不存在",
                               detail={"code": business_code})
            return {"type": "EMPLOYEE", "employee": serialize_row(employee)}
        raise AppError(ErrorCode.VALIDATION, "无法识别的二维码")


__all__ = ["WorkReportService", "COUNTED"]
