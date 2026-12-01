"""报废单服务（MF-032 / QM-020）。

与「不良记录直接扣库存」不同，报废单是**可审计的独立单据**：

``草稿 → 待审批 → 已批准 → 已出库``，驳回后可再提交，草稿可撤销。

关键规则：

* BR-SC-001 报废数量必须大于 0；成本单价默认取产品标准成本，可手工覆盖；
* BR-SC-002 ``amount = qty × unit_cost``，是质量成本（报废损失）的唯一取数口径；
* BR-SC-003 只有「已批准」的报废单可以执行出库，出库一次入库单号留痕，不重复出；
* BR-SC-004 出库走库存服务（``biz_type=SCRAP_OUT``），库存余额与台账由库存服务保证；
* BR-SC-005 审批人不能是申请人（自制自批校验），驳回必须填原因。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.quality import ScrapOrder
from app.repositories.master_repo import (
    DefectItemRepo,
    ProductRepo,
    UnitRepo,
    WarehouseRepo,
)
from app.repositories.production_repo import TaskRepo, WorkOrderRepo
from app.repositories.system_repo import UserRepo
from app.repositories.trade_repo import ScrapOrderRepo
from app.schemas.serializer import page_payload, serialize_row
from app.services.base import BaseService, dec, get, q2, q4, required
from app.services.numbering import NumberService

STATUS_LABELS = {
    "DRAFT": "草稿",
    "PENDING": "待审批",
    "APPROVED": "已批准",
    "REJECTED": "已驳回",
    "EXECUTED": "已出库",
    "CANCELLED": "已撤销",
}

RESPONSIBILITY_LABELS = {
    "SELF": "本厂责任",
    "SUPPLIER": "供应商责任",
    "CUSTOMER": "客户责任",
    "OTHER": "其他",
}

#: 计入质量成本基数的状态
COST_STATUSES = ("APPROVED", "EXECUTED")


class ScrapService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.scraps = ScrapOrderRepo(session)
        self.products = ProductRepo(session)
        self.units = UnitRepo(session)
        self.warehouses = WarehouseRepo(session)
        self.defect_items = DefectItemRepo(session)
        self.tasks = TaskRepo(session)
        self.orders = WorkOrderRepo(session)
        self.users = UserRepo(session)
        self.numbering = NumberService(session)

    # ------------------------------------------------------------------ 公共
    async def meta(self) -> dict:
        return {
            "status": STATUS_LABELS,
            "responsibility": RESPONSIBILITY_LABELS,
            "scrapNoRule": await self._preview_no(),
        }

    async def _preview_no(self) -> str:
        """号码规则预览（不占号）。"""
        try:
            return await self.numbering.preview("scrap_order")
        except (AttributeError, AppError):
            return "SCyyyyMMdd###"

    async def _actor_name(self, user_id: int | None = None) -> str | None:
        uid = user_id or self.user_id
        if not uid:
            return None
        user = await self.users.get_by_id(int(uid))
        return getattr(user, "name", None) if user else None

    @staticmethod
    def _decorate(payload: dict) -> dict:
        status = str(payload.get("status") or "")
        payload["statusLabel"] = STATUS_LABELS.get(status, payload.get("status"))
        payload["responsibilityLabel"] = RESPONSIBILITY_LABELS.get(
            payload.get("responsibility") or ""
        )
        # 列表与详情给同一份可执行动作，前端按钮照此渲染，不重复实现状态机
        payload["allowedEvents"] = _allowed_events(status)
        return payload

    async def _next_no(self) -> str:
        for _ in range(5):
            no = await self.numbering.generate("scrap_order")
            if not await self.scraps.exists(scrap_no=no):
                return no
        raise AppError(ErrorCode.INTERNAL, "报废单号生成冲突，请重试")

    async def _default_warehouse(self):
        return await self.warehouses.default()

    # ------------------------------------------------------------------ 查询
    async def page(self, params: Mapping[str, Any]) -> dict:
        result = await self.scraps.paginate(params, scope=self.data_scope())
        items = [self._decorate(serialize_row(row)) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, scrap_id: int) -> dict:
        row = await self.scraps.require(scrap_id, message="报废单不存在")
        return self._decorate(serialize_row(row))

    async def stats(self, params: Mapping[str, Any]) -> dict:
        """顶部汇总卡：各状态单据数 + 报废损失金额。"""
        base = select(
            ScrapOrder.status,
            func.count(ScrapOrder.id),
            func.coalesce(func.sum(ScrapOrder.qty), 0),
            func.coalesce(func.sum(ScrapOrder.amount), 0),
        ).where(
            ScrapOrder.tenant_id == self.tenant_id,
            ScrapOrder.is_deleted == 0,
        )
        start = get(params, "dateFrom") or get(params, "start")
        end = get(params, "dateTo") or get(params, "end")
        if start:
            base = base.where(ScrapOrder.created_at >= _to_dt(start))
        if end:
            base = base.where(ScrapOrder.created_at < _to_dt(end, end_of_day=True))
        rows = (await self.session.execute(base.group_by(ScrapOrder.status))).all()
        by_status: dict[str, dict] = {}
        total_qty = 0.0
        total_amount = 0.0
        for status, count, qty, amount in rows:
            by_status[status] = {
                "count": int(count or 0),
                "qty": float(qty or 0),
                "amount": round(float(amount or 0), 2),
            }
            total_qty += float(qty or 0)
            if status in COST_STATUSES:
                total_amount += float(amount or 0)
        return {
            "byStatus": by_status,
            "statusLabels": STATUS_LABELS,
            "totalCount": sum(item["count"] for item in by_status.values()),
            "totalQty": round(total_qty, 4),
            "costAmount": round(total_amount, 2),
        }

    # ------------------------------------------------------------------ 写
    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        product = await self.products.require(
            required(payload, "productId", "报废产品"), message="产品不存在"
        )
        qty = q4(get(payload, "qty", 0))
        if qty <= 0:
            raise AppError(ErrorCode.QTY_RULE, "报废数量必须大于 0", detail={"field": "qty"})
        unit_cost = dec(get(payload, "unitCost")) or dec(product.standard_cost)
        unit = await self.units.get_by_id(product.unit_id) if product.unit_id else None
        warehouse = None
        if get(payload, "warehouseId"):
            warehouse = await self.warehouses.require(
                get(payload, "warehouseId"), message="仓库不存在"
            )
        else:
            warehouse = await self._default_warehouse()
        defect_item = None
        if get(payload, "defectItemId"):
            defect_item = await self.defect_items.get_by_id(get(payload, "defectItemId"))
        wo = None
        if get(payload, "woId"):
            wo = await self.orders.get_by_id(int(get(payload, "woId")))
        task = None
        if get(payload, "taskId"):
            task = await self.tasks.get_by_id(int(get(payload, "taskId")))

        row = ScrapOrder(
            tenant_id=self.tenant_id,
            scrap_no=await self._next_no(),
            wo_id=get(payload, "woId") or (wo.id if wo else None),
            wo_no=get(payload, "woNo") or (wo.wo_no if wo else None),
            task_id=get(payload, "taskId") or (task.id if task else None),
            process_id=get(payload, "processId") or (task.process_id if task else None),
            process_name=get(payload, "processName") or (task.process_name if task else None),
            product_id=product.id,
            product_code=product.code,
            product_name=product.name,
            unit_id=product.unit_id,
            unit_name=unit.name if unit else None,
            batch_no=get(payload, "batchNo"),
            warehouse_id=get(payload, "warehouseId") or (warehouse.id if warehouse else None),
            warehouse_name=get(payload, "warehouseName") or (warehouse.name if warehouse else None),
            qty=qty,
            unit_cost=unit_cost,
            amount=q2(qty * unit_cost),
            defect_item_id=get(payload, "defectItemId") or (defect_item.id if defect_item else None),
            defect_item_name=get(payload, "defectItemName")
            or (defect_item.name if defect_item else None),
            defect_record_id=get(payload, "defectRecordId"),
            reason=get(payload, "reason"),
            responsibility=get(payload, "responsibility") or "SELF",
            status="DRAFT",
            apply_user_id=self.user_id,
            apply_name=await self._actor_name(),
            created_by=self.user_id,
        )
        self.session.add(row)
        await self.session.flush()
        await self.write_custom_fields(ScrapOrder.__tablename__, row.id, payload)
        return self._decorate(serialize_row(row))

    @transactional
    async def update(self, scrap_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.scraps.require(scrap_id, message="报废单不存在")
        if row.status not in ("DRAFT", "REJECTED"):
            raise AppError(ErrorCode.INVALID_STATE, "仅草稿或已驳回的报废单可以编辑")
        if get(payload, "productId") not in (None, ""):
            product = await self.products.require(
                get(payload, "productId"), message="产品不存在"
            )
            unit = await self.units.get_by_id(product.unit_id) if product.unit_id else None
            row.product_id = product.id
            row.product_code = product.code
            row.product_name = product.name
            row.unit_id = product.unit_id
            row.unit_name = unit.name if unit else None
        if get(payload, "qty") is not None:
            qty = q4(get(payload, "qty"))
            if qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "报废数量必须大于 0", detail={"field": "qty"})
            row.qty = qty
        if get(payload, "unitCost") is not None:
            row.unit_cost = dec(get(payload, "unitCost"))
        for source, target in (
            ("batchNo", "batch_no"),
            ("reason", "reason"),
            ("responsibility", "responsibility"),
            ("woNo", "wo_no"),
            ("processName", "process_name"),
            ("defectItemName", "defect_item_name"),
        ):
            if get(payload, source) is not None:
                setattr(row, target, get(payload, source))
        if get(payload, "warehouseId") not in (None, ""):
            warehouse = await self.warehouses.require(
                get(payload, "warehouseId"), message="仓库不存在"
            )
            row.warehouse_id = warehouse.id
            row.warehouse_name = warehouse.name
        row.amount = q2(dec(row.qty) * dec(row.unit_cost))
        await self.session.flush()
        await self.write_custom_fields(ScrapOrder.__tablename__, row.id, payload)
        return self._decorate(serialize_row(row))

    @transactional
    async def submit(self, scrap_id: int) -> dict:
        row = await self.scraps.require(scrap_id, message="报废单不存在", for_update=True)
        row.status = _transit(row.status, "SUBMIT")
        row.reject_reason = None
        await self.session.flush()
        return self._decorate(serialize_row(row))

    @transactional
    async def withdraw(self, scrap_id: int) -> dict:
        """撤回审批，退回草稿。"""
        row = await self.scraps.require(scrap_id, message="报废单不存在", for_update=True)
        row.status = _transit(row.status, "WITHDRAW")
        await self.session.flush()
        return self._decorate(serialize_row(row))

    @transactional
    async def approve(self, scrap_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.scraps.require(scrap_id, message="报废单不存在", for_update=True)
        if row.apply_user_id and self.user_id and int(row.apply_user_id) == int(self.user_id):
            raise AppError(ErrorCode.FORBIDDEN_PERMISSION, "申请人不能审批自己提交的报废单")
        row.status = _transit(row.status, "APPROVE")
        row.approved_by = self.user_id
        row.approved_name = await self._actor_name()
        row.approved_at = dt.datetime.now()
        row.reject_reason = None
        await self.session.flush()
        return self._decorate(serialize_row(row))

    @transactional
    async def reject(self, scrap_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.scraps.require(scrap_id, message="报废单不存在", for_update=True)
        reason = get(payload, "reason") or get(payload, "rejectReason")
        if not reason:
            raise AppError(
                ErrorCode.MISSING_PARAM, "驳回原因必填", detail={"field": "reason"}
            )
        row.status = _transit(row.status, "REJECT")
        row.reject_reason = str(reason)[:255]
        row.approved_by = self.user_id
        row.approved_name = await self._actor_name()
        row.approved_at = dt.datetime.now()
        await self.session.flush()
        return self._decorate(serialize_row(row))

    @transactional
    async def execute(self, scrap_id: int, payload: Mapping[str, Any]) -> dict:
        """执行报废出库：生成 ``biz_type=SCRAP_OUT`` 的出库单并扣减库存。"""
        row = await self.scraps.require(scrap_id, message="报废单不存在", for_update=True)
        if row.status != "APPROVED":
            raise AppError(ErrorCode.INVALID_STATE, "只有已批准的报废单可以执行出库")
        if not row.product_id:
            raise AppError(ErrorCode.RULE_VIOLATION, "报废单缺少产品，无法出库")
        warehouse_id = get(payload, "warehouseId") or row.warehouse_id
        warehouse = (
            await self.warehouses.get_by_id(int(warehouse_id)) if warehouse_id else None
        ) or await self._default_warehouse()
        if warehouse is None:
            raise AppError(ErrorCode.RULE_VIOLATION, "没有可用仓库，无法执行报废出库")
        from app.services.stock_service import StockService

        order = await StockService(self.session).create_and_confirm(
            {
                "warehouseId": warehouse.id,
                "remark": f"报废单 {row.scrap_no} 报废出库",
                "srcDocType": "scrap_order",
                "lines": [
                    {
                        "productId": int(row.product_id),
                        "qty": float(row.qty),
                        "price": float(row.unit_cost or 0),
                        "batchNo": row.batch_no,
                    }
                ],
            },
            biz_type="SCRAP_OUT",
            biz_id=row.id,
            biz_no=row.scrap_no,
            order_type="OUT",
        )
        row.status = _transit(row.status, "EXECUTE")
        row.stock_order_id = int(order["id"]) if isinstance(order, dict) else None
        row.stock_order_no = (order.get("orderNo") or order.get("order_no")) if isinstance(order, dict) else None
        row.warehouse_id = warehouse.id
        row.warehouse_name = warehouse.name
        row.executed_at = dt.datetime.now()
        await self.session.flush()
        return self._decorate(serialize_row(row))

    @transactional
    async def cancel(self, scrap_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.scraps.require(scrap_id, message="报废单不存在", for_update=True)
        row.status = _transit(row.status, "CANCEL")
        row.cancel_reason = str(get(payload, "reason") or "手工撤销")[:255]
        await self.session.flush()
        return self._decorate(serialize_row(row))

    @transactional
    async def delete(self, scrap_id: int) -> dict:
        row = await self.scraps.require(scrap_id, message="报废单不存在")
        if row.status not in ("DRAFT", "CANCELLED"):
            raise AppError(ErrorCode.INVALID_STATE, "仅草稿或已撤销的报废单可以删除")
        await self.scraps.soft_delete(row)
        await self.session.flush()
        return {"id": scrap_id}


# --------------------------------------------------------------------------- 内部
_STATUS_MACHINE = {
    "DRAFT": {"SUBMIT": "PENDING", "CANCEL": "CANCELLED", "DELETE": "DELETED"},
    "PENDING": {
        "APPROVE": "APPROVED",
        "REJECT": "REJECTED",
        "WITHDRAW": "DRAFT",
    },
    "APPROVED": {"EXECUTE": "EXECUTED", "CANCEL": "CANCELLED"},
    "REJECTED": {"SUBMIT": "PENDING", "CANCEL": "CANCELLED"},
    "EXECUTED": {},
    "CANCELLED": {},
}


def _transit(current: str, event: str) -> str:
    from app.services.state_machines import transit

    return transit("scrap", current, event)


def _allowed_events(status: str) -> list[str]:
    return list(_STATUS_MACHINE.get(status, {}).keys())


def _to_dt(value: Any, *, end_of_day: bool = False) -> dt.datetime:
    if isinstance(value, dt.datetime):
        return value
    text = str(value)[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            moment = dt.datetime.strptime(text[: len(dt.datetime.now().strftime(fmt))], fmt)
            return moment + (dt.timedelta(days=1) if end_of_day and fmt == "%Y-%m-%d" else dt.timedelta())
        except ValueError:
            continue
    return dt.datetime.now()
