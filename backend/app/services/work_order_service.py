"""生产工单服务。"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping, Sequence

from sqlalchemy import func, select, update

from app.core.constants import LABELS, label
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.org import User
from app.models.work_order import WorkOrder, WorkOrderTask
from app.repositories.master_repo import (
    BomRepo,
    CustomerRepo,
    EmployeeRepo,
    ProcessRepo,
    ProductRepo,
    RouteRepo,
    WarehouseRepo,
)
from app.repositories.system_repo import TeamRepo
from app.repositories.production_repo import (
    DispatchRecordRepo,
    ReportRepo,
    TaskRepo,
    WorkOrderRepo,
)
from app.schemas.serializer import page_payload, serialize_list, serialize_row, to_camel
from app.services.base import BaseService, as_id_list, dec, get, parse_datetime, q2, required
from app.services.custom_field_service import CustomFieldService
from app.services.master_service import rows_by_id
from app.services.numbering import NumberService
from app.services.state_machines import allowed_events, can, transit

STATUS_LABELS = {
    # 文案唯一来源是 `constants.LABELS`（PRD §15.2），这里只补一个软删状态，
    # 避免两处字典各自漂移（列表说「生产中」、标签打「执行中」）。
    **LABELS["work_order"],
    "DELETED": "已删除",
}

#: 未结案状态（用于逾期判定与「活跃工单」统计）
ACTIVE_STATUSES = ("DRAFT", "PLANNED", "DISPATCHED", "RUNNING", "PAUSED")

#: 完工入库对应的库存业务类型（``stock_biz_type.PROD_IN`` = 成品入库）
RECEIPT_BIZ_TYPE = "PROD_IN"

PRIORITY_LABELS = {"LOW": "低", "NORMAL": "普通", "HIGH": "高", "URGENT": "加急"}

SOURCE_LABELS = {"MANUAL": "手工创建", "SALES": "销售生成", "IMPORT": "导入", "SEED": "演示数据"}

#: 刚完成/跳过以外的任务都算「未完成」
TASK_DONE_STATUSES = ("DONE", "SKIPPED")


class WorkOrderService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.orders = WorkOrderRepo(session)
        self.tasks = TaskRepo(session)
        self.reports = ReportRepo(session)
        self.dispatches = DispatchRecordRepo(session)
        self.products = ProductRepo(session)
        self.processes = ProcessRepo(session)
        self.routes = RouteRepo(session)
        self.boms = BomRepo(session)
        self.customers = CustomerRepo(session)
        self.employees = EmployeeRepo(session)
        self.teams = TeamRepo(session)
        self.warehouses = WarehouseRepo(session)
        self.numbering = NumberService(session)

    # ------------------------------------------------------------- 自定义字段
    ENTITY_CODE = "work_order"

    def custom_fields(self) -> CustomFieldService:
        return CustomFieldService(self.session)

    async def _custom_read(self, wo_id: int) -> dict[str, Any]:
        """返回 ``{field_key: value}``；键保持定义时的 snake 形式，不做 camel 转换。"""
        return dict(await self.custom_fields().read(self.ENTITY_CODE, int(wo_id)))

    async def _apply_custom_fields(
        self, wo_id: int, payload: Mapping[str, Any], *, enforce_required: bool = False
    ) -> None:
        """落库 ``payload.customFields``；未提交则不动现有值。"""
        if not isinstance(payload, Mapping):
            return
        raw = payload.get("customFields")
        if raw is None:
            raw = payload.get("custom_fields")
        if raw is None:
            return
        if not isinstance(raw, Mapping):
            raise AppError(
                ErrorCode.VALIDATION,
                "customFields 必须为对象",
                detail={"field": "customFields"},
            )
        await self.custom_fields().write(
            self.ENTITY_CODE, int(wo_id), dict(raw), enforce_required=enforce_required
        )

    # ------------------------------------------------------------------ 查询
    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """工单列表：除基础字段外补工序进度、优先/来源/负责人标签与逾期天数。"""
        result = await self.orders.paginate(params, scope=self.data_scope())
        items = serialize_list(result.items)
        rows = {int(row.id): row for row in result.items}
        await self._decorate_rows(items, rows)
        ids = [int(item["id"]) for item in items if item.get("id")]
        custom = await self.custom_fields().read_many(self.ENTITY_CODE, ids) if ids else {}
        for item in items:
            values = custom.get(int(item["id"]))
            if values:
                item["customFields"] = dict(values)
        return page_payload(items, result.total, result.page, result.page_size)

    async def _decorate_rows(self, items: list[dict], rows: Mapping[int, WorkOrder]) -> None:
        """列表富化：只允许一次批量查询，禁止逐行 N+1。"""
        ids = [int(item["id"]) for item in items if item.get("id")]
        counts: dict[int, dict[str, int]] = {}
        if ids:
            stmt = (
                select(WorkOrderTask.wo_id, WorkOrderTask.status, func.count())
                .where(
                    WorkOrderTask.tenant_id == self.tenant_id,
                    WorkOrderTask.wo_id.in_(ids),
                    WorkOrderTask.is_deleted == 0,
                )
                .group_by(WorkOrderTask.wo_id, WorkOrderTask.status)
            )
            for wo_id, status, count in (await self.session.execute(stmt)).all():
                bucket = counts.setdefault(int(wo_id), {"total": 0, "done": 0})
                bucket["total"] += int(count)
                if status in TASK_DONE_STATUSES:
                    bucket["done"] += int(count)

        owners = await rows_by_id(
            self.session, self.tenant_id, User, [item.get("ownerUserId") for item in items]
        )
        for item in items:
            bucket = counts.get(int(item["id"]), {"total": 0, "done": 0})
            total, done = bucket["total"], bucket["done"]
            item["taskTotal"] = total
            item["taskDone"] = done
            item["percent"] = float(round(done * 100 / total, 1)) if total else 0.0
            item["statusLabel"] = STATUS_LABELS.get(
                str(item.get("status")), item.get("status")
            )
            item["priorityLabel"] = PRIORITY_LABELS.get(str(item.get("priority")), item.get("priority"))
            item["sourceLabel"] = SOURCE_LABELS.get(str(item.get("source")), item.get("source"))
            owner = owners.get(int(item["ownerUserId"])) if item.get("ownerUserId") else None
            item["ownerName"] = owner.name if owner else None
            row = rows.get(int(item["id"]))
            item["delayLabel"] = self._delay_label(row) if row is not None else None
            item["isDelayed"] = 1 if (item["delayLabel"] or int(item.get("isDelayed") or 0)) else 0

    @staticmethod
    def _delay_label(wo: WorkOrder | None) -> str | None:
        """逾期标签：按计划结束时间与当前时间算天数，已完工/取消的不算逾期。"""
        if wo is None or wo.status in (
            "FINISHED", "RECEIVED", "CANCELLED", "SPLIT", "MERGED", "DELETED"
        ):
            return None
        plan_end = wo.plan_end_at
        if plan_end is None or dt.datetime.now() <= plan_end:
            return None
        return f"逾期{(dt.datetime.now() - plan_end).days}天"

    async def detail(self, wo_id: int) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在")
        data = serialize_row(wo)
        data["statusLabel"] = STATUS_LABELS.get(wo.status, wo.status)
        data["priorityLabel"] = PRIORITY_LABELS.get(wo.priority, wo.priority)
        data["sourceLabel"] = SOURCE_LABELS.get(wo.source, wo.source)
        data["isDelayed"] = int(wo.is_delayed or 0)
        data["delayLabel"] = self._delay_label(wo)
        tasks = await self.tasks.by_wo(wo_id)
        data["tasks"] = self._task_rows(tasks)
        data["processNodes"] = self._process_nodes(tasks)
        data["progress"] = self._progress(wo, tasks)
        data["allowedEvents"] = allowed_events("work_order", wo.status)
        data["materials"] = await self._materials(wo)
        data["materialSummary"] = await self.materials_summary(wo_id)
        data["reports"] = await self.reports.count_by_wo(wo_id)
        data["receivedQty"] = float(await self.received_qty(wo_id))
        data["receiptOrders"] = await self.receipt_orders(wo_id)
        data["customFields"] = await self._custom_read(wo_id)
        return data

    def _task_rows(self, tasks: Sequence[WorkOrderTask]) -> list[dict]:
        rows = serialize_list(tasks)
        for row in rows:
            row["statusLabel"] = label("task", row.get("status")) or row.get("status")
            row["remainingQty"] = float(dec(row.get("planQty")) - dec(row.get("goodQty")))
        return rows

    @staticmethod
    def _process_nodes(tasks: Sequence[WorkOrderTask]) -> list[dict]:
        """工序泳道节点，字段对齐前端 ``ProcessRail`` 的 ``ProcessNode``。"""
        nodes: list[dict] = []
        for task in tasks:
            planned = dec(task.plan_qty)
            done = dec(task.good_qty)
            nodes.append(
                {
                    "id": str(task.id),
                    "taskId": task.id,
                    "seq": task.seq,
                    "name": task.process_name_snapshot or f"工序{task.seq}",
                    "status": task.status,
                    "statusLabel": label("task", task.status) or task.status,
                    "completed": float(done),
                    "planned": float(planned),
                    "percent": float(round(done * 100 / planned, 1)) if planned > 0 else 0.0,
                    "assigneeName": task.assignee_name,
                    "isKey": bool(task.is_key),
                    "isLast": bool(task.is_last),
                    "outsourceStatus": task.outsource_status,
                }
            )
        return nodes

    async def tasks_of(self, wo_id: int) -> list[dict]:
        await self.orders.require(wo_id, message="工单不存在")
        return serialize_list(await self.tasks.by_wo(wo_id))

    async def progress(self, wo_id: int) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在")
        return self._progress(wo, await self.tasks.by_wo(wo_id))

    def _progress(self, wo: WorkOrder, tasks: Sequence[WorkOrderTask]) -> dict:
        done = sum(1 for task in tasks if task.status in ("DONE", "SKIPPED"))
        plan = dec(wo.plan_qty)
        good = dec(wo.good_qty_total)
        output = dec(wo.output_qty_total)
        return {
            "taskTotal": len(tasks),
            "taskDone": done,
            "percent": float(round(done * 100 / len(tasks), 1)) if tasks else 0.0,
            "planQty": float(plan),
            "goodQty": float(good),
            "outputQty": float(output),
            "defectQty": float(dec(wo.defect_qty_total)),
            "finishRate": float(round(good * 100 / plan, 1)) if plan > 0 else 0.0,
            "outputRate": float(round(output * 100 / plan, 1)) if plan > 0 else 0.0,
            "reportCount": int(wo.report_count or 0),
        }

    async def _materials(self, wo: WorkOrder) -> list[dict]:
        bom_id = wo.bom_id
        if not bom_id:
            product = await self.products.get_by_id(wo.product_id)
            if product:
                bom = await self.boms.default_for(product.id)
                bom_id = bom.id if bom else None
        if not bom_id:
            return []
        lines = await self.boms.lines(bom_id)
        if not lines:
            return []
        products = {row.id: row for row in await self.products.find_all()}
        factor = dec(wo.plan_qty) / (dec((await self.boms.get_by_id(bom_id)).base_qty) or dec(1))
        items: list[dict] = []
        for line in lines:
            product = products.get(line.material_id)
            need = q2(dec(line.qty) * factor * (1 + dec(line.loss_rate)))
            items.append(
                {
                    "materialId": line.material_id,
                    "materialCode": product.code if product else None,
                    "materialName": product.name if product else None,
                    "spec": product.spec if product else None,
                    "unitName": product.unit_name if product else None,
                    "qtyPerUnit": float(dec(line.qty)),
                    "lossRate": float(dec(line.loss_rate)),
                    "requireQty": float(need),
                    "warehouseId": line.warehouse_id,
                }
            )
        return items

    # ------------------------------------------------------------------ 物料领退读模型
    async def materials_summary(self, wo_id: int) -> dict:
        """工单物料领退摘要：需求量 / 已领 / 已退 / 待领 / 现有库存。

        「已领 / 已退」口径取**已确认**的库存单（``biz_type`` 为 ``WO_ISSUE`` /
        ``WO_RETURN``，按 ``stock_order.wo_id`` 归属），因此无需另建领退料明细表。
        ``WO_RETURN`` 为退货方向，从已领量里扣减后得到 ``netIssuedQty``。
        """
        wo = await self.orders.require(wo_id, message="工单不存在")
        materials = await self._materials(wo)
        issued, returned = await self._material_flow(wo_id)
        stock = await self._stock_map([int(item["materialId"]) for item in materials])

        items: list[dict] = []
        required_total = issued_total = returned_total = 0.0
        for material in materials:
            product_id = int(material["materialId"])
            need = dec(material["requireQty"])
            got = issued.get(product_id, dec(0))
            back = returned.get(product_id, dec(0))
            net = got - back
            remaining = need - net
            required_total += float(need)
            issued_total += float(got)
            returned_total += float(back)
            items.append(
                {
                    **material,
                    "productId": product_id,
                    "issuedQty": float(got),
                    "returnedQty": float(back),
                    "netIssuedQty": float(net),
                    "remainingQty": float(remaining if remaining > 0 else dec(0)),
                    "overIssuedQty": float(-remaining) if remaining < 0 else 0.0,
                    "stockQty": float(stock.get(product_id, 0.0)),
                }
            )

        net_total = issued_total - returned_total
        return {
            "woId": wo.id,
            "woNo": wo.wo_no,
            "items": items,
            "summary": {
                "requiredTotal": round(required_total, 4),
                "issuedTotal": round(issued_total, 4),
                "returnedTotal": round(returned_total, 4),
                "remainingTotal": round(max(required_total - net_total, 0.0), 4),
                "allIssued": bool(items) and all(dec(item["remainingQty"]) <= 0 for item in items),
            },
        }

    async def _material_flow(self, wo_id: int) -> tuple[dict[int, Any], dict[int, Any]]:
        """按物料汇总某工单已确认的领料 / 退料数量。"""
        from app.models.stock import StockOrder, StockOrderLine

        stmt = (
            select(StockOrderLine.product_id, StockOrder.biz_type, func.sum(StockOrderLine.qty))
            .select_from(StockOrderLine)
            .join(StockOrder, StockOrder.id == StockOrderLine.order_id)
            .where(
                StockOrder.tenant_id == self.tenant_id,
                StockOrderLine.tenant_id == self.tenant_id,
                StockOrder.wo_id == wo_id,
                StockOrder.status == "CONFIRMED",
                StockOrder.biz_type.in_(("WO_ISSUE", "WO_RETURN")),
                StockOrderLine.is_deleted == 0,
            )
            .group_by(StockOrderLine.product_id, StockOrder.biz_type)
        )
        issued: dict[int, Any] = {}
        returned: dict[int, Any] = {}
        for product_id, biz_type, total in (await self.session.execute(stmt)).all():
            bucket = issued if biz_type == "WO_ISSUE" else returned
            bucket[int(product_id)] = bucket.get(int(product_id), dec(0)) + dec(total)
        return issued, returned

    async def _stock_map(self, product_ids: Sequence[int]) -> dict[int, float]:
        """批量取「可用库存」（现存量 − 已分配），与齐套检查口径一致。"""
        from app.models.stock import StockBalance

        keys = sorted({int(pid) for pid in product_ids if pid})
        if not keys:
            return {}
        stmt = (
            select(
                StockBalance.product_id,
                func.sum(StockBalance.qty - StockBalance.locked_qty),
            )
            .where(
                StockBalance.tenant_id == self.tenant_id,
                StockBalance.product_id.in_(keys),
            )
            .group_by(StockBalance.product_id)
        )
        return {
            int(product_id): float(total or 0)
            for product_id, total in (await self.session.execute(stmt)).all()
        }

    # ------------------------------------------------------------------ 新增 / 修改
    async def _next_no(self) -> str:
        for _ in range(5):
            no = await self.numbering.generate("work_order")
            if not await self.orders.exists_no(no):
                return no
        raise AppError(ErrorCode.INTERNAL, "工单号生成冲突，请重试")

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        product_id = int(required(payload, "productId", "产品"))
        product = await self.products.require(product_id, message="产品不存在")
        plan_qty = dec(get(payload, "planQty", 0))
        if plan_qty <= 0:
            raise AppError(ErrorCode.QTY_RULE, "计划数量必须大于 0")
        route_id = get(payload, "routeId") or product.default_route_id
        if route_id:
            await self.routes.require(int(route_id), message="工艺路线不存在")
        bom_id = get(payload, "bomId")
        if not bom_id:
            bom = await self.boms.default_for(product_id)
            bom_id = bom.id if bom else None
        customer_id = get(payload, "customerId")
        customer = await self.customers.get_by_id(int(customer_id)) if customer_id else None
        wo = self.orders.new(
            wo_no=await self._next_no(),
            product_id=product.id,
            product_code=product.code,
            product_name=product.name,
            product_spec=product.spec,
            plan_qty=plan_qty,
            unit_id=product.unit_id,
            unit_name=product.unit_name,
            route_id=int(route_id) if route_id else None,
            bom_id=int(bom_id) if bom_id else None,
            status="DRAFT",
            priority=str(get(payload, "priority", "NORMAL")),
            source=str(get(payload, "source", "MANUAL")),
            customer_id=customer.id if customer else None,
            customer_name=customer.name if customer else get(payload, "customerName"),
            sales_order_id=int(get(payload, "salesOrderId")) if get(payload, "salesOrderId") else None,
            sales_line_id=int(get(payload, "salesLineId")) if get(payload, "salesLineId") else None,
            plan_start_at=parse_datetime(get(payload, "planStartAt"), "计划开始时间"),
            plan_end_at=parse_datetime(get(payload, "planEndAt"), "计划结束时间"),
            owner_user_id=self.user_id,
            dept_id=self.ctx.dept_id,
            remark=get(payload, "remark"),
        )
        await self.session.flush()
        await self._build_tasks(wo)
        await self._apply_custom_fields(wo.id, payload, enforce_required=True)
        if get(payload, "startNow"):
            await self._transit(wo, "START", {})
        return await self.detail(wo.id)

    async def _build_tasks(self, wo: WorkOrder) -> None:
        if not wo.route_id:
            return
        steps = await self.routes.steps(wo.route_id)
        if not steps:
            return
        from app.services.route_graph import build_graph

        items = [
            {
                "seq": step.seq,
                "stepKey": step.step_key or str(step.seq),
                "preKeys": list(step.pre_keys or []),
                "relType": step.rel_type,
                "reworkTo": step.rework_to,
            }
            for step in steps
        ]
        route = await self.routes.get_by_id(wo.route_id)
        main_key: str | None = None
        if route is not None and route.main_last_step_id:
            for step in steps:
                if step.id == route.main_last_step_id:
                    main_key = step.step_key or str(step.seq)
                    break
        try:
            graph = build_graph(items, main_last_key=main_key)
        except AppError:
            # 历史脏数据不应阻塞建单：退化为按 seq 串行的直线图
            graph = build_graph(
                [{"seq": step.seq, "stepKey": str(step.seq)} for step in steps]
            )
        processes = {p.id: p for p in await self.processes.find_all()}
        step_by_key = {key: steps[index] for index, key in enumerate(graph.keys)}
        key_to_task: dict[str, WorkOrderTask] = {}
        for key in graph.order:
            step = step_by_key[key]
            process = processes.get(step.process_id)
            pre_ids = [key_to_task[pre].id for pre in graph.pre_of(key) if pre in key_to_task]
            task = WorkOrderTask(
                tenant_id=self.tenant_id,
                wo_id=wo.id,
                seq=step.seq,
                process_id=step.process_id,
                process_name_snapshot=step.process_name or (process.name if process else None),
                process_code_snapshot=process.code if process else None,
                status="PENDING",
                task_type="REWORK" if key in graph.rework_map else "NORMAL",
                plan_qty=q2(dec(wo.plan_qty) * (dec(step.plan_factor) or dec(1))),
                is_last=1 if key in graph.last_keys else 0,
                is_key=step.is_key,
                pre_task_ids=pre_ids,
            )
            self.session.add(task)
            await self.session.flush()
            key_to_task[key] = task
        for key, target in graph.rework_map.items():
            if key in key_to_task and target in key_to_task:
                key_to_task[key].rework_to = key_to_task[target].id
        await self.session.flush()

    @transactional
    async def update(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在")
        if wo.status not in ("DRAFT", "PLANNED", "DISPATCHED"):
            raise AppError(ErrorCode.INVALID_STATE, "仅未开工的工单允许编辑")
        values: dict[str, Any] = {}
        if get(payload, "priority") is not None:
            values["priority"] = str(get(payload, "priority"))
        if get(payload, "planStartAt") is not None:
            values["plan_start_at"] = parse_datetime(get(payload, "planStartAt"))
        if get(payload, "planEndAt") is not None:
            values["plan_end_at"] = parse_datetime(get(payload, "planEndAt"))
        if get(payload, "remark") is not None:
            values["remark"] = get(payload, "remark")
        if get(payload, "customerId") is not None:
            customer = await self.customers.get_by_id(int(get(payload, "customerId")))
            values["customer_id"] = customer.id if customer else None
            values["customer_name"] = customer.name if customer else None
        if get(payload, "planQty") is not None:
            plan_qty = dec(get(payload, "planQty"))
            if plan_qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "计划数量必须大于 0")
            values["plan_qty"] = plan_qty
        expected = get(payload, "version")
        if expected is not None:
            await self.orders.update_versioned(wo, values, int(expected))
        else:
            self.orders.set_fields(wo, values)
        if values.get("plan_qty") is not None and wo.route_id:
            steps = {step.process_id: step for step in await self.routes.steps(wo.route_id)}
            for task in await self.tasks.by_wo(wo_id):
                if task.status != "PENDING":
                    continue
                factor = dec(steps[task.process_id].plan_factor) if task.process_id in steps else dec(1)
                task.plan_qty = q2(dec(values["plan_qty"]) * (factor or dec(1)))
        await self.session.flush()
        await self._apply_custom_fields(wo_id, payload)
        return await self.detail(wo_id)

    # ------------------------------------------------------------------ 状态流转
    async def _transit(self, wo: WorkOrder, event: str, payload: Mapping[str, Any]) -> WorkOrder:
        expected = get(payload, "version")
        if expected is not None and int(expected) != int(wo.version or 0):
            raise AppError(
                ErrorCode.CONFLICT_VERSION,
                "数据已被他人修改，请刷新后重试",
                detail={"current": int(wo.version or 0), "your": int(expected)},
            )
        new_status = transit("work_order", wo.status, event)
        today = dt.datetime.now()
        extra: dict[str, Any] = {}
        if event == "PLAN":
            if not await self.tasks.by_wo(wo.id):
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "工单没有工序任务，无法排产（请先维护工艺路线）",
                    detail={"field": "routeId"},
                )
            extra["planned_at"] = today
        elif event == "UNPLAN":
            extra["planned_at"] = None
        elif event == "DISPATCH":
            if not any(task.assignee_id for task in await self.tasks.by_wo(wo.id)):
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "请先为至少一道工序派工负责人，再标记已派工",
                )
            extra["dispatched_at"] = today
        elif event == "UNDISPATCH":
            extra["dispatched_at"] = None
        elif event == "START":
            if not await self.tasks.by_wo(wo.id):
                raise AppError(ErrorCode.RULE_VIOLATION, "工单没有工序任务，无法开工")
            extra["actual_start_at"] = today
        elif event == "PAUSE":
            reason = get(payload, "reason") or get(payload, "pauseReason")
            if not reason:
                raise AppError(
                    ErrorCode.MISSING_PARAM, "暂停原因必填", detail={"field": "reason"}
                )
            extra["paused_at"] = today
            extra["pause_reason"] = str(reason)[:255]
        elif event == "RESUME":
            extra["paused_at"] = None
            extra["pause_reason"] = None
        elif event == "FINISH":
            pending = [
                task for task in await self.tasks.by_wo(wo.id) if task.status not in ("DONE", "SKIPPED")
            ]
            if pending and not get(payload, "force"):
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "存在未完成的工序任务",
                    detail={"pendingTaskIds": [task.id for task in pending]},
                )
            extra["actual_end_at"] = today
            extra["finished_at"] = today
        elif event == "STOCK_IN":
            # 完工入库：先补一张完工入库单（幂等），再落到「已入库」
            await self.auto_receive(wo, payload)
            extra["received_at"] = today
        elif event == "WITHDRAW_IN":
            await self._withdraw_receipts(wo, payload)
            extra["received_at"] = None
        elif event == "CANCEL":
            reason = get(payload, "reason") or get(payload, "cancelReason")
            if not reason:
                raise AppError(ErrorCode.MISSING_PARAM, "取消原因必填", detail={"field": "reason"})
            extra["cancel_reason"] = str(reason)[:255]
            extra["cancelled_at"] = today
        elif event == "WITHDRAW":
            extra["actual_end_at"] = None
            extra["finished_at"] = None
        wo.status = new_status
        for key, value in extra.items():
            setattr(wo, key, value)
        wo.version = int(wo.version or 0) + 1
        await self.session.flush()
        if event == "START":
            await self._ready_first_task(wo.id)
        return wo

    async def _ready_first_task(self, wo_id: int) -> None:
        for task in await self.tasks.by_wo(wo_id):
            if task.seq == 1 and task.status == "PENDING":
                task.status = transit("task", task.status, "READY")

    # ------------------------------------------------------------------ 完工入库
    def _receipt_conditions(self, wo_id: int) -> list:
        from app.models.stock import StockOrder

        return [
            StockOrder.tenant_id == self.tenant_id,
            StockOrder.wo_id == wo_id,
            StockOrder.order_type == "IN",
            StockOrder.biz_type == RECEIPT_BIZ_TYPE,
            StockOrder.is_deleted == 0,
            StockOrder.status == "CONFIRMED",
        ]

    async def receipt_orders(self, wo_id: int) -> list[dict]:
        """工单的完工入库单（已确认，按时间升序）。"""
        from app.models.stock import StockOrder

        stmt = (
            select(StockOrder)
            .where(*self._receipt_conditions(wo_id))
            .order_by(StockOrder.id.asc())
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return serialize_list(rows)

    async def received_qty(self, wo_id: int):
        """已完工入库数量（口径：biz_type=PROD_IN 的已确认入库单合计）。"""
        from app.models.stock import StockOrder

        stmt = select(func.coalesce(func.sum(StockOrder.total_qty), 0)).where(
            *self._receipt_conditions(wo_id)
        )
        return q2(dec((await self.session.execute(stmt)).scalar()))

    async def _receipt_warehouse(self):
        """成品仓：优先 ``type='FG'`` 的默认仓，其次任一成品仓，最后落到默认仓。"""
        from app.models.master import Warehouse

        stmt = (
            select(Warehouse)
            .where(
                Warehouse.tenant_id == self.tenant_id,
                Warehouse.is_deleted == 0,
                Warehouse.type == "FG",
            )
            .order_by(Warehouse.is_default.desc(), Warehouse.id.asc())
            .limit(1)
        )
        row = (await self.session.execute(stmt)).scalars().first()
        if row is not None:
            return row
        return await self.warehouses.default()

    async def auto_receive(
        self, wo: WorkOrder, payload: Mapping[str, Any] | None = None
    ) -> dict | None:
        """完工自动入库（WM-009）。

        * **幂等**：一次只补「产出量 − 已入库量」的差额，重复调用不会重复入库；
        * **可追溯**：入库单 ``biz_type=PROD_IN``、``src_doc_type=work_order``，
          批次号默认取工单号（``wo_no``），一次工单一个成品批次；
        * **不阻塞生产**：没有成品仓/没有产出量时静默跳过，绝不因为入库失败回滚报工。
        """
        target = q2(dec(wo.output_qty_total))
        already = await self.received_qty(wo.id)
        wo.received_qty = already
        delta = q2(target - already)
        if delta <= 0:
            return None
        warehouse = await self._receipt_warehouse()
        if warehouse is None:
            return None
        product = await self.products.get_by_id(int(wo.product_id))
        unit_cost = dec(getattr(product, "standard_cost", 0) or 0) if product else dec(0)
        batch_no = (get(payload, "batchNo") if payload else None) or wo.wo_no
        from app.services.stock_service import StockService

        order = await StockService(self.session).create_and_confirm(
            {
                "warehouseId": warehouse.id,
                "remark": f"工单 {wo.wo_no} 完工自动入库",
                "srcDocType": "work_order",
                "lines": [
                    {
                        "productId": int(wo.product_id),
                        "qty": float(delta),
                        "price": float(unit_cost),
                        "batchNo": batch_no,
                    }
                ],
            },
            biz_type=RECEIPT_BIZ_TYPE,
            biz_id=wo.id,
            biz_no=wo.wo_no,
            order_type="IN",
            wo_id=wo.id,
        )
        wo.received_qty = q2(already + delta)
        await self.session.flush()
        return order

    async def maybe_auto_receive(self, wo_id: int) -> dict | None:
        """报工链路调用入口：只在「全部工序已完成」时自动入库，避免半成品提前入库。"""
        wo = await self.orders.get_by_id(wo_id)
        if wo is None or wo.status in ("CANCELLED", "SPLIT", "MERGED", "DELETED"):
            return None
        tasks = await self.tasks.by_wo(wo.id)
        if not tasks or any(task.status not in ("DONE", "SKIPPED") for task in tasks):
            return None
        return await self.auto_receive(wo)

    async def _withdraw_receipts(self, wo: WorkOrder, payload: Mapping[str, Any]) -> None:
        """撤回入库：作废该工单全部完工入库单并清零已入库数量。"""
        reason = get(payload, "reason") or get(payload, "withdrawReason")
        if not reason:
            raise AppError(ErrorCode.MISSING_PARAM, "撤回原因必填", detail={"field": "reason"})
        from app.services.stock_service import StockService

        orders = await self.receipt_orders(wo.id)
        if not orders:
            raise AppError(ErrorCode.RULE_VIOLATION, "工单没有可撤回的完工入库单")
        service = StockService(self.session)
        for order in orders:
            await service.void(int(order["id"]), {"reason": str(reason)[:255]})
        wo.received_qty = dec(0)
        await self.session.flush()

    @transactional
    async def plan(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "PLAN", payload or {})
        return await self.detail(wo_id)

    @transactional
    async def unplan(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "UNPLAN", payload or {})
        return await self.detail(wo_id)

    @transactional
    async def dispatch(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "DISPATCH", payload or {})
        return await self.detail(wo_id)

    @transactional
    async def undispatch(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "UNDISPATCH", payload or {})
        return await self.detail(wo_id)

    async def maybe_mark_dispatched(self, wo_id: int) -> dict | None:
        """工序任务被指派后，工单自动从「已排产」推进到「已派工」。

        派工的**事实**是「有任务指到了人」，所以状态跟随任务走，避免用户还要
        多点一次「派工」。只处理 ``PLANNED``，其它状态一律不动。
        """
        wo = await self.orders.get_by_id(wo_id)
        if wo is None or wo.status != "PLANNED":
            return None
        tasks = await self.tasks.by_wo(wo.id)
        if not any(task.assignee_id for task in tasks):
            return None
        await self._transit(wo, "DISPATCH", {})
        await self.session.flush()
        return serialize_row(wo)

    @transactional
    async def pause(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "PAUSE", payload or {})
        return await self.detail(wo_id)

    @transactional
    async def resume(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "RESUME", payload or {})
        return await self.detail(wo_id)

    @transactional
    async def stock_in(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "STOCK_IN", payload or {})
        return await self.detail(wo_id)

    @transactional
    async def withdraw_stock_in(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "WITHDRAW_IN", payload or {})
        return await self.detail(wo_id)


    @transactional
    async def start(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "START", payload or {})
        return await self.detail(wo_id)

    @transactional
    async def finish(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "FINISH", payload or {})
        # 完工即触发一次完工入库（WM-009）：幂等，已入库则不会重复生成
        await self.auto_receive(wo, payload or {})
        # IF-22：工单完工事件推送
        from app.services.webhook_service import WebhookService

        product = await self.products.get_by_id(wo.product_id)
        await WebhookService(self.session).emit(
            "workorder.completed", entity="work_order", entity_id=wo.id,
            data={
                "woNo": wo.wo_no,
                "productCode": product.code if product else None,
                "productName": product.name if product else None,
                "planQty": float(wo.plan_qty or 0),
            },
        )
        return await self.detail(wo_id)

    @transactional
    async def withdraw(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        report_count = await self.reports.count_by_wo(wo_id)
        if report_count:
            raise AppError(
                ErrorCode.REPORT_APPROVED_LOCKED,
                "已有报工记录，工单不允许撤回",
                detail={"reportCount": report_count},
            )
        await self._transit(wo, "WITHDRAW", payload or {})
        return await self.detail(wo_id)

    @transactional
    async def cancel(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        await self._transit(wo, "CANCEL", payload or {})
        return await self.detail(wo_id)

    @transactional
    async def set_urgent(self, wo_id: int, urgent: bool) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在")
        if wo.status in ("FINISHED", "RECEIVED", "CANCELLED", "MERGED", "SPLIT"):
            raise AppError(ErrorCode.INVALID_STATE, "当前状态不允许调整优先级")
        wo.priority = "URGENT" if urgent else "NORMAL"
        await self.session.flush()
        return serialize_row(wo)

    @transactional
    async def delete(self, wo_id: int) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在")
        if wo.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "仅待生产状态的工单允许删除")
        if await self.reports.count_by_wo(wo_id):
            raise AppError(ErrorCode.REFERENCED, "工单已有报工记录，不能删除")
        task_ids = list(
            (
                await self.session.execute(
                    select(WorkOrderTask.id).where(
                        WorkOrderTask.tenant_id == wo.tenant_id,
                        WorkOrderTask.wo_id == wo_id,
                        WorkOrderTask.is_deleted == 0,
                    )
                )
            )
            .scalars()
            .all()
        )
        await self.orders.soft_delete(wo)
        # 任务是从路线的工艺步骤派生出来的，工单删掉后一并失效，
        # 否则它们会继续把工序锁在「被生产任务引用」状态，界面上又找不到归属工单。
        await self.session.execute(
            update(WorkOrderTask)
            .where(
                WorkOrderTask.tenant_id == wo.tenant_id,
                WorkOrderTask.wo_id == wo_id,
                WorkOrderTask.is_deleted == 0,
            )
            .values(is_deleted=1)
        )
        # 自定义字段值随业务行一起失效：留下孤儿 EAV 行会让按自定义字段统计的
        # 报表把已删除的工单/工序算进去。
        await self.clear_custom_fields("work_order", wo_id)
        for task_id in task_ids:
            await self.clear_custom_fields("work_order_task", int(task_id))
        await self.session.flush()
        return {"success": True, "id": wo_id}

    @transactional
    async def copy(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        source = await self.orders.require(wo_id, message="工单不存在")
        new_wo = self.orders.new(
            wo_no=await self._next_no(),
            product_id=source.product_id,
            product_code=source.product_code,
            product_name=source.product_name,
            product_spec=source.product_spec,
            plan_qty=dec(get(payload, "planQty", source.plan_qty)) if payload else dec(source.plan_qty),
            unit_id=source.unit_id,
            unit_name=source.unit_name,
            route_id=source.route_id,
            bom_id=source.bom_id,
            status="DRAFT",
            priority=source.priority,
            source="MANUAL",
            customer_id=source.customer_id,
            customer_name=source.customer_name,
            plan_start_at=parse_datetime(get(payload, "planStartAt")) if payload else None,
            plan_end_at=parse_datetime(get(payload, "planEndAt")) if payload else None,
            owner_user_id=self.user_id,
            dept_id=source.dept_id,
            remark=f"由 {source.wo_no} 复制",
        )
        await self.session.flush()
        await self._build_tasks(new_wo)
        return serialize_row(new_wo)

    # ------------------------------------------------------------------ 批量
    BATCH_ACTIONS = ("start", "finish", "cancel", "delete", "urgent")

    @transactional
    async def batch(self, payload: Mapping[str, Any]) -> dict:
        action = str(get(payload, "action") or "").lower()
        if action not in self.BATCH_ACTIONS:
            raise AppError(ErrorCode.VALIDATION, f"不支持的批量操作：{action}")
        ids = as_id_list(get(payload, "ids"))
        if not ids:
            raise AppError(ErrorCode.MISSING_PARAM, "请选择工单", detail={"field": "ids"})
        success: list[int] = []
        failed: list[dict] = []
        for wo_id in ids:
            try:
                if action == "start":
                    await self.start(wo_id, payload)
                elif action == "finish":
                    await self.finish(wo_id, {**payload, "force": True})
                elif action == "cancel":
                    await self.cancel(wo_id, payload)
                elif action == "delete":
                    await self.delete(wo_id)
                else:
                    await self.set_urgent(wo_id, True)
                success.append(wo_id)
            except AppError as exc:
                failed.append({"id": wo_id, "code": int(exc.code), "message": exc.message})
        return {"success": success, "failed": failed}

    # ------------------------------------------------------------------ 拆分 / 合并
    @transactional
    async def split(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在", for_update=True)
        if not can("work_order", wo.status, "SPLIT"):
            raise AppError(ErrorCode.INVALID_STATE, f"当前状态不允许拆分工单：{wo.status}")
        parts = get(payload, "parts") or []
        if not parts:
            raise AppError(ErrorCode.MISSING_PARAM, "请提供拆分数量", detail={"field": "parts"})
        quantities = [dec(get(item, "qty")) for item in parts]
        if any(qty <= 0 for qty in quantities):
            raise AppError(ErrorCode.QTY_RULE, "拆分数量必须大于 0")
        if sum(quantities) > dec(wo.plan_qty):
            raise AppError(ErrorCode.QTY_RULE, "拆分数量之和不能超过原计划数量")
        created: list[dict] = []
        for index, qty in enumerate(quantities):
            child = self.orders.new(
                wo_no=await self._next_no(),
                product_id=wo.product_id,
                product_code=wo.product_code,
                product_name=wo.product_name,
                product_spec=wo.product_spec,
                plan_qty=qty,
                unit_id=wo.unit_id,
                unit_name=wo.unit_name,
                route_id=wo.route_id,
                bom_id=wo.bom_id,
                status="DRAFT",
                priority=wo.priority,
                source=wo.source,
                customer_id=wo.customer_id,
                customer_name=wo.customer_name,
                plan_start_at=wo.plan_start_at,
                plan_end_at=wo.plan_end_at,
                split_from_id=wo.id,
                dept_id=wo.dept_id,
                remark=f"{wo.wo_no} 拆分第 {index + 1} 单",
            )
            await self.session.flush()
            await self._build_tasks(child)
            created.append(serialize_row(child))
        transit("work_order", wo.status, "SPLIT")
        wo.status = "SPLIT"
        wo.version = int(wo.version or 0) + 1
        await self.session.flush()
        return {"source": serialize_row(wo), "created": created}

    @transactional
    async def merge(self, payload: Mapping[str, Any]) -> dict:
        ids = as_id_list(get(payload, "ids"))
        if len(ids) < 2:
            raise AppError(ErrorCode.VALIDATION, "合并至少需要两张工单")
        orders = [await self.orders.require(wo_id, message="工单不存在") for wo_id in ids]
        product_ids = {wo.product_id for wo in orders}
        if len(product_ids) > 1:
            raise AppError(ErrorCode.RULE_VIOLATION, "仅允许合并同一产品的工单")
        if any(
            wo.status in ("FINISHED", "RECEIVED", "CANCELLED", "MERGED", "SPLIT")
            for wo in orders
        ):
            raise AppError(ErrorCode.INVALID_STATE, "存在不可合并的工单")
        base = orders[0]
        merged_qty = sum((dec(wo.plan_qty) for wo in orders), dec(0))
        target = self.orders.new(
            wo_no=await self._next_no(),
            product_id=base.product_id,
            product_code=base.product_code,
            product_name=base.product_name,
            product_spec=base.product_spec,
            plan_qty=merged_qty,
            unit_id=base.unit_id,
            unit_name=base.unit_name,
            route_id=base.route_id,
            bom_id=base.bom_id,
            status="DRAFT",
            priority=base.priority,
            source=base.source,
            customer_id=base.customer_id,
            customer_name=base.customer_name,
            plan_start_at=base.plan_start_at,
            plan_end_at=base.plan_end_at,
            dept_id=base.dept_id,
            remark="合并生成：" + "、".join(wo.wo_no for wo in orders),
        )
        await self.session.flush()
        await self._build_tasks(target)
        for wo in orders:
            transit("work_order", wo.status, "MERGE")
            wo.status = "MERGED"
            wo.merged_into_id = target.id
            wo.version = int(wo.version or 0) + 1
        await self.session.flush()
        return {"created": serialize_row(target), "merged": ids}

    # ------------------------------------------------------------------ 附助能力
    async def qr_payload(self, wo_id: int) -> dict:
        from app.core.security import build_qr_payload
        from app.repositories.system_repo import TenantRepo

        wo = await self.orders.require(wo_id, message="工单不存在")
        tenant = await TenantRepo(self.session).get_by_id(self.tenant_id)
        tenant_code = tenant.code if tenant is not None else str(self.tenant_id)

        return {
            "woNo": wo.wo_no,
            "productName": wo.product_name,
            "planQty": float(dec(wo.plan_qty)),
            # 载荷格式：WO:{tenantCode}:{woNo}:{checksum}（与 /work-reports/scan 对齐）
            "qrCode": build_qr_payload("WO", tenant_code, wo.wo_no),
        }

    async def flow_card(self, wo_id: int) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在")
        tasks = await self.tasks.by_wo(wo_id)
        nodes: list[dict] = [
            {
                "seq": 0,
                "title": "工单创建",
                "status": "DONE",
                "time": wo.created_at,
                "operator": wo.created_by,
            }
        ]
        for task in tasks:
            nodes.append(
                {
                    "seq": task.seq,
                    "id": task.id,
                    "title": task.process_name_snapshot,
                    "status": task.status,
                    "assigneeName": task.assignee_name,
                    "planQty": float(dec(task.plan_qty)),
                    "goodQty": float(dec(task.good_qty)),
                    "defectQty": float(dec(task.defect_qty)),
                    "startAt": task.actual_start_at,
                    "endAt": task.actual_end_at,
                }
            )
        return {"workOrder": serialize_row(wo), "nodes": nodes}

    async def delay_impact(self, wo_id: int) -> dict:
        wo = await self.orders.require(wo_id, message="工单不存在")
        now = dt.datetime.now()
        plan_end = wo.plan_end_at
        delayed_days = 0
        if plan_end and now > plan_end:
            delayed_days = (now - plan_end).days
        downstream: list[dict] = []
        if wo.sales_order_id:
            from app.models.sales import SalesOrder

            rows = list(
                (
                    await self.session.execute(
                        select(SalesOrder).where(
                            SalesOrder.tenant_id == self.tenant_id, SalesOrder.id == wo.sales_order_id
                        )
                    )
                ).scalars().all()
            )
            downstream = serialize_list(rows)
        return {
            "woId": wo.id,
            "woNo": wo.wo_no,
            "planEndAt": plan_end,
            "delayedDays": delayed_days,
            "isDelayed": delayed_days > 0,
            "downstreamOrders": downstream,
        }

    # ------------------------------------------------------------------ 物料领退
    @transactional
    async def issue_material(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        """工单领料：生成并确认一张 ``WO_ISSUE`` **出库**单。

        数量上限取 ``materials_summary`` 的 ``remainingQty``（需求 − 已领 + 已退）。
        超领整体 400 并带回逐行原因，不生成单据（避免"半张单据"）。
        """
        from app.services.stock_service import StockService

        wo = await self.orders.require(wo_id, message="工单不存在")
        summary = await self.materials_summary(wo_id)
        by_product = {int(item["productId"]): item for item in summary["items"]}
        raw_lines = list(get(payload, "lines") or [])
        if not raw_lines:
            raw_lines = [
                {"productId": item["productId"], "qty": item["remainingQty"]}
                for item in summary["items"]
                if dec(item["remainingQty"]) > 0
            ]
        if not raw_lines:
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                "没有待领物料：该工单的 BOM 需求已全部领齐",
                detail={"woNo": wo.wo_no},
            )
        lines = self._material_lines(raw_lines, by_product, "领料", "remainingQty", "待领数量")
        warehouse_id = await self._material_warehouse(payload, raw_lines, wo)
        return await StockService(self.session).create_and_confirm(
            {
                "warehouseId": warehouse_id,
                "lines": lines,
                "remark": get(payload, "remark"),
            },
            biz_type="WO_ISSUE",
            biz_id=wo.id,
            biz_no=wo.wo_no,
            order_type="OUT",
            wo_id=wo.id,
        )

    @transactional
    async def return_material(self, wo_id: int, payload: Mapping[str, Any]) -> dict:
        """工单退料：生成并确认一张 ``WO_RETURN`` **入库**单。

        ⚠️ 方向必须是入库：退料表示物料回到仓库（``BizType.WO_RETURN`` 属于
        ``INBOUND_BIZ_TYPES``）。早期实现把方向写在 payload 的 ``orderType`` 上，
        被 ``create_and_confirm(order_type=...)`` 的默认值 ``OUT`` 覆盖，导致退料
        在**扣减**库存。
        """
        from app.services.stock_service import StockService

        wo = await self.orders.require(wo_id, message="工单不存在")
        summary = await self.materials_summary(wo_id)
        by_product = {int(item["productId"]): item for item in summary["items"]}
        raw_lines = list(get(payload, "lines") or [])
        if not raw_lines:
            raise AppError(
                ErrorCode.MISSING_PARAM,
                "退料明细不能为空：请选择要退回仓库的物料与数量",
                detail={"field": "lines"},
            )
        lines = self._material_lines(raw_lines, by_product, "退料", "netIssuedQty", "已领可退数量")
        warehouse_id = await self._material_warehouse(payload, raw_lines, wo)
        return await StockService(self.session).create_and_confirm(
            {
                "warehouseId": warehouse_id,
                "lines": lines,
                "remark": get(payload, "remark"),
            },
            biz_type="WO_RETURN",
            biz_id=wo.id,
            biz_no=wo.wo_no,
            order_type="IN",
            wo_id=wo.id,
        )

    @staticmethod
    def _material_lines(
        raw_lines: Sequence[Mapping[str, Any]],
        by_product: Mapping[int, dict],
        action: str,
        limit_key: str,
        limit_label: str,
    ) -> list[dict]:
        """校验并规整领/退料明细：物料必须在 BOM 内，数量必须 > 0 且不超上限。"""
        lines: list[dict] = []
        failed: list[dict] = []
        for raw in raw_lines:
            product_id = raw.get("productId") or raw.get("materialId")
            if not product_id:
                raise AppError(
                    ErrorCode.MISSING_PARAM,
                    f"{action}明细缺少物料",
                    detail={"field": "productId"},
                )
            product_id = int(product_id)
            material = by_product.get(product_id)
            if material is None:
                failed.append(
                    {
                        "productId": product_id,
                        "code": int(ErrorCode.VALIDATION),
                        "message": "该物料不在工单 BOM 中",
                    }
                )
                continue
            qty = dec(raw.get("qty") or 0)
            if qty <= 0:
                failed.append(
                    {
                        "productId": product_id,
                        "productName": material.get("materialName"),
                        "code": int(ErrorCode.QTY_RULE),
                        "message": "数量必须大于 0",
                    }
                )
                continue
            limit = dec(material.get(limit_key))
            if qty > limit:
                failed.append(
                    {
                        "productId": product_id,
                        "productName": material.get("materialName"),
                        "code": int(ErrorCode.QTY_RULE),
                        "message": f"{action}数量 {float(qty)} 超出{limit_label} {float(limit)}",
                    }
                )
                continue
            line: dict[str, Any] = {"productId": product_id, "qty": float(qty)}
            for key in ("warehouseId", "locationId"):
                if raw.get(key):
                    line[key] = int(raw[key])
            if raw.get("batchNo"):
                line["batchNo"] = raw["batchNo"]
            lines.append(line)
        if failed:
            raise AppError(
                ErrorCode.QTY_RULE,
                f"{action}明细校验未通过：{len(failed)} 行不合法",
                detail={"failed": failed},
            )
        return lines

    async def _material_warehouse(
        self, payload: Mapping[str, Any], raw_lines: Sequence[Mapping[str, Any]], wo: WorkOrder
    ) -> int:
        """确定领/退料仓库：显式 > 明细行 > BOM 行指定仓 > 默认仓 > 唯一仓。"""
        explicit = get(payload, "warehouseId")
        if explicit:
            return int(explicit)
        for line in raw_lines:
            if line.get("warehouseId"):
                return int(line["warehouseId"])
        for material in await self._materials(wo):
            if material.get("warehouseId"):
                return int(material["warehouseId"])
        defaults = await self.warehouses.find_all(is_default=1, limit=1)
        if defaults:
            return int(defaults[0].id)
        rows = await self.warehouses.find_all(limit=1, order_by="id")
        if rows:
            return int(rows[0].id)
        raise AppError(
            ErrorCode.MISSING_PARAM,
            "未配置仓库，无法生成领退料单据",
            detail={"field": "warehouseId"},
        )


__all__ = ["WorkOrderService", "STATUS_LABELS"]
