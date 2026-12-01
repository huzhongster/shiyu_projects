"""委外（外协）服务：发外 → 回厂 → 关闭。

业务口径（``docs/04`` §委外）：

* 一张委外单对应**一道工单任务**（``task_id``），数量不允许超过任务未委外部分；
* 回厂累计 = ``returned_qty + defect_qty``，不允许超过委外数量（``40019``）；
* 回厂**不**回写 ``work_order_task.good_qty`` —— 数量仍由报工确认，
  否则委外工序会被重复计数；任务侧只联动 ``outsource_status`` /
  ``outsource_order_id`` 两个快照字段供列表展示；
* 库存联动是**可选**的（``postStock``）。本系统没有在制品仓，默认不生成库存单；
  需要留痕时显式传 ``postStock=true``，按 ``OUTSOURCE_OUT`` / ``OUTSOURCE_IN``
  生成并确认一张库存单（数量校验沿用 ``StockService``，负库存会直接报错）；
* 状态只经 ``transit("outsource", ...)`` 变更。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping

from sqlalchemy import func, select

from app.core.constants import label
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.work_order import OutsourceOrder, WorkOrder, WorkOrderTask
from app.repositories.master_repo import SupplierRepo
from app.repositories.production_repo import OutsourceOrderRepo, TaskRepo, WorkOrderRepo
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService, dec, get, q2, required
from app.services.master_service import rows_by_id
from app.services.numbering import NumberService
from app.services.state_machines import allowed_events, transit

ACTIVE_STATUSES = ("DRAFT", "SENT", "PARTIAL")
PENDING_STATUSES = ("SENT", "PARTIAL")


def _today() -> dt.date:
    return dt.date.today()


class OutsourceService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.orders = OutsourceOrderRepo(session)
        self.tasks = TaskRepo(session)
        self.work_orders = WorkOrderRepo(session)
        self.suppliers = SupplierRepo(session)
        self.numbering = NumberService(session)

    # ------------------------------------------------------------------ 查询
    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.orders.paginate(params, scope=self.data_scope())
        items = serialize_list(result.items)
        await self._decorate(items)
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, oid: int) -> dict:
        order = await self.orders.require(oid, message="委外单不存在")
        items = [serialize_row(order)]
        await self._decorate(items)
        data = items[0]
        supplier = await self.suppliers.get_by_id(order.supplier_id) if order.supplier_id else None
        data["supplierCode"] = getattr(supplier, "code", None)
        data["supplierContact"] = getattr(supplier, "contact", None)
        data["supplierPhone"] = getattr(supplier, "phone", None)
        data["stockOrders"] = await self._stock_orders(order)
        return data

    async def _decorate(self, items: list[dict]) -> None:
        orders = await rows_by_id(
            self.session, self.tenant_id, WorkOrder, [item.get("woId") for item in items]
        )
        tasks = await rows_by_id(
            self.session, self.tenant_id, WorkOrderTask, [item.get("taskId") for item in items]
        )
        today = _today()
        for item in items:
            wo = orders.get(item.get("woId"))
            task = tasks.get(item.get("taskId"))
            status = str(item.get("status") or "")
            qty = dec(item.get("qty"))
            done = dec(item.get("returnedQty")) + dec(item.get("defectQty"))
            item["woNo"] = wo.wo_no if wo else None
            item["productId"] = wo.product_id if wo else None
            item["productCode"] = wo.product_code if wo else None
            item["productName"] = wo.product_name if wo else None
            item["unitName"] = wo.unit_name if wo else None
            if item.get("processId") is None and task is not None:
                item["processId"] = task.process_id
            item["processName"] = task.process_name_snapshot if task else None
            item["taskSeq"] = task.seq if task else None
            item["taskStatus"] = task.status if task else None
            item["statusLabel"] = label("outsource", status) or status
            item["receivedQty"] = float(done)
            item["remainingQty"] = float(max(dec(0), qty - done))
            item["percent"] = (
                float(q2(done / qty * 100)) if qty > 0 else (100.0 if status != "DRAFT" else 0.0)
            )
            item["allowedEvents"] = allowed_events("outsource", status)
            expect = item.get("expectReturnAt")
            item["isOverdue"] = bool(
                status in PENDING_STATUSES
                and isinstance(expect, str)
                and expect[:10] < today.isoformat()
            )
        return None

    async def _stock_orders(self, order: OutsourceOrder) -> list[dict]:
        """与该委外单关联的库存单（库存单用 ``src_doc_*`` 记录来源单据）。"""
        from app.models.stock import StockOrder

        stmt = (
            select(StockOrder)
            .where(
                StockOrder.tenant_id == self.tenant_id,
                StockOrder.is_deleted == 0,
                StockOrder.src_doc_id == order.id,
                StockOrder.biz_type.in_(("OUTSOURCE_OUT", "OUTSOURCE_IN")),
            )
            .order_by(StockOrder.id.asc())
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return [
            {
                "id": row.id,
                "orderNo": row.order_no,
                "bizType": row.biz_type,
                "bizTypeLabel": label("stock_biz_type", row.biz_type),
                "orderType": row.order_type,
                "status": row.status,
                "statusLabel": label("stock_order", row.status),
                "createdAt": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]

    # ------------------------------------------------------------------ 写入
    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        task = await self._resolve_task(payload)
        supplier_id = int(required(payload, "supplierId", "供应商"))
        supplier = await self.suppliers.require(supplier_id, message="供应商不存在")
        qty = dec(required(payload, "qty", "委外数量"))
        if qty <= 0:
            raise AppError(ErrorCode.QTY_RULE, "委外数量必须大于 0", detail={"field": "qty"})
        pending = await self._pending_qty(task)
        limit = dec(task.plan_qty) - pending
        if qty > limit:
            raise AppError(
                ErrorCode.QTY_RULE,
                f"委外数量超过任务可委外数量（可委外 {float(limit):g}）",
                detail={"field": "qty", "taskId": task.id, "qty": float(qty), "limit": float(limit)},
            )
        unit_price = dec(get(payload, "unitPrice", 0))
        order = self.orders.new(
            os_no=await self.numbering.generate("outsource_order"),
            task_id=task.id,
            wo_id=task.wo_id,
            supplier_id=supplier.id,
            supplier_name=getattr(supplier, "name", None),
            process_id=task.process_id,
            qty=qty,
            returned_qty=dec(0),
            defect_qty=dec(0),
            unit_price=q2(unit_price),
            amount=q2(qty * unit_price),
            status="DRAFT",
            expect_return_at=self._as_datetime(get(payload, "expectReturnAt")),
            note=get(payload, "note"),
        )
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def update(self, oid: int, payload: Mapping[str, Any]) -> dict:
        order = await self.orders.require(oid, message="委外单不存在")
        if order.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿状态的委外单可以修改")
        if get(payload, "qty") is not None:
            qty = dec(get(payload, "qty"))
            if qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "委外数量必须大于 0", detail={"field": "qty"})
            task = await self.tasks.require(order.task_id, message="任务不存在")
            limit = dec(task.plan_qty) - await self._pending_qty(task, exclude_id=order.id)
            if qty > limit:
                raise AppError(
                    ErrorCode.QTY_RULE,
                    f"委外数量超过任务可委外数量（可委外 {float(limit):g}）",
                    detail={"field": "qty", "limit": float(limit)},
                )
            order.qty = qty
        if get(payload, "supplierId") is not None:
            supplier = await self.suppliers.require(
                int(get(payload, "supplierId")), message="供应商不存在"
            )
            order.supplier_id = supplier.id
            order.supplier_name = getattr(supplier, "name", None)
        if get(payload, "unitPrice") is not None:
            order.unit_price = q2(get(payload, "unitPrice"))
        if get(payload, "expectReturnAt") is not None:
            order.expect_return_at = self._as_datetime(get(payload, "expectReturnAt"))
        if get(payload, "note") is not None:
            order.note = get(payload, "note")
        order.amount = q2(dec(order.qty) * dec(order.unit_price))
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def send(self, oid: int, payload: Mapping[str, Any] | None = None) -> dict:
        order = await self.orders.require(oid, message="委外单不存在")
        order.status = transit("outsource", order.status, "SEND")
        order.sent_at = dt.datetime.now()
        await self._sync_task(order, "SENT")
        await self.session.flush()
        await self._post_stock(order, payload, direction="OUT")
        return await self.detail(order.id)

    @transactional
    async def receive(self, oid: int, payload: Mapping[str, Any]) -> dict:
        order = await self.orders.require(oid, message="委外单不存在")
        if order.status not in PENDING_STATUSES:
            raise AppError(
                ErrorCode.INVALID_STATE,
                "当前状态不允许「回厂」操作",
                detail={"current": order.status, "allowedEvents": allowed_events("outsource", order.status)},
            )
        qty = dec(get(payload, "qty", 0))
        defect = dec(get(payload, "defectQty", 0))
        if qty < 0 or defect < 0:
            raise AppError(ErrorCode.QTY_RULE, "回厂数量不能为负数", detail={"field": "qty"})
        if qty == 0 and defect == 0:
            qty = dec(order.qty) - dec(order.returned_qty) - dec(order.defect_qty)
        if qty <= 0:
            raise AppError(ErrorCode.QTY_RULE, "回厂数量必须大于 0", detail={"field": "qty"})
        done = dec(order.returned_qty) + dec(order.defect_qty) + qty + defect
        if done > dec(order.qty):
            remaining = dec(order.qty) - dec(order.returned_qty) - dec(order.defect_qty)
            raise AppError(
                ErrorCode.QTY_RULE,
                f"回厂数量超过委外数量（剩余 {float(max(dec(0), remaining)):g}）",
                detail={
                    "field": "qty",
                    "outsourceQty": float(dec(order.qty)),
                    "remaining": float(max(dec(0), remaining)),
                },
            )
        order.returned_qty = dec(order.returned_qty) + qty
        order.defect_qty = dec(order.defect_qty) + defect
        full = done >= dec(order.qty)
        order.status = transit("outsource", order.status, "FULL" if full else "RECEIVE")
        if full:
            order.returned_at = dt.datetime.now()
        await self._sync_task(order, "RETURNED" if full else "PARTIAL")
        note = str(get(payload, "note") or "").strip() or (
            f"回厂 {float(qty):g}" + (f"（不良 {float(defect):g}）" if defect else "")
        )
        order.note = f"{order.note}\n{note}" if order.note else note
        await self.session.flush()
        await self._post_stock(order, payload, direction="IN", qty=qty)
        return await self.detail(order.id)

    @transactional
    async def cancel(self, oid: int, payload: Mapping[str, Any] | None = None) -> dict:
        order = await self.orders.require(oid, message="委外单不存在")
        if dec(order.returned_qty) or dec(order.defect_qty):
            raise AppError(ErrorCode.RULE_VIOLATION, "已有回厂记录，不能取消委外单")
        order.status = transit("outsource", order.status, "CANCEL")
        if get(payload or {}, "reason"):
            order.note = f"{order.note}\n取消原因：{get(payload, 'reason')}" if order.note else str(
                get(payload, "reason")
            )
        await self._sync_task(order, None)
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def close(self, oid: int) -> dict:
        order = await self.orders.require(oid, message="委外单不存在")
        order.status = transit("outsource", order.status, "CLOSE")
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def delete(self, oid: int) -> dict:
        order = await self.orders.require(oid, message="委外单不存在")
        if order.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿状态的委外单可以删除")
        await self._sync_task(order, None)
        await self.orders.soft_delete(order)
        return {"id": oid, "deleted": True}

    # ------------------------------------------------------------------ 内部
    async def _resolve_task(self, payload: Mapping[str, Any]) -> WorkOrderTask:
        task_id = get(payload, "taskId")
        if task_id not in (None, ""):
            task = await self.tasks.require(int(task_id), message="任务不存在")
        else:
            wo_id = int(required(payload, "woId", "工单"))
            process_id = int(required(payload, "processId", "工序"))
            stmt = self.tasks.query().where(
                WorkOrderTask.wo_id == wo_id, WorkOrderTask.process_id == process_id
            )
            task = (await self.session.execute(stmt.limit(1))).scalars().first()
            if task is None:
                raise AppError(ErrorCode.NOT_FOUND, "该工单下没有对应工序的任务")
        wo = await self.work_orders.get_by_id(task.wo_id)
        if wo is None:
            raise AppError(ErrorCode.NOT_FOUND, "工单不存在")
        if wo.status in ("CANCELLED", "SPLIT", "MERGED"):
            raise AppError(ErrorCode.INVALID_STATE, "工单状态不允许委外", detail={"status": wo.status})
        return task

    async def _pending_qty(self, task: WorkOrderTask, *, exclude_id: int | None = None) -> Any:
        stmt = select(func.coalesce(func.sum(OutsourceOrder.qty), 0)).where(
            OutsourceOrder.tenant_id == self.tenant_id,
            OutsourceOrder.is_deleted == 0,
            OutsourceOrder.task_id == task.id,
            OutsourceOrder.status.in_(ACTIVE_STATUSES),
        )
        if exclude_id:
            stmt = stmt.where(OutsourceOrder.id != exclude_id)
        return dec((await self.session.execute(stmt)).scalar() or 0)

    async def _sync_task(self, order: OutsourceOrder, outsource_status: str | None) -> None:
        """把委外状态回写到工序任务上。

        同一任务可能存在多张委外单（分批外发），清空时必须确认任务当前挂的
        就是本单，否则删除/取消一张草稿会把另一张在途单的同步状态一起抹掉。
        """
        if not order.task_id:
            return
        task = await self.tasks.get_by_id(order.task_id)
        if task is None:
            return
        if outsource_status is None:
            if task.outsource_order_id not in (None, order.id):
                return
            task.outsource_order_id = None
            task.outsource_status = None
            return
        task.outsource_order_id = order.id
        task.outsource_status = outsource_status

    async def _post_stock(
        self,
        order: OutsourceOrder,
        payload: Mapping[str, Any] | None,
        *,
        direction: str,
        qty: Any = None,
    ) -> None:
        """可选库存联动：默认不生成库存单（本系统无在制品仓）。"""
        if not bool(get(payload or {}, "postStock", False)):
            return
        from app.services.stock_service import StockService

        wo = await self.work_orders.get_by_id(order.wo_id)
        if wo is None:
            raise AppError(ErrorCode.NOT_FOUND, "工单不存在")
        lines = list(get(payload or {}, "lines") or [])
        if not lines:
            lines = [{"productId": wo.product_id, "qty": float(qty or dec(order.qty))}]
        body: dict[str, Any] = {"lines": lines}
        warehouse_id = get(payload or {}, "warehouseId")
        if warehouse_id not in (None, ""):
            body["warehouseId"] = int(warehouse_id)
        body["remark"] = f"委外单 {order.os_no} {'发出' if direction == 'OUT' else '回厂'}"
        await StockService(self.session).create_and_confirm(
            body,
            biz_type="OUTSOURCE_OUT" if direction == "OUT" else "OUTSOURCE_IN",
            biz_id=order.id,
            biz_no=order.os_no,
            order_type="OUT" if direction == "OUT" else "IN",
            wo_id=order.wo_id,
        )

    @staticmethod
    def _as_datetime(value: Any) -> dt.datetime | None:
        if value in (None, ""):
            return None
        if isinstance(value, dt.datetime):
            return value
        text = str(value)
        try:
            return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            try:
                return dt.datetime.strptime(text[:10], "%Y-%m-%d")
            except ValueError as exc:
                raise AppError(ErrorCode.VALIDATION, f"日期格式不正确：{value}") from exc


__all__ = ["OutsourceService"]
