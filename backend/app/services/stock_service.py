"""库存服务：入库/出库/调拨/盘点、移动平均成本、可用量与预警、追溯。

层次约定：
- 单据生命周期（DRAFT→CONFIRMED→VOIDED）由状态机驱动；
- 所有库存变动统一走 :meth:`StockService._apply_move`，保证结存与流水一致；
- 结存写入使用行锁 + 移动加权平均成本（``avg_cost``）。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Iterable, Mapping

from sqlalchemy import func, select

from app.core.config import settings
from app.core.constants import label
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import Product, Warehouse
from app.models.stock import (
    Batch,
    InventoryAlert,
    StockBalance,
    StockOrder,
    StockOrderLine,
    SerialNo,
    StocktakeLine,
    StocktakeOrder,
    StockTxn,
)
from app.repositories.master_repo import BomRepo, ProductRepo, WarehouseRepo
from app.repositories.stock_repo import (
    BatchRepo,
    InventoryAlertRepo,
    SerialNoRepo,
    StockBalanceRepo,
    StockOrderLineRepo,
    StockOrderRepo,
    StockTxnRepo,
    StocktakeLineRepo,
    StocktakeOrderRepo,
)
from app.schemas.serializer import fmt_decimal, page_payload, serialize_list, serialize_row
from app.services.base import BaseService, ZERO, as_id_list, dec, get, q2, q4, q6, required
from app.services.numbering import NumberService
from app.services.state_machines import transit
from app.services.uom import UnitConverter

ORDER_TYPE_LABELS = {"IN": "入库", "OUT": "出库", "TRANSFER": "调拨", "ADJUST": "调整"}
NUMBER_RULE = {
    "IN": "stock_in",
    "OUT": "stock_out",
    "TRANSFER": "stock_transfer",
    "ADJUST": "stock_adjust",
}


class StockService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.orders = StockOrderRepo(session)
        self.lines = StockOrderLineRepo(session)
        self.txns = StockTxnRepo(session)
        self.balances = StockBalanceRepo(session)
        self.batches = BatchRepo(session)
        self.serials = SerialNoRepo(session)
        self.stocktakes = StocktakeOrderRepo(session)
        self.stocktake_lines = StocktakeLineRepo(session)
        self.alerts = InventoryAlertRepo(session)
        self.products = ProductRepo(session)
        self.warehouses = WarehouseRepo(session)
        self.boms = BomRepo(session)
        self.numbering = NumberService(session)
        self.uom = UnitConverter(session, self.tenant_id)

    # ================================================================= 单据查询
    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.orders.paginate(params)
        items = serialize_list(result.items)
        ids: set[int] = set()
        for item in items:
            for key in ("warehouseId", "toWarehouseId"):
                if item.get(key):
                    ids.add(int(item[key]))
        names = await self._warehouse_names(sorted(ids))
        for item in items:
            item["orderTypeLabel"] = ORDER_TYPE_LABELS.get(
                item.get("orderType"), item.get("orderType")
            )
            item["statusLabel"] = label("stock_order", item.get("status"))
            item["bizTypeLabel"] = label("stock_biz_type", item.get("bizType")) or item.get("bizType")
            item["warehouseName"] = (
                names.get(int(item["warehouseId"])) if item.get("warehouseId") else None
            )
            item["toWarehouseName"] = (
                names.get(int(item["toWarehouseId"])) if item.get("toWarehouseId") else None
            )
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="库存单据不存在")
        data = serialize_row(order)
        data["customFields"] = await self.read_custom_fields("stock_order", order.id)
        data["orderTypeLabel"] = ORDER_TYPE_LABELS.get(order.order_type, order.order_type)
        data["statusLabel"] = label("stock_order", order.status)
        data["bizTypeLabel"] = label("stock_biz_type", order.biz_type) or order.biz_type
        data["lines"] = serialize_list(await self.orders.lines(order.id))
        data["allowedEvents"] = ["CONFIRM"] if order.status == "DRAFT" else (
            ["VOID"] if order.status == "CONFIRMED" else []
        )
        return data

    @transactional
    async def update_draft(self, order_id: int, payload: Mapping[str, Any]) -> dict:
        """修改草稿单据（BR-INV-010：草稿可改可删，已确认单据不可改）。"""
        order = await self.orders.require(order_id, message="库存单据不存在")
        if order.status != "DRAFT":
            raise AppError(
                ErrorCode.INVALID_STATE,
                "只有草稿状态的单据可以修改",
                detail={"current": order.status},
            )
        if payload.get("warehouseId") is not None:
            warehouse = await self._warehouse(required(payload, "warehouseId", "仓库"))
            order.warehouse_id = warehouse.id
            order.warehouse_name = warehouse.name
        if order.order_type == "TRANSFER" and payload.get("toWarehouseId") is not None:
            to_warehouse = await self._warehouse(required(payload, "toWarehouseId", "调出仓库"))
            if to_warehouse.id == order.warehouse_id:
                raise AppError(ErrorCode.VALIDATION, "调拨的调出与调入仓库不能相同")
            order.to_warehouse_id = to_warehouse.id
            order.to_warehouse_name = to_warehouse.name
        for field, column in (
            ("bizType", "biz_type"),
            ("partnerId", "partner_id"),
            ("partnerName", "partner_name"),
            ("srcDocType", "src_doc_type"),
            ("srcDocId", "src_doc_id"),
            ("srcDocNo", "src_doc_no"),
            ("woId", "wo_id"),
            ("remark", "remark"),
        ):
            if field in payload:
                setattr(order, column, payload.get(field))
        if payload.get("lines") is not None:
            for line in await self.orders.lines(order.id):
                await self.lines.soft_delete(line)
            await self.session.flush()
            await self._write_lines(
                order, payload.get("lines") or [], to_warehouse_id=order.to_warehouse_id
            )
        await self._recalc_order(order)
        await self.write_custom_fields("stock_order", order.id, payload)
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def delete_draft(self, order_id: int) -> dict:
        """删除草稿单据（软删；已确认单据只能作废）。"""
        order = await self.orders.require(order_id, message="库存单据不存在")
        if order.status != "DRAFT":
            raise AppError(
                ErrorCode.INVALID_STATE,
                "只有草稿状态的单据可以删除，已审核单据请作废",
                detail={"current": order.status},
            )
        for line in await self.orders.lines(order.id):
            await self.lines.soft_delete(line)
        await self.orders.soft_delete(order)
        await self.clear_custom_fields("stock_order", order_id)
        await self.session.flush()
        return {"id": order_id, "deleted": True}

    # ================================================================= 单据写入
    @transactional
    async def create(self, payload: Mapping[str, Any], *, confirm: bool = False) -> dict:
        order_type = str(get(payload, "orderType") or "IN").upper()
        if order_type not in ORDER_TYPE_LABELS:
            raise AppError(ErrorCode.ENUM_INVALID, "单据类型不合法", detail={"field": "orderType"})
        biz_type = str(get(payload, "bizType") or f"{order_type}_MANUAL").upper()
        warehouse = await self._warehouse(required(payload, "warehouseId", "仓库"))
        to_warehouse = None
        if order_type == "TRANSFER":
            to_warehouse = await self._warehouse(required(payload, "toWarehouseId", "调出仓库"))
            if to_warehouse.id == warehouse.id:
                raise AppError(ErrorCode.VALIDATION, "调拨的调出与调入仓库不能相同")

        order = StockOrder(
            tenant_id=self.tenant_id,
            order_no=await self.numbering.generate(NUMBER_RULE[order_type]),
            order_type=order_type,
            biz_type=biz_type,
            status="DRAFT",
            warehouse_id=warehouse.id,
            warehouse_name=warehouse.name,
            to_warehouse_id=to_warehouse.id if to_warehouse else None,
            to_warehouse_name=to_warehouse.name if to_warehouse else None,
            partner_id=get(payload, "partnerId"),
            partner_name=get(payload, "partnerName"),
            src_doc_type=get(payload, "srcDocType"),
            src_doc_id=get(payload, "srcDocId"),
            src_doc_no=get(payload, "srcDocNo"),
            wo_id=get(payload, "woId"),
            remark=get(payload, "remark"),
            expiry_override_reason=get(payload, "expiryOverrideReason"),
            created_by=self.user_id,
        )
        self.session.add(order)
        await self.session.flush()
        await self._write_lines(order, get(payload, "lines") or [], to_warehouse_id=order.to_warehouse_id)
        await self._recalc_order(order)
        await self.write_custom_fields("stock_order", order.id, payload, enforce_required=True)
        if confirm:
            await self._confirm(order)
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def create_and_confirm(
        self,
        payload: Mapping[str, Any],
        *,
        biz_type: str,
        biz_id: int | None = None,
        biz_no: str | None = None,
        order_type: str = "OUT",
        wo_id: int | None = None,
    ) -> dict:
        """供生产等上游模块调用：一步创建并确认库存单。"""
        data = {
            **payload,
            "orderType": order_type,
            "bizType": biz_type,
            "srcDocType": payload.get("srcDocType") or biz_type,
            "srcDocId": payload.get("srcDocId") or biz_id,
            "srcDocNo": payload.get("srcDocNo") or biz_no,
        }
        if wo_id and not data.get("woId"):
            data["woId"] = wo_id
        return await self.create(data, confirm=True)

    @staticmethod
    def _as_expire_at(value: Any) -> dt.datetime | None:
        """解析行上的 ``expireAt``：接受 ISO 日期/时间，空值返回 ``None``。"""
        if not value:
            return None
        if isinstance(value, dt.datetime):
            return value
        if isinstance(value, dt.date):
            return dt.datetime.combine(value, dt.time())
        text = str(value).strip().replace("/", "-")
        if not text:
            return None
        try:
            if len(text) <= 10:
                return dt.datetime.combine(dt.date.fromisoformat(text), dt.time())
            return dt.datetime.fromisoformat(text)
        except ValueError as exc:
            raise AppError(
                ErrorCode.VALIDATION,
                f"到期日格式不正确：{value}",
                detail={"field": "expireAt"},
            ) from exc

    async def _derive_expire_at(self, product_id: int) -> dt.datetime | None:
        """按产品保质期推算到期日（F-PLT-003）；未配置保质期返回 ``None``。"""
        product = await self.products.get_by_id(product_id)
        days = int(getattr(product, "shelf_life_days", 0) or 0) if product else 0
        if days <= 0:
            return None
        return dt.datetime.now() + dt.timedelta(days=days)

    @staticmethod
    def _assert_not_expired(batch: Batch, order: StockOrder) -> None:
        """已过保质期的批次禁止出库，除有书面覆盖原因（F-PLT-003）。"""
        expire_at = getattr(batch, "expire_at", None)
        if expire_at is None or expire_at > dt.datetime.now():
            return
        reason = (getattr(order, "expiry_override_reason", None) or "").strip()
        if reason:
            return
        raise AppError(
            ErrorCode.RULE_VIOLATION,
            f"批次「{batch.batch_no}」已于 {expire_at:%Y-%m-%d} 过期，不能出库；"
            "如确需出库请填写覆盖原因",
            detail={
                "batchNo": batch.batch_no,
                "productId": batch.product_id,
                "expireAt": expire_at.strftime("%Y-%m-%d"),
                "field": "expiryOverrideReason",
            },
        )

    @staticmethod
    def _assert_batch_usable(batch: Batch, order: StockOrder) -> None:
        """已锁定批次禁止出库（WM-022）；锁定由效期扫描、质检或人工触发。"""
        reason = (getattr(batch, "lock_reason", None) or "").strip()
        if not reason:
            return
        source = str(getattr(batch, "lock_source", None) or "").upper()
        source_label = {
            "EXPIRY": "效期自动锁定",
            "QC": "质检锁定",
            "CONCESSION": "让步接收锁定",
            "MANUAL": "人工锁定",
        }.get(source, "锁定")
        raise AppError(
            ErrorCode.RULE_VIOLATION,
            f"批次「{batch.batch_no}」已{source_label}，不能出库：{reason}",
            detail={
                "batchNo": batch.batch_no,
                "productId": batch.product_id,
                "lockReason": reason,
                "lockSource": source or None,
                "field": "batchNo",
            },
        )

    async def _write_lines(
        self, order: StockOrder, lines: Iterable[Mapping[str, Any]], *, to_warehouse_id: int | None
    ) -> list[StockOrderLine]:
        rows: list[StockOrderLine] = []
        for index, line in enumerate(lines, start=1):
            product = await self.products.require(
                required(line, "productId", "物料"), message="物料不存在"
            )
            input_qty = q4(get(line, "qty", 0))
            if input_qty <= 0:
                raise AppError(
                    ErrorCode.QTY_RULE, "数量必须大于 0",
                    detail={"line": index, "field": "qty"},
                )
            # F-PLT-002：qty 按「录入单位」解释，落库前换算为主单位（BR-PLT-020）
            conv = await self.uom.snapshot(product, input_qty, get(line, "unitId"))
            qty = conv["qty"]
            if qty <= 0:
                raise AppError(
                    ErrorCode.QTY_RULE, "换算后的主单位数量必须大于 0",
                    detail={"line": index, "field": "qty", "baseQty": float(qty)},
                )
            batch_no = get(line, "batchNo")
            serial_nos = list(get(line, "serialNos") or []) or None
            if batch_no:
                from app.services import feature_gate

                await feature_gate.require(self.session, "BATCH")
            if serial_nos:
                from app.services import feature_gate

                await feature_gate.require(self.session, "SERIAL")
            price = dec(get(line, "price", 0))
            row = StockOrderLine(
                tenant_id=self.tenant_id,
                order_id=order.id,
                seq=index,
                product_id=product.id,
                product_code=product.code,
                product_name=product.name,
                unit_id=conv["unit_id"],
                unit_name=conv["unit_name"],
                qty=qty,
                input_qty=conv["input_qty"],
                input_unit_id=conv["input_unit_id"],
                input_unit_name=conv["input_unit_name"],
                unit_rate_snapshot=conv["unit_rate_snapshot"],
                price=price,
                amount=q2(qty * price),
                warehouse_id=order.warehouse_id,
                to_warehouse_id=to_warehouse_id,
                location_id=get(line, "locationId"),
                to_location_id=get(line, "toLocationId"),
                batch_no=batch_no,
                serial_nos=serial_nos,
                src_line_id=get(line, "srcLineId"),
                expire_at=self._as_expire_at(get(line, "expireAt")),
            )
            self.session.add(row)
            rows.append(row)
        await self.session.flush()
        return rows

    async def _recalc_order(self, order: StockOrder) -> None:
        rows = await self.orders.lines(order.id)
        order.total_qty = q4(sum((dec(row.qty) for row in rows), ZERO))
        order.total_amount = q2(sum((dec(row.amount) for row in rows), ZERO))

    # ================================================================= 单据确认
    @transactional
    async def confirm(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="库存单据不存在")
        await self._confirm(order)
        await self.session.flush()
        return await self.detail(order.id)

    async def _confirm(self, order: StockOrder) -> None:
        if order.status == "CONFIRMED":
            # 幂等语义外的重复确认：按文档返回 40909（DOC_CONFIRMED）
            raise AppError(ErrorCode.DOC_CONFIRMED, "单据已确认，请勿重复操作",
                           detail={"current": order.status})
        if order.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, f"单据当前状态 {order.status} 不可确认",
                           detail={"current": order.status})
        rows = await self.orders.lines(order.id)
        if not rows:
            raise AppError(ErrorCode.RULE_VIOLATION, "单据没有明细，不能确认")
        if order.order_type in ("OUT", "TRANSFER"):
            if order.order_type == "TRANSFER":
                for row in rows:
                    await self._precheck_negative(row.product_id, order.warehouse_id,
                                                  row.location_id, row.batch_no, dec(row.qty))
            else:
                for row in rows:
                    await self._precheck_negative(row.product_id, order.warehouse_id,
                                                  row.location_id, row.batch_no, dec(row.qty))
        order.status = transit("stock_order", order.status, "CONFIRM")
        order.confirmed_at = dt.datetime.now()
        order.confirmed_by = self.user_id

        if order.order_type == "TRANSFER":
            for row in rows:
                await self._apply_move(
                    product_id=row.product_id, product_code=row.product_code,
                    product_name=row.product_name, warehouse_id=order.warehouse_id or 0,
                    location_id=row.location_id, batch_no=row.batch_no,
                    qty=dec(row.qty), direction=-1, unit_cost=dec(row.price),
                    biz_type=order.biz_type, biz_id=order.id, biz_no=order.order_no,
                    biz_line_id=row.id, **self._conv_args(row),
                )
                await self._apply_move(
                    product_id=row.product_id, product_code=row.product_code,
                    product_name=row.product_name, warehouse_id=row.to_warehouse_id or order.to_warehouse_id or 0,
                    location_id=row.to_location_id, batch_no=row.batch_no,
                    qty=dec(row.qty), direction=1, unit_cost=dec(row.price),
                    biz_type=order.biz_type, biz_id=order.id, biz_no=order.order_no,
                    biz_line_id=row.id, **self._conv_args(row),
                )
            return

        direction = 1 if order.order_type == "IN" else -1
        if order.order_type == "ADJUST":
            # 调整单本身无方向列：以 bizType 后缀区分盘盈(``_IN``)/盘亏(``_OUT``)，默认减
            direction = 1 if str(order.biz_type or "").upper().endswith("_IN") else -1
        for row in rows:
            await self._apply_move(
                product_id=row.product_id, product_code=row.product_code,
                product_name=row.product_name, warehouse_id=order.warehouse_id or 0,
                location_id=row.location_id, batch_no=row.batch_no,
                qty=dec(row.qty), direction=direction, unit_cost=dec(row.price),
                biz_type=order.biz_type, biz_id=order.id, biz_no=order.order_no,
                biz_line_id=row.id, **self._conv_args(row),
            )
        if order.order_type != "TRANSFER":
            await self._sync_batches(rows, order, direction=direction)
        await self._sync_alerts(rows)

    @transactional
    async def void(self, order_id: int, payload: Mapping[str, Any]) -> dict:
        order = await self.orders.require(order_id, message="库存单据不存在")
        reason = get(payload, "reason") or get(payload, "voidReason")
        if not reason:
            raise AppError(ErrorCode.MISSING_PARAM, "作废原因必填", detail={"field": "reason"})
        if order.status != "CONFIRMED":
            raise AppError(ErrorCode.INVALID_STATE, "只有已确认单据可以作废")
        order.status = transit("stock_order", order.status, "VOID")
        order.voided_at = dt.datetime.now()
        order.void_reason = str(reason)[:255]
        for txn in await self.txns.by_biz(order.biz_type, order.id):
            await self._revert_txn(txn)
        rows = await self.orders.lines(order.id)
        if order.order_type != "TRANSFER":
            direction = 1 if order.order_type == "IN" else -1
            if order.order_type == "ADJUST":
                direction = 1 if str(order.biz_type or "").upper().endswith("_IN") else -1
            await self._sync_batches(rows, order, direction=-direction)
        await self._sync_alerts(rows)
        await self.session.flush()
        return await self.detail(order.id)

    # ================================================================= 库存变动
    async def _precheck_negative(
        self, product_id: int, warehouse_id: int | None, location_id: int | None,
        batch_no: str | None, qty: Decimal,
    ) -> None:
        if settings.allow_negative_stock:
            return
        balance = await self.balances.lock_row(product_id, warehouse_id or 0, location_id, batch_no)
        # BR-INV-002：按「可用量 = 现存量 − 已分配」校验，而不是现存量
        available = q4(dec(balance.qty) - dec(balance.locked_qty)) if balance else ZERO
        if available < qty:
            product = await self.products.get_by_id(product_id)
            name = product.name if product is not None else str(product_id)
            raise AppError(
                ErrorCode.STOCK_NOT_ENOUGH,
                f"{name} 可用库存不足（可用 {fmt_decimal(available, 4)}，"
                f"请求 {fmt_decimal(q4(qty), 4)}）",
                detail={
                    "productId": product_id,
                    "available": float(available),
                    "requested": float(qty),
                },
            )

    async def _apply_move(
        self,
        *,
        product_id: int,
        product_code: str | None,
        product_name: str | None,
        warehouse_id: int,
        location_id: int | None,
        batch_no: str | None,
        qty: Decimal,
        direction: int,
        unit_cost: Decimal | None,
        biz_type: str,
        biz_id: int | None,
        biz_no: str | None,
        biz_line_id: int | None = None,
        remark: str | None = None,
        unit_id: int | None = None,
        unit_name: str | None = None,
        input_qty: Decimal | None = None,
        input_unit_id: int | None = None,
        input_unit_name: str | None = None,
        unit_rate_snapshot: Decimal | None = None,
    ) -> StockTxn:
        if warehouse_id <= 0:
            raise AppError(ErrorCode.MISSING_PARAM, "仓库未指定", detail={"field": "warehouseId"})
        if unit_id is None:
            # 未显式传入时按产品主单位补齐，保证 stock_balance.unit_id 恒为主单位快照
            product = await self.products.get_by_id(product_id)
            unit_id = getattr(product, "unit_id", None)
            unit_name = unit_name or getattr(product, "unit_name", None)
        if input_qty is None:
            input_qty = qty
        if input_unit_id is None:
            input_unit_id = unit_id
            input_unit_name = input_unit_name or unit_name
        if unit_rate_snapshot is None:
            unit_rate_snapshot = Decimal("1")

        balance = await self.balances.lock_row(product_id, warehouse_id, location_id, batch_no)
        if balance is None:
            balance = StockBalance(
                tenant_id=self.tenant_id,
                product_id=product_id,
                warehouse_id=warehouse_id,
                location_id=int(location_id or 0),
                batch_no=batch_no or "",
                unit_id=unit_id,
                qty=ZERO,
                locked_qty=ZERO,
                avg_cost=ZERO,
            )
            self.session.add(balance)
            await self.session.flush()

        if balance.unit_id is None and unit_id is not None:
            balance.unit_id = unit_id

        current = dec(balance.qty)
        cost = dec(unit_cost) if unit_cost is not None else dec(balance.avg_cost)
        if cost <= ZERO and dec(balance.avg_cost) > ZERO:
            # 上游单据（领料 / 退料 / 盘盈亏）不传单价时按移动加权平均计价：
            # 出库取均价作成本，退料按均价恢复；否则 0 元出库会让订单成本、
            # 毛利恒为 0（FN-016），0 元退料还会把库存均价拉低。
            cost = dec(balance.avg_cost)
        if direction > 0:
            new_qty = q4(current + qty)
            if new_qty > 0:
                balance.avg_cost = q6((current * dec(balance.avg_cost) + qty * cost) / new_qty)
            balance.qty = new_qty
        else:
            new_qty = q4(current - qty)
            if new_qty < 0 and not settings.allow_negative_stock:
                raise AppError(
                    ErrorCode.STOCK_NOT_ENOUGH, "库存不足，不能出库",
                    detail={"productId": product_id, "available": float(current),
                            "requested": float(qty)},
                )
            balance.qty = new_qty
        balance.version = int(balance.version or 1) + 1

        txn = StockTxn(
            tenant_id=self.tenant_id,
            txn_no=None,
            product_id=product_id,
            product_code=product_code,
            product_name=product_name,
            warehouse_id=warehouse_id,
            location_id=location_id,
            batch_no=batch_no,
            direction=1 if direction > 0 else -1,
            qty=q4(qty),
            unit_id=unit_id,
            unit_name=unit_name,
            input_qty=q4(input_qty),
            input_unit_id=input_unit_id,
            input_unit_name=input_unit_name,
            unit_rate_snapshot=unit_rate_snapshot,
            unit_cost=q6(cost),
            amount=q2(qty * cost),
            biz_type=biz_type,
            biz_id=biz_id,
            biz_no=biz_no,
            biz_line_id=biz_line_id,
            balance_after=balance.qty,
            operator_id=self.user_id,
            occurred_at=dt.datetime.now(),
            remark=remark,
        )
        self.session.add(txn)
        await self.session.flush()
        txn.txn_no = f"TXN{txn.id:08d}"
        return txn

    async def _revert_txn(self, txn: StockTxn) -> None:
        await self._apply_move(
            product_id=txn.product_id,
            product_code=txn.product_code,
            product_name=txn.product_name,
            warehouse_id=txn.warehouse_id,
            location_id=txn.location_id,
            batch_no=txn.batch_no,
            qty=dec(txn.qty),
            direction=-txn.direction,
            unit_cost=dec(txn.unit_cost),
            biz_type=f"{txn.biz_type}_VOID",
            biz_id=txn.biz_id,
            biz_no=txn.biz_no,
            remark="单据作废冲回",
            **self._conv_args(txn),
        )

    @staticmethod
    def _conv_args(row: Any) -> dict[str, Any]:
        """从单据行/流水取多单位留痕列，供 ``_apply_move`` 透传（BR-PLT-020）。"""
        input_qty = getattr(row, "input_qty", None)
        rate = getattr(row, "unit_rate_snapshot", None)
        return {
            "unit_id": getattr(row, "unit_id", None),
            "unit_name": getattr(row, "unit_name", None),
            "input_qty": dec(input_qty) if input_qty is not None else None,
            "input_unit_id": getattr(row, "input_unit_id", None),
            "input_unit_name": getattr(row, "input_unit_name", None),
            "unit_rate_snapshot": dec(rate) if rate is not None else None,
        }

    async def _sync_batches(self, rows: Iterable[StockOrderLine],
                            order: StockOrder, *, direction: int = 1) -> None:
        """批次/序列号台账随出入库变化（`/stock/batches`、追溯依赖此台账）。

        ``direction > 0``：入库登记/累加批次、序列号置 ``IN_STOCK``；
        ``direction < 0``：出库按批次扣减（用完置 ``CONSUMED``）、序列号置 ``OUT_STOCK``。
        作废时反向调用即可回滚台账（BR-INV-012）。
        """
        for row in rows:
            if row.batch_no:
                batch = await self.batches.find_one(
                    batch_no=row.batch_no, product_id=row.product_id
                )
                if direction > 0:
                    expire_at = getattr(row, "expire_at", None)
                    if expire_at is None:
                        expire_at = await self._derive_expire_at(row.product_id)
                    if batch is None:
                        self.session.add(Batch(
                            tenant_id=self.tenant_id,
                            batch_no=row.batch_no,
                            product_id=row.product_id,
                            wo_id=order.wo_id,
                            qty=dec(row.qty),
                            produced_at=dt.datetime.now(),
                            expire_at=expire_at,
                            status="ACTIVE",
                        ))
                    else:
                        batch.qty = q4(dec(batch.qty) + dec(row.qty))
                        if batch.status == "CONSUMED":
                            batch.status = "ACTIVE"
                        if batch.expire_at is None and expire_at is not None:
                            batch.expire_at = expire_at
                elif batch is not None:
                    if order.order_type in ("OUT", "TRANSFER"):
                        self._assert_batch_usable(batch, order)
                        self._assert_not_expired(batch, order)
                    remain = q4(dec(batch.qty) - dec(row.qty))
                    batch.qty = remain if remain > 0 else ZERO
                    if remain <= 0:
                        batch.status = "CONSUMED"
            for serial_no in row.serial_nos or []:
                exists = await self.serials.find_one(
                    serial_no=serial_no, product_id=row.product_id
                )
                if direction > 0:
                    if exists is None:
                        self.session.add(SerialNo(
                            tenant_id=self.tenant_id,
                            serial_no=serial_no,
                            product_id=row.product_id,
                            batch_no=row.batch_no,
                            wo_id=order.wo_id,
                            warehouse_id=row.warehouse_id,
                            status="IN_STOCK",
                        ))
                    else:
                        exists.status = "IN_STOCK"
                        exists.warehouse_id = row.warehouse_id
                elif exists is not None:
                    exists.status = "OUT_STOCK"
        await self.session.flush()

    async def _sync_alerts(self, rows: Iterable[StockOrderLine]) -> None:
        """按安全库存同步预警：低于阈值新建/刷新，恢复后自动关闭（BR-INV-003）。"""
        seen: set[int] = set()
        for row in rows:
            if row.product_id in seen:
                continue
            seen.add(row.product_id)
            product: Product | None = await self.products.get_by_id(row.product_id)
            if product is None:
                continue
            safety = dec(getattr(product, "safety_stock", 0))
            total = q4(dec(await self.balances.total_qty(row.product_id)))
            existing = await self.alerts.open_alert(row.product_id, row.warehouse_id)
            if safety > 0 and total < safety:
                if existing is None:
                    self.session.add(InventoryAlert(
                        tenant_id=self.tenant_id,
                        product_id=row.product_id,
                        warehouse_id=row.warehouse_id,
                        alert_type="BELOW_SAFETY",
                        threshold=safety,
                        current_qty=total,
                        level="CRITICAL" if total <= 0 else "WARN",
                        status="OPEN",
                    ))
                    # IF-22：库存低位事件推送（仅首次触发，避免每次刷新重复推送）
                    from app.services.webhook_service import WebhookService

                    warehouse = await self.warehouses.get_by_id(row.warehouse_id)
                    await WebhookService(self.session).emit(
                        "inventory.low", entity="product", entity_id=row.product_id,
                        data={
                            "productCode": product.code,
                            "productName": product.name,
                            "warehouseName": warehouse.name if warehouse else None,
                            "qty": float(total),
                            "safeQty": float(safety),
                        },
                    )
                else:
                    existing.threshold = safety
                    existing.current_qty = total
                    existing.level = "CRITICAL" if total <= 0 else "WARN"
            elif existing is not None:
                existing.status = "CLOSED"
                existing.handled_at = dt.datetime.now()
                existing.current_qty = total
                existing.note = (existing.note or "") or "库存已恢复至安全库存以上，系统自动关闭"
        await self.session.flush()

    # ================================================================= 结存与流水
    async def balance_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.balances.paginate_with_product(params)
        items = [self._balance_row(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    def _balance_row(self, row: Any) -> dict:
        """结存行（联表 Row）→ 接口字典：展示字段 + 数值统一定长字符串。"""
        balance: StockBalance = row[0]
        data = serialize_row(balance)
        qty = dec(balance.qty)
        locked = dec(balance.locked_qty)
        avg = dec(balance.avg_cost)
        safety = dec(row.p_safety)
        data.update(
            {
                "productCode": row.p_code,
                "productName": row.p_name,
                "specification": row.p_spec,
                "category": row.p_category,
                "unit": row.p_unit,
                "safetyStock": fmt_decimal(safety, 4),
                "warehouseCode": row.w_code,
                "warehouseName": row.w_name,
                "locationCode": row.loc_code,
                "locationName": row.loc_name,
                "qty": fmt_decimal(qty, 4),
                "lockedQty": fmt_decimal(locked, 4),
                "availableQty": fmt_decimal(q4(qty - locked), 4),
                "avgCost": fmt_decimal(avg, 6),
                "amount": fmt_decimal(q2(qty * avg), 2),
                "belowSafety": safety > 0 and qty < safety,
                "batchNo": balance.batch_no or None,
            }
        )
        return data

    async def balances_of_product(self, product_id: int) -> dict:
        product = await self.products.require(product_id, message="物料不存在")
        rows = await self.balances.list_for_product(product_id)
        items = []
        for row in rows:
            qty = dec(row.qty)
            locked = dec(row.locked_qty)
            items.append(
                {
                    **serialize_row(row),
                    "qty": fmt_decimal(qty, 4),
                    "lockedQty": fmt_decimal(locked, 4),
                    "availableQty": fmt_decimal(q4(qty - locked), 4),
                    "avgCost": fmt_decimal(dec(row.avg_cost), 6),
                    "amount": fmt_decimal(q2(qty * dec(row.avg_cost)), 2),
                    "batchNo": row.batch_no or None,
                }
            )
        total_qty = q4(sum((dec(row.qty) for row in rows), ZERO))
        total_amount = q2(sum((dec(row.qty) * dec(row.avg_cost) for row in rows), ZERO))
        return {
            "productId": product.id,
            "productCode": product.code,
            "productName": product.name,
            "specification": getattr(product, "spec", None),
            "unit": getattr(product, "unit_name", None),
            "safetyStock": fmt_decimal(dec(getattr(product, "safety_stock", 0)), 4),
            "list": items,
            # 聚合值保持 JSON 数字（口径见 var/doc-gaps.md），列值才用定点字符串
            "totalQty": float(total_qty),
            "totalAmount": float(total_amount),
        }

    async def txn_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.txns.paginate_with_warehouse(params)
        items = []
        for row in result.items:
            txn: StockTxn = row[0]
            data = serialize_row(txn)
            direction = int(txn.direction)
            data.update(
                {
                    "warehouseName": row.w_name,
                    "locationCode": row.loc_code,
                    "direction": direction,
                    "directionLabel": label("direction", str(direction)),
                    "bizTypeLabel": label("stock_biz_type", txn.biz_type) or txn.biz_type,
                    "amount": fmt_decimal(dec(txn.amount), 2),
                    "balanceAfter": fmt_decimal(dec(txn.balance_after), 4),
                    "batchNo": txn.batch_no or None,
                }
            )
            items.append(data)
        return page_payload(items, result.total, result.page, result.page_size)

    async def txn_identity(self, params: Mapping[str, Any]) -> dict:
        """「期初 + 入库 − 出库 = 期末」恒等式校验（F-INV-007 / AC-INV-060）。"""
        product_id = int(required(params, "productId", "物料"))
        product = await self.products.require(product_id, message="物料不存在")
        warehouse_id = get(params, "warehouseId")
        start = self._parse_moment(get(params, "dateFrom"))
        end = self._parse_moment(get(params, "dateTo"))

        stmt = self.txns.query().where(StockTxn.product_id == product_id)
        if warehouse_id:
            stmt = stmt.where(StockTxn.warehouse_id == int(warehouse_id))
        rows = list((await self.session.execute(stmt.order_by(StockTxn.occurred_at.asc()))).scalars().all())

        opening = ZERO
        in_qty = ZERO
        out_qty = ZERO
        for row in rows:
            moment = row.occurred_at
            signed = dec(row.qty) * int(row.direction)
            if start is not None and moment < start:
                opening += signed
            elif end is not None and moment >= end:
                continue
            elif signed > 0:
                in_qty += dec(row.qty)
            else:
                out_qty += dec(row.qty)
        closing = q4(opening + in_qty - out_qty)

        expected = q4(dec(await self.balances.total_qty(product_id, int(warehouse_id) if warehouse_id else None)))
        diff = q4(expected - closing)
        return {
            "productId": product_id,
            "productCode": product.code,
            "productName": product.name,
            "warehouseId": int(warehouse_id) if warehouse_id else None,
            "dateFrom": get(params, "dateFrom"),
            "dateTo": get(params, "dateTo"),
            "openingQty": fmt_decimal(q4(opening), 4),
            "inQty": fmt_decimal(q4(in_qty), 4),
            "outQty": fmt_decimal(q4(out_qty), 4),
            "closingQty": fmt_decimal(closing, 4),
            "balanceQty": fmt_decimal(q4(expected), 4),
            "diffQty": fmt_decimal(diff, 4),
            "ok": abs(diff) < Decimal("0.0001"),
        }

    @staticmethod
    def _parse_moment(value: Any) -> dt.datetime | None:
        if not isinstance(value, str) or not value:
            return None
        try:
            return dt.datetime.fromisoformat(value)
        except ValueError:
            return None

    async def summary(self, params: Mapping[str, Any]) -> dict:
        warehouse_id = get(params, "warehouseId")
        stmt = self.balances.query()
        if warehouse_id:
            stmt = stmt.where(StockBalance.warehouse_id == int(warehouse_id))
        rows = list((await self.session.execute(stmt)).scalars().all())
        by_warehouse: dict[int, dict] = {}
        for row in rows:
            bucket = by_warehouse.setdefault(
                row.warehouse_id,
                {"warehouseId": row.warehouse_id, "skuCount": 0, "qty": ZERO, "amount": ZERO},
            )
            bucket["skuCount"] += 1
            bucket["qty"] += dec(row.qty)
            bucket["amount"] += dec(row.qty) * dec(row.avg_cost)
        return {
            "skuCount": len(rows),
            "totalQty": float(q4(sum((dec(row.qty) for row in rows), ZERO))),
            "totalAmount": round(float(sum((dec(row.qty) * dec(row.avg_cost) for row in rows), ZERO)), 2),
            "warehouses": [
                {**item, "qty": float(q4(item["qty"])), "amount": round(float(item["amount"]), 2)}
                for item in by_warehouse.values()
            ],
        }

    async def overview(self, params: Mapping[str, Any]) -> dict:
        """库存总览（INV-01 / INV-10 的 KPI 一次取回）。"""
        warehouse_id = get(params, "warehouseId")
        stmt = (
            select(
                StockBalance.warehouse_id,
                Product.safety_stock,
                StockBalance.qty,
                StockBalance.locked_qty,
                StockBalance.avg_cost,
            )
            .join(Product, Product.id == StockBalance.product_id)
            .where(StockBalance.tenant_id == self.tenant_id)
        )
        if warehouse_id:
            stmt = stmt.where(StockBalance.warehouse_id == int(warehouse_id))
        rows = (await self.session.execute(stmt)).all()

        sku_count = len(rows)
        zero_sku = 0
        below_safety = 0
        total_qty = ZERO
        total_amount = ZERO
        warehouses: set[int] = set()
        by_warehouse: dict[int, dict] = {}
        for row in rows:
            qty = dec(row.qty)
            amount = qty * dec(row.avg_cost)
            total_qty += qty
            total_amount += amount
            warehouses.add(int(row.warehouse_id))
            if qty <= 0:
                zero_sku += 1
            safety = dec(row.safety_stock)
            if safety > 0 and qty < safety:
                below_safety += 1
            bucket = by_warehouse.setdefault(
                int(row.warehouse_id), {"warehouseId": int(row.warehouse_id), "skuCount": 0,
                                        "qty": ZERO, "amount": ZERO}
            )
            bucket["skuCount"] += 1
            bucket["qty"] += qty
            bucket["amount"] += amount

        names = await self._warehouse_names(list(warehouses))
        open_alerts = int(
            (
                await self.session.execute(
                    select(func.count()).select_from(InventoryAlert).where(
                        InventoryAlert.tenant_id == self.tenant_id,
                        InventoryAlert.status == "OPEN",
                    )
                )
            ).scalar()
            or 0
        )
        start = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        today = (
            await self.session.execute(
                select(StockTxn.direction, func.coalesce(func.sum(StockTxn.qty), 0))
                .where(StockTxn.tenant_id == self.tenant_id, StockTxn.occurred_at >= start)
                .group_by(StockTxn.direction)
            )
        ).all()
        today_in = ZERO
        today_out = ZERO
        for direction, qty_sum in today:
            if int(direction) > 0:
                today_in += dec(qty_sum)
            else:
                today_out += dec(qty_sum)

        return {
            "skuCount": sku_count,
            "totalQty": fmt_decimal(q4(total_qty), 4),
            "totalAmount": fmt_decimal(q2(total_amount), 2),
            "zeroSkuCount": zero_sku,
            "belowSafetyCount": below_safety,
            "openAlertCount": open_alerts,
            "warehouseCount": len(warehouses),
            "todayInQty": fmt_decimal(q4(today_in), 4),
            "todayOutQty": fmt_decimal(q4(today_out), 4),
            "byWarehouse": [
                {
                    **item,
                    "warehouseName": names.get(int(item["warehouseId"])),
                    "qty": fmt_decimal(q4(item["qty"]), 4),
                    "amount": fmt_decimal(q2(item["amount"]), 2),
                }
                for item in by_warehouse.values()
            ],
        }

    async def _warehouse_names(self, ids: list[int]) -> dict[int, str]:
        if not ids:
            return {}
        rows = (
            await self.session.execute(
                select(Warehouse.id, Warehouse.name).where(
                    Warehouse.tenant_id == self.tenant_id, Warehouse.id.in_(ids)
                )
            )
        ).all()
        return {int(warehouse_id): name for warehouse_id, name in rows}

    async def alerts_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.alerts.paginate_with_product(params)
        items = []
        for row in result.items:
            alert: InventoryAlert = row[0]
            data = serialize_row(alert)
            current = dec(alert.current_qty)
            threshold = dec(alert.threshold)
            data.update(
                {
                    "productCode": row.p_code,
                    "productName": row.p_name,
                    "specification": row.p_spec,
                    "unit": row.p_unit,
                    "warehouseName": row.w_name,
                    "threshold": fmt_decimal(threshold, 4),
                    "currentQty": fmt_decimal(current, 4),
                    "gapQty": fmt_decimal(q4(max(ZERO, threshold - current)), 4),
                    "alertTypeLabel": label("stock_alert_type", alert.alert_type) or alert.alert_type,
                    "levelLabel": label("stock_alert_level", alert.level) or alert.level,
                    "statusLabel": label("stock_alert_status", alert.status) or alert.status,
                }
            )
            items.append(data)
        return page_payload(items, result.total, result.page, result.page_size)

    @transactional
    async def handle_alert(self, alert_id: int, payload: Mapping[str, Any]) -> dict:
        alert = await self.alerts.require(alert_id, message="预警不存在")
        alert.status = "CLOSED" if get(payload, "status", "CLOSED") == "CLOSED" else "IGNORED"
        alert.handled_at = dt.datetime.now()
        alert.note = get(payload, "note")
        await self.session.flush()
        return serialize_row(alert)

    @transactional
    async def handle_alerts_batch(self, payload: Mapping[str, Any]) -> dict:
        ids = as_id_list(get(payload, "ids"))
        if not ids:
            raise AppError(ErrorCode.MISSING_PARAM, "请选择要处理的预警", detail={"field": "ids"})
        status = str(get(payload, "status") or "CLOSED").upper()
        if status not in ("CLOSED", "IGNORED"):
            raise AppError(ErrorCode.ENUM_INVALID, "处理状态不合法", detail={"field": "status"})
        success: list[int] = []
        failed: list[dict] = []
        for alert_id in ids:
            try:
                await self.handle_alert(alert_id, {**payload, "status": status})
                success.append(alert_id)
            except AppError as exc:
                failed.append({"id": alert_id, "code": int(exc.code), "message": exc.message})
        return {"success": success, "failed": failed}

    # ================================================================= 齐套与追溯
    async def kitting(self, wo_id: int) -> dict:
        from app.models.work_order import WorkOrder  # 局部导入避免循环依赖
        from app.services.work_order_service import WorkOrderService

        order = await self.session.get(WorkOrder, wo_id)
        if order is None or int(getattr(order, "tenant_id", 0) or 0) != int(self.tenant_id):
            raise AppError(ErrorCode.NOT_FOUND, "工单不存在")
        materials = await WorkOrderService(self.session)._materials(order)
        items = []
        all_ready = True
        for material in materials:
            need = dec(material["requireQty"])
            product_id = int(material["materialId"])
            stock = q4(dec(await self.balances.total_qty(product_id)))
            shortage = q4(max(ZERO, need - stock))
            if shortage > 0:
                all_ready = False
            items.append({
                **material,
                "productId": product_id,
                "stockQty": float(stock),
                "availableQty": float(stock),
                "shortageQty": float(shortage),
            })
        return {"woId": wo_id, "woNo": order.wo_no, "ready": all_ready, "items": items}

    async def kitting_calc(self, payload: Mapping[str, Any]) -> dict:
        """齐套计算（`POST /stock/kitting`，F-INV-009 / BR-INV-080~083）。

        算法：BOM ≤ maxLevel 层展开 → ``need = plan_qty × qty_per / base_qty × (1 + loss)``
        → 跨来源按物料汇总 → ``available = Σ(qty − locked_qty)`` → 行级 ``kitted``。
        结果是快照（带 ``computedAt``），不随库存后续变动自动刷新。
        """
        from app.models.work_order import WorkOrder

        raw_level = get(payload, "maxLevel")
        max_level = 3 if raw_level is None else int(raw_level)
        if max_level < 1:
            raise AppError(ErrorCode.VALIDATION, "maxLevel 必须 ≥ 1",
                           detail={"field": "maxLevel"})
        include_on_the_way = bool(get(payload, "includeOnTheWay", False))

        roots: list[tuple[int, Decimal]] = []
        for wo_id in get(payload, "workOrderIds") or []:
            order = await self.session.get(WorkOrder, int(wo_id))
            if order is None or int(getattr(order, "tenant_id", 0) or 0) != int(self.tenant_id):
                raise AppError(ErrorCode.NOT_FOUND, "工单不存在", detail={"id": wo_id})
            roots.append((order.product_id, dec(order.plan_qty)))
        product_id = get(payload, "productId")
        if product_id:
            roots.append((int(product_id), dec(get(payload, "qty") or 1)))
        if not roots:
            raise AppError(ErrorCode.MISSING_PARAM, "请提供 workOrderIds 或 productId",
                           detail={"field": "workOrderIds"})

        buckets: dict[int, dict[str, Any]] = {}

        async def walk(pid: int, need: Decimal, depth: int,
                       parent_no: str | None) -> None:
            bom = await self.boms.default_for(pid)
            if bom is None or depth > max_level:
                return
            base = dec(getattr(bom, "base_qty", 0)) or dec(1)
            for index, line in enumerate(await self.boms.lines(bom.id), start=1):
                child_need = q4(dec(line.qty) * need / base * (1 + dec(line.loss_rate)))
                if child_need <= 0:
                    continue
                level_no = f"{parent_no}.{index}" if parent_no else str(index)
                bucket = buckets.get(int(line.material_id))
                if bucket is None:
                    product = await self.products.get_by_id(int(line.material_id))
                    bucket = buckets[int(line.material_id)] = {
                        "id": f"L{len(buckets) + 1}",
                        "levelNo": level_no,
                        "parentLevelNo": parent_no,
                        "productId": int(line.material_id),
                        "productCode": product.code if product else None,
                        "productName": product.name if product else None,
                        "specification": getattr(product, "spec", None) if product else None,
                        "unit": getattr(product, "unit_name", None) if product else None,
                        "qtyPer": dec(line.qty),
                        "lossRate": dec(line.loss_rate),
                        "needQty": ZERO,
                    }
                bucket["needQty"] = q4(dec(bucket["needQty"]) + child_need)
                # 多层 BOM：子件自身若还有 BOM 则继续展开（≤ maxLevel）
                await walk(int(line.material_id), child_need, depth + 1, level_no)

        for pid, qty in roots:
            await walk(pid, qty, 1, None)

        on_the_way = await self._on_the_way_qty(list(buckets)) if include_on_the_way else {}
        lines: list[dict] = []
        shortage_lines = 0
        for bucket in buckets.values():
            available = q4(dec(await self.balances.total_available(bucket["productId"])))
            need = dec(bucket["needQty"])
            on_way = q4(dec(on_the_way.get(bucket["productId"], ZERO)))
            shortage = q4(max(ZERO, need - available - on_way))
            if shortage > 0:
                shortage_lines += 1
            lines.append({
                **{key: val for key, val in bucket.items() if key not in ("needQty", "qtyPer", "lossRate")},
                "qtyPer": f"{dec(bucket['qtyPer']):.4f}",
                "lossRate": f"{dec(bucket['lossRate']):.4f}",
                "needQty": f"{need:.4f}",
                "stockQty": f"{available:.4f}",
                "allocatedQty": f"{min(available, need):.4f}",
                "availableQty": f"{available:.4f}",
                "onTheWayQty": f"{on_way:.4f}",
                "shortageQty": f"{shortage:.4f}",
                "isKey": False,
                "kitted": shortage <= 0,
                "arrangedType": None,
            })
        lines.sort(key=lambda item: (item["levelNo"], item["productId"]))
        return {
            "computedAt": dt.datetime.now().astimezone().isoformat(),
            "jobId": None,
            "summary": {
                "totalLines": len(lines),
                "shortageLines": shortage_lines,
                "kitted": shortage_lines == 0,
            },
            "lines": lines,
        }

    async def _on_the_way_qty(self, product_ids: list[int]) -> dict[int, Decimal]:
        """在途量：未收货的采购订单明细（`qty − received_qty`）。"""
        if not product_ids:
            return {}
        from sqlalchemy import select

        from app.models.purchase import PurchaseOrder, PurchaseOrderLine

        stmt = (
            select(
                PurchaseOrderLine.product_id,
                PurchaseOrderLine.qty,
                PurchaseOrderLine.received_qty,
            )
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(
                PurchaseOrderLine.product_id.in_(product_ids),
                PurchaseOrder.status.notin_(("DRAFT", "CANCELLED", "CLOSED")),
            )
        )
        totals: dict[int, Decimal] = {}
        for pid, qty, received in (await self.session.execute(stmt)).all():
            totals[int(pid)] = totals.get(int(pid), ZERO) + (dec(qty) - dec(received))
        return totals

    async def trace(self, *, product_id: int, batch_no: str | None = None,
                    serial_no: str | None = None, direction: str = "BACKWARD") -> dict:
        if batch_no:
            stmt = self.txns.query().where(StockTxn.batch_no == batch_no)
        elif serial_no:
            stmt = self.txns.query().where(StockTxn.product_id == product_id)
        else:
            stmt = self.txns.query().where(StockTxn.product_id == product_id)
        rows = list((await self.session.execute(stmt.order_by(StockTxn.occurred_at.asc()))).scalars().all())
        if direction == "BACKWARD":
            rows = [row for row in rows if row.direction < 0]
        else:
            rows = [row for row in rows if row.direction > 0]
        return {
            "productId": product_id,
            "batchNo": batch_no,
            "serialNo": serial_no,
            "direction": direction,
            "list": serialize_list(rows),
        }

    # ================================================================= 盘点
    @transactional
    async def create_stocktake(self, payload: Mapping[str, Any]) -> dict:
        warehouse = await self._warehouse(required(payload, "warehouseId", "仓库"))
        count_mode = str(get(payload, "countMode") or "FULL").upper()
        # 兼容前端/历史别名：PART → PARTIAL
        count_mode = {"PART": "PARTIAL"}.get(count_mode, count_mode)
        if count_mode not in ("FULL", "PARTIAL", "BY_PRODUCT"):
            raise AppError(
                ErrorCode.ENUM_INVALID, "盘点方式不合法",
                detail={"field": "countMode", "allowed": ["FULL", "PARTIAL", "BY_PRODUCT"]},
            )
        stocktake = StocktakeOrder(
            tenant_id=self.tenant_id,
            st_no=await self.numbering.generate("stocktake"),
            warehouse_id=warehouse.id,
            status="DRAFT",
            count_mode=count_mode,
        )
        self.session.add(stocktake)
        await self.session.flush()
        await self._fill_stocktake(stocktake, get(payload, "productIds"))
        if count_mode == "PARTIAL" and not get(payload, "productIds"):
            raise AppError(
                ErrorCode.MISSING_PARAM, "抽盘必须选择盘点产品", detail={"field": "productIds"}
            )
        return serialize_row(stocktake)

    async def _fill_stocktake(self, stocktake: StocktakeOrder, product_ids: list[int] | None) -> None:
        stmt = self.balances.query().where(StockBalance.warehouse_id == stocktake.warehouse_id)
        if product_ids:
            stmt = stmt.where(StockBalance.product_id.in_([int(pid) for pid in product_ids]))
        balances = list((await self.session.execute(stmt)).scalars().all())
        for balance in balances:
            product = await self.products.get_by_id(balance.product_id)
            self.session.add(
                StocktakeLine(
                    tenant_id=self.tenant_id,
                    stocktake_id=stocktake.id,
                    product_id=balance.product_id,
                    product_code=product.code if product else None,
                    product_name=product.name if product else None,
                    warehouse_id=balance.warehouse_id,
                    location_id=balance.location_id,
                    batch_no=balance.batch_no,
                    book_qty=dec(balance.qty),
                    avg_cost=dec(balance.avg_cost),
                )
            )
        stocktake.line_count = len(balances)
        await self.session.flush()

    @transactional
    async def save_stocktake_counts(self, stocktake_id: int, payload: Mapping[str, Any]) -> dict:
        stocktake = await self.stocktakes.require(stocktake_id, message="盘点单不存在")
        if stocktake.status == "DONE":
            raise AppError(ErrorCode.INVALID_STATE, "盘点单已完成")
        if stocktake.status == "DRAFT":
            stocktake.status = transit("stocktake", stocktake.status, "START")
            stocktake.started_at = dt.datetime.now()
        lines = {line.id: line for line in await self.stocktakes.lines(stocktake.id)}
        diff = 0
        for item in get(payload, "lines") or []:
            line = lines.get(int(required(item, "lineId", "盘点行")))
            if line is None:
                raise AppError(ErrorCode.NOT_FOUND, "盘点行不存在", detail={"lineId": item["lineId"]})
            count_qty = q4(get(item, "countQty", 0))
            line.count_qty = count_qty
            line.diff_qty = q4(count_qty - dec(line.book_qty))
            line.counted_by = self.user_id
            line.counted_at = dt.datetime.now()
            if line.diff_qty != 0:
                diff += 1
        stocktake.diff_count = diff
        await self.session.flush()
        return {**serialize_row(stocktake), "lines": serialize_list(list(lines.values()))}

    @transactional
    async def finish_stocktake(self, stocktake_id: int,
                               payload: Mapping[str, Any] | None = None) -> dict:
        payload = payload or {}
        stocktake = await self.stocktakes.require(stocktake_id, message="盘点单不存在")
        if stocktake.status != "COUNTING":
            raise AppError(ErrorCode.INVALID_STATE, "盘点单未开始盘点")
        lines = await self.stocktakes.lines(stocktake.id)
        book_total = q4(sum((dec(line.book_qty) for line in lines), ZERO))
        diff_qty = q4(sum((abs(dec(line.count_qty) - dec(line.book_qty))
                           for line in lines if line.count_qty is not None), ZERO))
        diff_rate = (diff_qty / book_total) if book_total > 0 else ZERO
        reason = get(payload, "reason") or get(payload, "note")
        # BR-INV-041：差异率 > 5% 需二次确认并填写原因
        if diff_rate > Decimal("0.05") and not reason:
            raise AppError(
                ErrorCode.VALIDATION,
                f"盘点差异率 {float(diff_rate) * 100:.2f}% 超过 5%，请填写差异原因",
                detail={"field": "reason", "diffRate": f"{float(diff_rate):.4f}",
                        "diffQty": fmt_decimal(diff_qty, 4)},
            )
        actual = 0
        for line in lines:
            if line.count_qty is None:
                continue
            diff = q4(dec(line.count_qty) - dec(line.book_qty))
            if diff == 0:
                continue
            actual += 1
            await self._apply_move(
                product_id=line.product_id,
                product_code=line.product_code,
                product_name=line.product_name,
                warehouse_id=line.warehouse_id,
                location_id=line.location_id,
                batch_no=line.batch_no,
                qty=abs(diff),
                direction=1 if diff > 0 else -1,
                unit_cost=dec(line.avg_cost),
                biz_type="STOCKTAKE",
                biz_id=stocktake.id,
                biz_no=stocktake.st_no,
                biz_line_id=line.id,
                remark=("盘点差异调整" if not reason else f"盘点差异调整：{reason}")[:255],
            )
            # 批次台账随盘点差异同步（BR-INV-041：账实相符需覆盖批次维度）
            if line.batch_no:
                batch = await self.batches.find_one(
                    batch_no=line.batch_no, product_id=line.product_id
                )
                if batch is not None:
                    remain = q4(dec(batch.qty) + diff)
                    batch.qty = remain if remain > 0 else ZERO
                    if remain <= 0:
                        batch.status = "CONSUMED"
        stocktake.status = transit("stocktake", stocktake.status, "FINISH")
        stocktake.finished_at = dt.datetime.now()
        stocktake.diff_count = actual
        if reason:
            stocktake.remark = str(reason)[:255]
        await self._sync_alerts(lines)
        await self.session.flush()
        return serialize_row(stocktake)

    @transactional
    async def cancel_stocktake(self, stocktake_id: int,
                               payload: Mapping[str, Any] | None = None) -> dict:
        """取消盘点单（不产生任何库存流水）。"""
        payload = payload or {}
        stocktake = await self.stocktakes.require(stocktake_id, message="盘点单不存在")
        if stocktake.status not in ("DRAFT", "COUNTING"):
            raise AppError(ErrorCode.INVALID_STATE, "只能取消草稿或盘点中的盘点单",
                           detail={"current": stocktake.status})
        stocktake.status = transit("stocktake", stocktake.status, "CANCEL")
        stocktake.finished_at = dt.datetime.now()
        reason = get(payload, "reason")
        if reason:
            stocktake.remark = str(reason)[:255]
        await self.session.flush()
        return serialize_row(stocktake)

    def _stocktake_metrics(self, stocktake: StocktakeOrder,
                           lines: list[StocktakeLine]) -> dict:
        book_total = q4(sum((dec(line.book_qty) for line in lines), ZERO))
        diff_qty = ZERO
        diff_amount = ZERO
        counted = 0
        for line in lines:
            if line.count_qty is None:
                continue
            counted += 1
            diff = q4(dec(line.count_qty) - dec(line.book_qty))
            diff_qty += abs(diff)
            diff_amount += abs(diff) * dec(line.avg_cost)
        diff_rate = (diff_qty / book_total) if book_total > 0 else ZERO
        return {
            "bookQty": fmt_decimal(book_total, 4),
            "diffQty": fmt_decimal(q4(diff_qty), 4),
            "diffAmount": fmt_decimal(q2(diff_amount), 2),
            "diffRate": fmt_decimal(q4(diff_rate), 4),
            "countedLines": counted,
            "lineCount": len(lines),
            "statusLabel": label("stocktake", stocktake.status),
            "countModeLabel": label("stocktake_mode", stocktake.count_mode),
        }

    async def stocktake_detail(self, stocktake_id: int) -> dict:
        stocktake = await self.stocktakes.require(stocktake_id, message="盘点单不存在")
        lines = await self.stocktakes.lines(stocktake.id)
        warehouse = await self.warehouses.get_by_id(stocktake.warehouse_id)
        items = []
        for line in lines:
            data = serialize_row(line)
            diff = (q4(dec(line.count_qty) - dec(line.book_qty))
                    if line.count_qty is not None else None)
            data["diffQty"] = None if diff is None else fmt_decimal(diff, 4)
            data["diffAmount"] = (
                None if diff is None else fmt_decimal(q2(abs(diff) * dec(line.avg_cost)), 2)
            )
            data["batchNo"] = line.batch_no or None
            items.append(data)
        return {
            **serialize_row(stocktake),
            "warehouseName": warehouse.name if warehouse else None,
            **self._stocktake_metrics(stocktake, lines),
            "lines": items,
        }

    async def stocktake_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.stocktakes.paginate(params)
        items = serialize_list(result.items)
        names = await self._warehouse_names(
            sorted({int(item["warehouseId"]) for item in items if item.get("warehouseId")})
        )
        for item in items:
            item["statusLabel"] = label("stocktake", item.get("status"))
            item["countModeLabel"] = label("stocktake_mode", item.get("countMode"))
            item["warehouseName"] = names.get(int(item["warehouseId"])) if item.get("warehouseId") else None
        return page_payload(items, result.total, result.page, result.page_size)

    # ================================================================= 基础
    async def _warehouse(self, warehouse_id: Any):
        return await self.warehouses.require(int(warehouse_id), message="仓库不存在")

    async def batch_list(self, params: Mapping[str, Any]) -> dict:
        result = await self.batches.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    async def option_types(self) -> list[dict]:
        return [{"value": key, "label": value} for key, value in ORDER_TYPE_LABELS.items()]

    # ================================================================= 效期管理
    #: 效期状态标签（F-PLT-003）
    EXPIRY_STATE_LABELS = {"EXPIRED": "已过期", "NEAR": "临期", "FRESH": "正常"}

    async def expiry_list(self, params: Mapping[str, Any]) -> dict:
        """效期清单：按批次汇总到期状态，供看板与临期预警使用。

        状态口径：``EXPIRED`` 已过期、``NEAR`` 距到期日不足产品设定（缺省 30 天）、
        ``FRESH`` 其余。``state`` / ``productId`` 为可选过滤条件。
        """
        from sqlalchemy import select

        stmt = (
            select(Batch, Product)
            .join(Product, Product.id == Batch.product_id)
            .where(
                Batch.tenant_id == self.tenant_id,
                Batch.expire_at.is_not(None),
                Batch.status != "CONSUMED",
            )
            .order_by(Batch.expire_at.asc())
            .limit(2000)
        )
        now = dt.datetime.now()
        wanted_state = str(get(params, "state") or "").strip().upper()
        wanted_product = params.get("productId")
        items: list[dict] = []
        summary = {"EXPIRED": 0, "NEAR": 0, "FRESH": 0}
        for batch, product in (await self.session.execute(stmt)).all():
            expire_at = batch.expire_at
            if expire_at is None or dec(batch.qty) <= 0:
                continue
            warn_days = int(getattr(product, "expiry_warning_days", 0) or 30)
            days_left = (expire_at - now).days
            if expire_at <= now:
                state = "EXPIRED"
            elif days_left <= warn_days:
                state = "NEAR"
            else:
                state = "FRESH"
            summary[state] += 1
            if wanted_state and state != wanted_state:
                continue
            if wanted_product and int(batch.product_id) != int(wanted_product):
                continue
            items.append({
                "batchNo": batch.batch_no,
                "productId": batch.product_id,
                "productCode": product.code,
                "productName": product.name,
                "spec": product.spec,
                "qty": fmt_decimal(dec(batch.qty), 4),
                "expireAt": expire_at.strftime("%Y-%m-%d"),
                "daysLeft": days_left,
                "warningDays": warn_days,
                "state": state,
                "stateLabel": self.EXPIRY_STATE_LABELS[state],
            })
        return {"list": items, "total": len(items), "summary": summary}

    async def batch_confirm(self, payload: Mapping[str, Any]) -> dict:
        ids = as_id_list(get(payload, "ids"))
        success: list[int] = []
        failed: list[dict] = []
        for order_id in ids:
            try:
                await self.confirm(order_id)
                success.append(order_id)
            except AppError as exc:
                failed.append({"id": order_id, "code": int(exc.code), "message": exc.message})
        return {"success": success, "failed": failed}

    def _label(self, group: str, value: str | None) -> str | None:
        return label(group, value) if value else None


__all__ = ["StockService", "ORDER_TYPE_LABELS"]
