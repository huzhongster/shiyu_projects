"""采购服务：采购订单、采购入库、采购退货。

三层结构：
- :class:`TradeDocSupport` 提供单据明细读写、金额合计等公共能力；
- 三个服务分别维护订单/入库/退货的完整生命周期；
- 入库/退货审核后统一调用 :class:`StockService` 生成库存单据，保证库存一致。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Iterable, Mapping

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.purchase import (
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from app.repositories.master_repo import ProductRepo, SupplierRepo, WarehouseRepo
from app.repositories.trade_repo import (
    PurchaseOrderRepo,
    PurchaseReceiptRepo,
    PurchaseReturnRepo,
)
from app.services.uom import UnitConverter
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService, ZERO, dec, get, q2, q4, required
from app.services.numbering import NumberService
from app.services.state_machines import allowed_events, transit

STATUS_LABELS = {
    "DRAFT": "草稿",
    "PENDING_AUDIT": "待审核",
    "AUDITED": "已审核",
    "PARTIALLY_EXECUTED": "部分执行",
    "CLOSED": "已关闭",
    "REJECTED": "已驳回",
    "CANCELLED": "已取消",
    "DELETED": "已删除",
}

#: 行状态标签（采购订单明细）
LINE_STATUS_LABELS = {
    "NOT_EXECUTED": "未到货",
    "OPEN": "未到货",
    "PARTIAL": "部分到货",
    "DONE": "已到货",
    "CLOSED": "已关闭",
}

#: 不良品处置方式（BR-PUR-011）
DISPOSAL_LABELS = {
    "RETURN": "退货",
    "CONCESSION": "让步接收",
    "REWORK": "返工",
}

DISPOSAL_VALUES = tuple(DISPOSAL_LABELS)


class TradeDocSupport(BaseService):
    """采购/销售共用的单据辅助逻辑。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.uom = UnitConverter(session, self.tenant_id)

    async def _product(self, product_id: Any):
        return await self.products.require(int(product_id), message="物料不存在")

    def _status_label(self, status: str | None) -> str | None:
        return STATUS_LABELS.get(status or "", status)

    async def _sum(self, rows: Iterable[Any]) -> tuple[Decimal, Decimal]:
        qty = q4(sum((dec(row.qty) for row in rows), ZERO))
        amount = q2(sum((dec(row.amount) for row in rows), ZERO))
        return qty, amount

    def _date(self, payload: Mapping[str, Any], key: str) -> dt.date | None:
        value = get(payload, key)
        if not value:
            return None
        if isinstance(value, dt.date):
            return value
        return dt.date.fromisoformat(str(value)[:10])

    def _today(self) -> dt.date:
        return dt.date.today()

    def _as_date(self, value: Any) -> dt.date | None:
        if not value:
            return None
        if isinstance(value, dt.datetime):
            return value.date()
        if isinstance(value, dt.date):
            return value
        try:
            return dt.date.fromisoformat(str(value)[:10])
        except ValueError:
            return None

    def _delay_days(self, expect_date: Any, *, remain: Decimal, status: str | None) -> int:
        """逾期天数：未执行完毕且已过预计到货日才算逾期。"""
        if status in ("CLOSED", "CANCELLED", "REJECTED", "DELETED") or remain <= 0:
            return 0
        expect = self._as_date(expect_date)
        if expect is None:
            return 0
        return max(0, (self._today() - expect).days)

    def _progress(self, done: Decimal, total: Decimal) -> int:
        if total <= 0:
            return 100 if done > 0 else 0
        return int(min(100, max(0, round(float(done / total) * 100))))


class PurchaseOrderService(TradeDocSupport):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.orders = PurchaseOrderRepo(session)
        self.suppliers = SupplierRepo(session)
        self.products = ProductRepo(session)
        self.warehouses = WarehouseRepo(session)
        self.numbering = NumberService(session)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.orders.paginate(params)
        items = serialize_list(result.items)
        stats = await self._line_stats([int(row["id"]) for row in items if row.get("id")])
        for item in items:
            item["statusLabel"] = self._status_label(item.get("status"))
            stat = stats.get(int(item["id"])) if item.get("id") else None
            total = stat["qty"] if stat else dec(item.get("totalQty"))
            received = stat["received"] if stat else dec(item.get("receivedQty"))
            remain = q4(total - received - (stat["closed"] if stat else ZERO))
            item["remainQty"] = str(remain)
            item["progress"] = self._progress(received, total)
            item["delayDays"] = self._delay_days(
                item.get("expectDate"), remain=remain, status=item.get("status")
            )
        return page_payload(items, result.total, result.page, result.page_size)

    async def _line_stats(self, order_ids: list[int]) -> dict[int, dict[str, Decimal]]:
        """批量汇总明细的数量口径，供列表派生「剩余量 / 进度」使用。"""
        from sqlalchemy import func, select

        if not order_ids:
            return {}
        stmt = (
            select(
                PurchaseOrderLine.order_id,
                func.coalesce(func.sum(PurchaseOrderLine.qty), 0),
                func.coalesce(func.sum(PurchaseOrderLine.received_qty), 0),
                func.coalesce(func.sum(PurchaseOrderLine.closed_qty), 0),
            )
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrderLine.order_id.in_(order_ids),
            )
            .group_by(PurchaseOrderLine.order_id)
        )
        rows = (await self.session.execute(stmt)).all()
        return {
            int(order_id): {
                "qty": q4(dec(total)),
                "received": q4(dec(received)),
                "closed": q4(dec(closed)),
            }
            for order_id, total, received, closed in rows
        }

    async def detail(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="采购订单不存在")
        data = serialize_row(order)
        data["customFields"] = await self.read_custom_fields("purchase_order", order.id)
        data["statusLabel"] = self._status_label(order.status)
        lines = serialize_list(await self.orders.lines(order.id))
        for line in lines:
            line["statusLabel"] = LINE_STATUS_LABELS.get(
                line.get("status") or "", line.get("status")
            )
            # 与采购明细/履约跟踪保持同名字段，便于前端复用同一套展示组件
            line["lineStatusLabel"] = line["statusLabel"]
            remain = dec(line.get("qty")) - dec(line.get("receivedQty")) - dec(
                line.get("closedQty")
            )
            line["remainQty"] = str(q4(remain if remain > 0 else ZERO))
            line["progress"] = self._progress(dec(line.get("receivedQty")), dec(line.get("qty")))
        data["lines"] = lines
        total_qty = q4(sum((dec(line.get("qty")) for line in lines), ZERO))
        received = q4(sum((dec(line.get("receivedQty")) for line in lines), ZERO))
        closed = q4(sum((dec(line.get("closedQty")) for line in lines), ZERO))
        remain = q4(total_qty - received - closed)
        data["remainQty"] = str(remain if remain > 0 else ZERO)
        data["progress"] = self._progress(received, total_qty)
        data["delayDays"] = self._delay_days(
            data.get("expectDate"), remain=remain, status=order.status
        )
        data["allowedEvents"] = sorted(
            event
            for event in allowed_events("biz_doc", order.status)
            if event != "DELETE"
        )
        return data

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        return await self._create(payload)

    async def _create(self, payload: Mapping[str, Any]) -> dict:
        supplier = await self.suppliers.require(
            required(payload, "supplierId", "供应商"), message="供应商不存在"
        )
        order = PurchaseOrder(
            tenant_id=self.tenant_id,
            po_no=await self.numbering.generate("purchase_order"),
            supplier_id=supplier.id,
            supplier_name=supplier.name,
            status="DRAFT",
            order_date=self._date(payload, "orderDate"),
            expect_date=self._date(payload, "expectDate"),
            warehouse_id=get(payload, "warehouseId"),
            buyer_id=get(payload, "buyerId") or self.user_id,
            total_qty=ZERO,
            total_amount=ZERO,
            received_qty=ZERO,
            note=get(payload, "note") or get(payload, "remark"),
            created_by=self.user_id,
        )
        self.session.add(order)
        await self.session.flush()
        await self._write_lines(order, get(payload, "lines") or [])
        await self.write_custom_fields("purchase_order", order.id, payload, enforce_required=True)
        return await self.detail(order.id)

    async def _write_lines(self, order: PurchaseOrder, lines: Iterable[Mapping[str, Any]]) -> None:
        if not lines:
            raise AppError(ErrorCode.RULE_VIOLATION, "采购订单至少需要一行明细")
        total_qty, total_amount = ZERO, ZERO
        for index, line in enumerate(lines, start=1):
            product = await self._product(required(line, "productId", "物料"))
            input_qty = q4(get(line, "qty", 0))
            if input_qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "采购数量必须大于 0", detail={"line": index})
            # BR-PLT-020：qty 恒为主单位数量，录入端原值留在 input_* 列
            conv = await self.uom.snapshot(product, input_qty, get(line, "unitId"))
            qty = conv["qty"]
            price = dec(get(line, "price", 0))
            amount = q2(qty * price)
            self.session.add(
                PurchaseOrderLine(
                    tenant_id=self.tenant_id,
                    order_id=order.id,
                    seq=index,
                    product_id=product.id,
                    product_code=product.code,
                    product_name=product.name,
                    unit_id=conv["unit_id"],
                    unit_name=conv["unit_name"],
                    input_qty=conv["input_qty"],
                    input_unit_id=conv["input_unit_id"],
                    input_unit_name=conv["input_unit_name"],
                    unit_rate_snapshot=conv["unit_rate_snapshot"],
                    price=q4(price),
                    qty=qty,
                    amount=amount,
                    received_qty=ZERO,
                    status="OPEN",
                    expect_date=self._date(line, "expectDate"),
                )
            )
            total_qty += qty
            total_amount += amount
        order.total_qty = q4(total_qty)
        order.total_amount = q2(total_amount)
        await self.session.flush()

    @transactional
    async def update(self, order_id: int, payload: Mapping[str, Any]) -> dict:
        order = await self.orders.require(order_id, message="采购订单不存在")
        if order.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿状态的采购订单可以修改")
        if get(payload, "supplierId") is not None:
            supplier = await self.suppliers.require(
                int(get(payload, "supplierId")), message="供应商不存在"
            )
            order.supplier_id = supplier.id
            order.supplier_name = supplier.name
        if get(payload, "orderDate") is not None:
            order.order_date = self._date(payload, "orderDate")
        if get(payload, "buyerId") is not None:
            order.buyer_id = int(get(payload, "buyerId"))
        if get(payload, "expectDate") is not None:
            order.expect_date = self._date(payload, "expectDate")
        if get(payload, "warehouseId") is not None:
            order.warehouse_id = int(get(payload, "warehouseId"))
        if get(payload, "note") is not None:
            order.note = get(payload, "note")
        if get(payload, "lines") is not None:
            lines = await self.orders.lines(order.id)
            for line in lines:
                await self.session.delete(line)
            await self.session.flush()
            await self._write_lines(order, get(payload, "lines") or [])
        await self.write_custom_fields("purchase_order", order.id, payload)
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def submit(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="采购订单不存在")
        order.status = transit("biz_doc", order.status, "SUBMIT")
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def audit(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="采购订单不存在")
        order.status = transit("biz_doc", order.status, "AUDIT")
        order.audited_at = dt.datetime.now()
        order.audited_by = self.user_id
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def close(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="采购订单不存在")
        order.status = transit("biz_doc", order.status, "CLOSE")
        order.closed_at = dt.datetime.now()
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def cancel(self, order_id: int, payload: Mapping[str, Any]) -> dict:
        order = await self.orders.require(order_id, message="采购订单不存在")
        if dec(order.received_qty) > 0:
            raise AppError(ErrorCode.RULE_VIOLATION, "已有入库记录，不能取消")
        order.status = transit("biz_doc", order.status, "CANCEL")
        order.note = (order.note or "") + (f" 取消原因：{get(payload, 'reason')}" if get(payload, "reason") else "")
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def delete(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="采购订单不存在")
        if order.status not in ("DRAFT", "CANCELLED", "REJECTED"):
            raise AppError(ErrorCode.INVALID_STATE, "当前状态不允许删除")
        # 明细行随表头一并软删除，保持「表头合计 == 明细合计」不变量
        for line in await self.orders.lines(order.id):
            line.is_deleted = 1
            line.deleted_at = dt.datetime.now()
        await self.orders.soft_delete(order)
        await self.clear_custom_fields("purchase_order", order_id)
        return {"success": True, "id": order_id}

    async def remaining_lines(self, order_id: int) -> list[dict]:
        """返回可收货明细（剩余量 = 订单量 − 已到货 − 已关闭），数量按字符串输出。"""
        order = await self.orders.require(order_id, message="采购订单不存在")
        items = []
        for line in await self.orders.lines(order.id):
            remain = q4(dec(line.qty) - dec(line.received_qty) - dec(line.closed_qty))
            if remain <= 0:
                continue
            items.append({
                "poLineId": line.id,
                "productId": line.product_id,
                "productCode": line.product_code,
                "productName": line.product_name,
                "unitId": line.unit_id,
                "unitName": line.unit_name,
                "qty": str(remain),
                "price": str(q4(dec(line.price))),
                "expectDate": line.expect_date.isoformat() if line.expect_date else None,
            })
        return items

    @transactional
    async def receive_into_order(self, po_id: int, receipt_lines: Iterable[Any]) -> None:
        """回写采购订单的到货数量、行状态与整单状态（BR-PUR-012）。"""
        order = await self.orders.require(po_id, message="采购订单不存在")
        lines = {line.id: line for line in await self.orders.lines(order.id)}
        total = ZERO
        for item in receipt_lines:
            line = lines.get(item.po_line_id or 0)
            if line is None:
                continue
            line.received_qty = q4(dec(line.received_qty) + dec(item.qty))
            if dec(line.received_qty) >= dec(line.qty):
                line.status = "DONE"
            elif dec(line.received_qty) > 0:
                line.status = "PARTIAL"
            total += dec(item.qty)
        order.received_qty = q4(dec(order.received_qty) + total)
        done_qty = sum(
            (
                min(dec(line.qty), dec(line.received_qty) + dec(line.closed_qty))
                for line in lines.values()
            ),
            ZERO,
        )
        if dec(order.total_qty) > 0 and q4(done_qty) >= q4(dec(order.total_qty)):
            order.status = "CLOSED"
            order.closed_at = order.closed_at or dt.datetime.now()
        elif dec(order.received_qty) > 0:
            order.status = "PARTIALLY_EXECUTED"
        await self.session.flush()


class PurchaseReceiptService(TradeDocSupport):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.receipts = PurchaseReceiptRepo(session)
        self.order_svc = PurchaseOrderService(session)
        self.products = ProductRepo(session)
        self.warehouses = WarehouseRepo(session)
        self.numbering = NumberService(session)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.receipts.paginate(params)
        items = serialize_list(result.items)
        for item in items:
            item["statusLabel"] = STATUS_LABELS.get(item.get("status"), item.get("status"))
            defect = dec(item.get("defectQty"))
            item["hasDefect"] = defect > 0
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, receipt_id: int) -> dict:
        receipt = await self.receipts.require(receipt_id, message="采购入库单不存在")
        lines = serialize_list(await self.receipts.lines(receipt.id))
        for line in lines:
            line["disposalLabel"] = DISPOSAL_LABELS.get(line.get("disposal") or "")
        return {
            **serialize_row(receipt),
            "statusLabel": STATUS_LABELS.get(receipt.status, receipt.status),
            "hasDefect": any(dec(line.get("defectQty")) > 0 for line in lines),
            "lines": lines,
            "allowedEvents": sorted(
                event
                for event in allowed_events("biz_doc", receipt.status)
                if event != "DELETE"
            ),
        }

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        po = await self.order_svc.orders.require(
            required(payload, "poId", "采购订单"), message="采购订单不存在"
        )
        if po.status == "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "采购订单未审核，不能入库")
        if po.status not in ("AUDITED", "PARTIALLY_EXECUTED"):
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"采购订单当前状态为「{self._status_label(po.status)}」，不能入库",
            )
        warehouse = await self.warehouses.require(
            required(payload, "warehouseId", "仓库"), message="仓库不存在"
        )
        receipt = PurchaseReceipt(
            tenant_id=self.tenant_id,
            receipt_no=await self.numbering.generate("purchase_receipt"),
            po_id=po.id,
            po_no=po.po_no,
            supplier_id=po.supplier_id,
            supplier_name=po.supplier_name,
            status="DRAFT",
            warehouse_id=warehouse.id,
            receipt_date=self._date(payload, "receiptDate") or self._today(),
            total_qty=ZERO,
            total_amount=ZERO,
            note=get(payload, "note"),
            created_by=self.user_id,
        )
        self.session.add(receipt)
        await self.session.flush()
        await self._write_lines(receipt, get(payload, "lines") or [], po.id)
        return await self.detail(receipt.id)

    async def _write_lines(self, receipt: PurchaseReceipt, lines: Iterable[Mapping[str, Any]],
                           po_id: int | None) -> None:
        po_lines: dict[int, Any] = {}
        if po_id:
            po_lines = {line.id: line for line in await self.order_svc.orders.lines(po_id)}
        used: dict[int, Decimal] = {}
        if not lines:
            raise AppError(ErrorCode.RULE_VIOLATION, "入库单至少需要一行明细")
        total_qty, total_amount = ZERO, ZERO
        for index, line in enumerate(lines, start=1):
            product = await self._product(required(line, "productId", "物料"))
            input_qty = q4(get(line, "qty", 0))
            if input_qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "入库数量必须大于 0", detail={"line": index})
            qualified = get(line, "qualifiedQty")
            qualified = input_qty if qualified is None or qualified == "" else q4(qualified)
            defect = q4(get(line, "defectQty", 0))
            if qualified < 0 or defect < 0:
                raise AppError(ErrorCode.QTY_RULE, "合格数量与不良数量不能为负数")
            if qualified + defect != input_qty:
                raise AppError(
                    ErrorCode.DEFECT_SUM_MISMATCH,
                    "合格数量 + 不良数量必须等于到货数量",
                    detail={"line": index, "qty": str(input_qty), "qualifiedQty": str(qualified),
                            "defectQty": str(defect)},
                )
            # BR-PLT-020：录入端可能是辅单位，全部折算到主单位后再做合计与校验
            conv = await self.uom.snapshot(product, input_qty, get(line, "unitId"))
            rate = dec(conv["unit_rate_snapshot"], "1")
            qualified = q4(qualified * rate)
            defect = q4(defect * rate)
            qty = q4(qualified + defect)
            disposal = get(line, "disposal")
            if disposal and disposal not in DISPOSAL_VALUES:
                raise AppError(
                    ErrorCode.VALIDATION,
                    "不良品处置方式不合法",
                    detail={"line": index, "disposal": disposal, "allowed": list(DISPOSAL_VALUES)},
                )
            defect_item_id = get(line, "defectItemId")

            po_line_id = get(line, "poLineId")
            if po_line_id and po_line_id not in po_lines:
                raise AppError(
                    ErrorCode.VALIDATION, "采购订单明细不存在", detail={"poLineId": po_line_id}
                )
            if not po_line_id and po_lines:
                candidates = [
                    line_obj
                    for line_obj in po_lines.values()
                    if line_obj.product_id == product.id and line_obj.id not in used
                ]
                if len(candidates) == 1:
                    po_line_id = candidates[0].id
            if po_line_id:
                po_line = po_lines[po_line_id]
                already = used.get(po_line_id, ZERO)
                remain = q4(
                    dec(po_line.qty) - dec(po_line.received_qty) - dec(po_line.closed_qty) - already
                )
                if qty > remain:
                    raise AppError(
                        ErrorCode.REPORT_QTY_EXCEEDED,
                        "入库数量超过采购订单剩余数量",
                        detail={"poLineId": po_line_id, "remaining": str(remain if remain > 0 else ZERO)},
                    )
                used[po_line_id] = q4(already + qty)

            price = dec(get(line, "price", 0))
            amount = q2(qty * price)
            expire_raw = get(line, "expireAt")
            self.session.add(
                PurchaseReceiptLine(
                    tenant_id=self.tenant_id,
                    receipt_id=receipt.id,
                    po_line_id=po_line_id,
                    product_id=product.id,
                    product_code=product.code,
                    product_name=product.name,
                    unit_id=conv["unit_id"],
                    input_qty=conv["input_qty"],
                    input_unit_id=conv["input_unit_id"],
                    input_unit_name=conv["input_unit_name"],
                    unit_rate_snapshot=conv["unit_rate_snapshot"],
                    qty=qty,
                    price=q4(price),
                    amount=amount,
                    batch_no=get(line, "batchNo"),
                    location_id=get(line, "locationId"),
                    qualified_qty=qualified,
                    defect_qty=defect,
                    defect_item_id=int(defect_item_id) if defect_item_id else None,
                    disposal=disposal,
                    expire_at=(
                        dt.datetime.fromisoformat(
                            str(expire_raw).strip().replace("/", "-")[:10]
                        )
                        if expire_raw
                        else None
                    ),
                )
            )
            total_qty += qty
            total_amount += amount
        receipt.total_qty = q4(total_qty)
        receipt.total_amount = q2(total_amount)
        await self.session.flush()

    @transactional
    async def audit(self, receipt_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        from app.services.qc_gate_service import override_from, require_gate
        from app.services.stock_service import StockService

        receipt = await self.receipts.require(receipt_id, message="采购入库单不存在")
        lines = list(await self.receipts.lines(receipt.id))
        for index, line in enumerate(lines, start=1):
            if dec(line.defect_qty) > 0 and not line.disposal:
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "存在不良品，请先为每行不良品选择处置方式",
                    detail={"line": index, "productName": line.product_name,
                            "defectQty": str(q4(dec(line.defect_qty)))},
                )
        # ---- IQC 卡点（QM-011）：未启用时直接放行 ----
        override = override_from(payload)
        if lines:
            await require_gate(
                self.session,
                scope="IQC",
                tenant_id=self.tenant_id,
                receipt_id=receipt.id,
                product_id=lines[0].product_id,
                batch_no=lines[0].batch_no,
                override_reason=override,
            )
        receipt.status = transit("biz_doc", receipt.status, "AUDIT")
        receipt.audited_at = dt.datetime.now()
        receipt.audited_by = self.user_id
        await self.session.flush()
        # 仅合格品入库（BR-PUR-011：不良品不进合格品库存）
        stock_lines = [
            {
                "productId": line.product_id,
                "qty": float(dec(line.qualified_qty)),
                "price": float(dec(line.price)),
                "batchNo": line.batch_no,
                "locationId": line.location_id,
                # 来料到期日传给批次台账；为空则按产品保质期自动推算
                "expireAt": line.expire_at.isoformat() if line.expire_at else None,
            }
            for line in lines
            if dec(line.qualified_qty) > 0
        ]
        if stock_lines:
            await StockService(self.session).create_and_confirm(
                {
                    "warehouseId": receipt.warehouse_id,
                    "srcDocType": "PURCHASE_RECEIPT",
                    "srcDocId": receipt.id,
                    "srcDocNo": receipt.receipt_no,
                    "lines": stock_lines,
                },
                biz_type="PUR_IN",
                order_type="IN",
            )
            receipt.stock_order_id = await self._latest_stock_order_id(receipt)
        await self._record_payable(receipt)
        if receipt.po_id:
            await self.order_svc.receive_into_order(receipt.po_id, lines)
        await self._auto_return_defects(receipt, lines)
        await self.session.flush()
        return await self.detail(receipt.id)

    async def _auto_return_defects(self, receipt: PurchaseReceipt, lines: Iterable[Any]) -> None:
        """处置方式为「退货」的不良数量，自动生成一张草稿采购退货单（BR-PUR-011）。"""
        defect_lines = [
            line for line in lines if line.disposal == "RETURN" and dec(line.defect_qty) > 0
        ]
        if not defect_lines:
            return
        await PurchaseReturnService(self.session)._create(
            {
                "supplierId": receipt.supplier_id,
                "warehouseId": receipt.warehouse_id,
                "receiptId": receipt.id,
                "returnDate": self._today().isoformat(),
                "reason": "来料不良退货",
                "note": f"由入库单 {receipt.receipt_no} 自动生成",
                "lines": [
                    {
                        "productId": line.product_id,
                        "qty": str(q4(dec(line.defect_qty))),
                        "price": str(q4(dec(line.price))),
                        "batchNo": line.batch_no,
                        "locationId": line.location_id,
                        "receiptLineId": line.id,
                    }
                    for line in defect_lines
                ],
            }
        )

    async def _latest_stock_order_id(self, receipt: PurchaseReceipt) -> int | None:
        from sqlalchemy import select

        from app.models.stock import StockOrder
        stmt = (
            select(StockOrder.id)
            .where(
                StockOrder.tenant_id == self.tenant_id,
                StockOrder.src_doc_type == "PURCHASE_RECEIPT",
                StockOrder.src_doc_id == receipt.id,
            )
            .order_by(StockOrder.id.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar()

    async def _record_payable(self, receipt: PurchaseReceipt) -> None:
        """FN-008：采购入库 → 自动生成应付。"""
        from app.services.finance_service import FinanceInvoiceService

        amount = dec(receipt.total_amount)
        if amount <= ZERO:
            return
        await FinanceInvoiceService(self.session, "AP").record(
            partner_id=receipt.supplier_id,
            partner_name=receipt.supplier_name,
            source_type="PURCHASE_RECEIPT",
            source_id=receipt.id,
            source_no=receipt.receipt_no,
            amount=amount,
            doc_date=receipt.receipt_date,
            order_type="PO",
            order_id=receipt.po_id,
            order_no=receipt.po_no,
            remark="采购入库自动生成",
        )

    @transactional
    async def delete(self, receipt_id: int) -> dict:
        receipt = await self.receipts.require(receipt_id, message="采购入库单不存在")
        if receipt.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿状态的入库单可以删除")
        await self.receipts.soft_delete(receipt)
        return {"success": True, "id": receipt_id}

    async def returnable(self, receipt_id: int) -> dict:
        """可退货明细：合格入库量 − 已退数量（BR-PUR-014 追溯口径）。"""
        from sqlalchemy import func, select

        receipt = await self.receipts.require(receipt_id, message="采购入库单不存在")
        if receipt.status != "AUDITED":
            raise AppError(
                ErrorCode.INVALID_STATE,
                "只有已审核的入库单可以发起退货",
                detail={"status": receipt.status},
            )
        lines = list(await self.receipts.lines(receipt.id))
        returned: dict[int, Decimal] = {}
        if lines:
            stmt = (
                select(
                    PurchaseReturnLine.receipt_line_id,
                    func.coalesce(func.sum(PurchaseReturnLine.qty), 0),
                )
                .join(PurchaseReturn, PurchaseReturn.id == PurchaseReturnLine.return_id)
                .where(
                    PurchaseReturnLine.tenant_id == self.tenant_id,
                    PurchaseReturnLine.is_deleted == 0,
                    PurchaseReturn.is_deleted == 0,
                    PurchaseReturn.status != "CANCELLED",
                    PurchaseReturnLine.receipt_line_id.in_([line.id for line in lines]),
                )
                .group_by(PurchaseReturnLine.receipt_line_id)
            )
            returned = {
                int(line_id): q4(dec(total))
                for line_id, total in (await self.session.execute(stmt)).all()
            }
        items = []
        for line in lines:
            done = returned.get(line.id, ZERO)
            remain = q4(dec(line.qualified_qty) - done)
            items.append({
                "receiptLineId": line.id,
                "productId": line.product_id,
                "productCode": line.product_code,
                "productName": line.product_name,
                "unitId": line.unit_id,
                "qty": str(q4(dec(line.qualified_qty))),
                "returnedQty": str(done),
                "returnableQty": str(remain if remain > 0 else ZERO),
                "price": str(q4(dec(line.price))),
                "batchNo": line.batch_no,
            })
        return {
            "receiptId": receipt.id,
            "receiptNo": receipt.receipt_no,
            "poId": receipt.po_id,
            "poNo": receipt.po_no,
            "supplierId": receipt.supplier_id,
            "supplierName": receipt.supplier_name,
            "warehouseId": receipt.warehouse_id,
            "lines": items,
        }

    def _today(self) -> dt.date:
        return dt.date.today()


class PurchaseReturnService(TradeDocSupport):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.returns = PurchaseReturnRepo(session)
        self.receipts = PurchaseReceiptRepo(session)
        self.suppliers = SupplierRepo(session)
        self.products = ProductRepo(session)
        self.warehouses = WarehouseRepo(session)
        self.numbering = NumberService(session)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.returns.paginate(params)
        items = serialize_list(result.items)
        for item in items:
            item["statusLabel"] = STATUS_LABELS.get(item.get("status"), item.get("status"))
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, return_id: int) -> dict:
        row = await self.returns.require(return_id, message="采购退货单不存在")
        return {
            **serialize_row(row),
            "statusLabel": STATUS_LABELS.get(row.status, row.status),
            "lines": serialize_list(await self.returns.lines(row.id)),
            "allowedEvents": sorted(
                event
                for event in allowed_events("biz_doc", row.status)
                if event != "DELETE"
            ),
        }

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        return await self._create(payload)

    async def _returnable_map(
        self,
        receipt: PurchaseReceipt | None,
        payload_lines: Iterable[Mapping[str, Any]],
    ) -> dict[int, Decimal]:
        """按入库单行计算可退量：``合格入库量 − 已退数量``（BR-PUR-014）。

        只统计带 ``receiptLineId`` 的行；未关联入库单的手工退货不在此校验。
        """
        from sqlalchemy import func, select

        line_ids = [
            int(line.get("receiptLineId"))
            for line in payload_lines
            if line.get("receiptLineId")
        ]
        if receipt is None or not line_ids:
            return {}
        qualified = {
            int(line_id): dec(qty)
            for line_id, qty in (
                await self.session.execute(
                    select(PurchaseReceiptLine.id, PurchaseReceiptLine.qualified_qty)
                    .where(PurchaseReceiptLine.id.in_(line_ids))
                )
            ).all()
        }
        returned = {
            int(line_id): dec(total)
            for line_id, total in (
                await self.session.execute(
                    select(
                        PurchaseReturnLine.receipt_line_id,
                        func.coalesce(func.sum(PurchaseReturnLine.qty), 0),
                    )
                    .join(PurchaseReturn,
                          PurchaseReturn.id == PurchaseReturnLine.return_id)
                    .where(
                        PurchaseReturnLine.tenant_id == self.tenant_id,
                        PurchaseReturnLine.is_deleted == 0,
                        PurchaseReturn.is_deleted == 0,
                        PurchaseReturn.status != "CANCELLED",
                        PurchaseReturnLine.receipt_line_id.in_(line_ids),
                    )
                    .group_by(PurchaseReturnLine.receipt_line_id)
                )
            ).all()
        }
        return {
            line_id: q4(qualified.get(line_id, ZERO) - returned.get(line_id, ZERO))
            for line_id in line_ids
        }

    async def _create(self, payload: Mapping[str, Any]) -> dict:
        supplier = await self.suppliers.require(
            required(payload, "supplierId", "供应商"), message="供应商不存在"
        )
        warehouse = await self.warehouses.require(
            required(payload, "warehouseId", "仓库"), message="仓库不存在"
        )
        payload_lines = list(get(payload, "lines") or [])
        if not payload_lines:
            raise AppError(ErrorCode.RULE_VIOLATION, "退货单至少需要一行明细")
        receipt: PurchaseReceipt | None = None
        receipt_id = get(payload, "receiptId")
        if receipt_id:
            receipt = await self.receipts.require(
                int(receipt_id), message="来源入库单不存在"
            )
            if receipt.status != "AUDITED":
                raise AppError(
                    ErrorCode.INVALID_STATE,
                    "只有已审核的入库单可以发起退货",
                    detail={"status": receipt.status},
                )
        row = PurchaseReturn(
            tenant_id=self.tenant_id,
            return_no=await self.numbering.generate("purchase_return"),
            supplier_id=supplier.id,
            supplier_name=supplier.name,
            status="DRAFT",
            warehouse_id=warehouse.id,
            return_date=self._date(payload, "returnDate") or self._today(),
            reason=get(payload, "reason"),
            remark=get(payload, "note") or get(payload, "remark"),
            receipt_id=receipt.id if receipt else None,
            receipt_no=receipt.receipt_no if receipt else None,
            po_id=receipt.po_id if receipt else None,
            po_no=receipt.po_no if receipt else None,
            total_qty=ZERO,
            total_amount=ZERO,
            created_by=self.user_id,
        )
        self.session.add(row)
        await self.session.flush()
        returnable = await self._returnable_map(receipt, payload_lines)
        total_qty, total_amount = ZERO, ZERO
        for index, line in enumerate(payload_lines, start=1):
            product = await self._product(required(line, "productId", "物料"))
            input_qty = q4(get(line, "qty", 0))
            if input_qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "退货数量必须大于 0", detail={"line": index})
            conv = await self.uom.snapshot(product, input_qty, get(line, "unitId"))
            qty = conv["qty"]
            # BR-PUR-014 可退量 = 合格入库量 − 已退数量（含其他未审核的退货单）。
            # 否则建单不设限，只能等审核时被库存校验以 40904 兜底，
            # 用户会在「审核」而不是「建单」时才发现数量超了。
            receipt_line_id = get(line, "receiptLineId")
            if receipt_line_id:
                key = int(receipt_line_id)
                remain = returnable.get(key)
                if remain is not None:
                    if qty > remain:
                        raise AppError(
                            ErrorCode.QTY_RULE,
                            f"退货数量超过可退数量（可退 {float(remain):g}）",
                            detail={"line": index, "receiptLineId": key,
                                    "returnableQty": float(remain)},
                        )
                    returnable[key] = q4(remain - qty)
            price = dec(get(line, "price", 0))
            amount = q2(qty * price)
            self.session.add(
                PurchaseReturnLine(
                    tenant_id=self.tenant_id,
                    return_id=row.id,
                    receipt_line_id=get(line, "receiptLineId"),
                    product_id=product.id,
                    product_code=product.code,
                    product_name=product.name,
                    unit_id=conv["unit_id"],
                    input_qty=conv["input_qty"],
                    input_unit_id=conv["input_unit_id"],
                    input_unit_name=conv["input_unit_name"],
                    unit_rate_snapshot=conv["unit_rate_snapshot"],
                    qty=qty,
                    price=q4(price),
                    amount=amount,
                    batch_no=get(line, "batchNo"),
                    location_id=get(line, "locationId"),
                )
            )
            total_qty += qty
            total_amount += amount
        row.total_qty = q4(total_qty)
        row.total_amount = q2(total_amount)
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def audit(self, return_id: int) -> dict:
        from app.services.stock_service import StockService

        row = await self.returns.require(return_id, message="采购退货单不存在")
        row.status = transit("biz_doc", row.status, "AUDIT")
        row.audited_at = dt.datetime.now()
        row.audited_by = self.user_id
        await self.session.flush()
        lines = list(await self.returns.lines(row.id))
        await StockService(self.session).create_and_confirm(
            {
                "warehouseId": row.warehouse_id,
                "srcDocType": "PURCHASE_RETURN",
                "srcDocId": row.id,
                "srcDocNo": row.return_no,
                "lines": [
                    {
                        "productId": line.product_id,
                        "qty": float(dec(line.qty)),
                        "price": float(dec(line.price)),
                        "batchNo": line.batch_no,
                        "locationId": line.location_id,
                    }
                    for line in lines
                ],
            },
            biz_type="PUR_RETURN",
            order_type="OUT",
        )
        row.stock_order_id = await self._latest_stock_order_id(row)
        await self._record_return_payable(row)
        await self.session.flush()
        return await self.detail(row.id)

    async def _record_return_payable(self, row: PurchaseReturn) -> None:
        """FN-008：采购退货 → 生成负数应付（冲减对供应商欠款）。"""
        from app.services.finance_service import FinanceInvoiceService

        amount = dec(row.total_amount)
        if amount <= ZERO:
            return
        await FinanceInvoiceService(self.session, "AP").record(
            partner_id=row.supplier_id,
            partner_name=row.supplier_name,
            source_type="PURCHASE_RETURN",
            source_id=row.id,
            source_no=row.return_no,
            amount=-amount,
            doc_date=row.return_date,
            order_type="PO",
            order_id=row.po_id,
            order_no=row.po_no,
            remark=row.reason or "采购退货自动冲减",
        )

    async def _latest_stock_order_id(self, row: PurchaseReturn) -> int | None:
        from sqlalchemy import select

        from app.models.stock import StockOrder
        stmt = (
            select(StockOrder.id)
            .where(
                StockOrder.tenant_id == self.tenant_id,
                StockOrder.src_doc_type == "PURCHASE_RETURN",
                StockOrder.src_doc_id == row.id,
            )
            .order_by(StockOrder.id.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar()

    @transactional
    async def delete(self, return_id: int) -> dict:
        row = await self.returns.require(return_id, message="采购退货单不存在")
        if row.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿状态的退货单可以删除")
        await self.returns.soft_delete(row)
        return {"success": True, "id": return_id}


class PurchaseService:
    """采购域门面，方便 API 层一次性注入。"""

    def __init__(self, session) -> None:
        self.orders = PurchaseOrderService(session)
        self.receipts = PurchaseReceiptService(session)
        self.returns = PurchaseReturnService(session)


__all__ = [
    "PurchaseService",
    "PurchaseOrderService",
    "PurchaseReceiptService",
    "PurchaseReturnService",
    "STATUS_LABELS",
]
