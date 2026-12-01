"""销售服务：销售订单、发货单、销售退货，审核后联动库存出/入库。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Iterable, Mapping

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.sales import (
    SalesOrder,
    SalesOrderLine,
    SalesReturn,
    SalesReturnLine,
    Shipment,
    ShipmentLine,
)
from app.repositories.master_repo import CustomerRepo, ProductRepo, WarehouseRepo
from app.repositories.trade_repo import (
    SalesOrderLineRepo,
    SalesOrderRepo,
    SalesReturnRepo,
    ShipmentRepo,
)
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService, ZERO, as_int, dec, get, q2, q4, required
from app.services.numbering import NumberService
from app.services.purchase_service import STATUS_LABELS
from app.services.state_machines import transit
from app.services.uom import UnitConverter

#: 销售订单行执行状态 → 中文
LINE_STATUS_LABELS: dict[str, str] = {
    "OPEN": "未执行",
    "NOT_EXECUTED": "未执行",
    "PARTIAL": "部分执行",
    "DONE": "已执行",
    "CLOSED": "已关闭",
}


def line_status_label(status: str | None) -> str:
    return LINE_STATUS_LABELS.get(status or "", status or "")


def _split_values(raw: Any) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, (list, tuple, set)):
        out: list[str] = []
        for item in raw:
            out.extend(part for part in str(item).split(",") if part != "")
        return out
    return [part for part in str(raw).split(",") if part != ""]


class SalesOrderService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.orders = SalesOrderRepo(session)
        self.lines = SalesOrderLineRepo(session)
        self.customers = CustomerRepo(session)
        self.products = ProductRepo(session)
        self.warehouses = WarehouseRepo(session)
        self.numbering = NumberService(session)
        self.uom = UnitConverter(session, self.tenant_id)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.orders.paginate(params)
        items = serialize_list(result.items)
        for item in items:
            item["statusLabel"] = STATUS_LABELS.get(item.get("status"), item.get("status"))
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="销售订单不存在")
        data = serialize_row(order)
        data["customFields"] = await self.read_custom_fields("sales_order", order.id)
        data["statusLabel"] = STATUS_LABELS.get(order.status, order.status)
        lines = serialize_list(await self.orders.lines(order.id))
        for line in lines:
            line["statusLabel"] = line_status_label(line.get("status"))
            # 注意：``lines`` 已经过 ``serialize_list``，键是**驼峰**（``shippedQty``）。
            # 这里曾写成 ``line.get("shipped_qty")``，取到 None → 0，
            # 导致「行剩余量」恒等于订单量、发货后也不减少。
            line["remainQty"] = str(
                q4(max(dec(line.get("qty")) - dec(line.get("shippedQty")), ZERO))
            )
        data["lines"] = lines
        return data

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        customer = await self.customers.require(
            required(payload, "customerId", "客户"), message="客户不存在"
        )
        order = SalesOrder(
            tenant_id=self.tenant_id,
            so_no=await self.numbering.generate("sales_order"),
            customer_id=customer.id,
            customer_name=customer.name,
            status="DRAFT",
            order_date=self._date(payload, "orderDate"),
            delivery_date=self._date(payload, "deliveryDate"),
            warehouse_id=get(payload, "warehouseId"),
            salesman_id=get(payload, "salesmanId") or self.user_id,
            total_qty=ZERO,
            total_amount=ZERO,
            shipped_qty=ZERO,
            address=get(payload, "address"),
            note=get(payload, "note") or get(payload, "remark"),
            created_by=self.user_id,
        )
        self.session.add(order)
        await self.session.flush()
        await self._write_lines(order, get(payload, "lines") or [])
        await self.write_custom_fields("sales_order", order.id, payload, enforce_required=True)
        return await self.detail(order.id)

    @transactional
    async def update(self, order_id: int, payload: Mapping[str, Any]) -> dict:
        """修改草稿销售订单（明细整体替换）。"""
        order = await self.orders.require(order_id, message="销售订单不存在")
        if order.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿状态的销售订单可以修改")
        if get(payload, "customerId") is not None:
            customer = await self.customers.require(
                as_int(get(payload, "customerId"), "客户"), message="客户不存在"
            )
            order.customer_id = customer.id
            order.customer_name = customer.name
        if get(payload, "orderDate") is not None:
            order.order_date = self._date(payload, "orderDate")
        if get(payload, "deliveryDate") is not None:
            order.delivery_date = self._date(payload, "deliveryDate")
        if get(payload, "warehouseId") is not None:
            order.warehouse_id = as_int(get(payload, "warehouseId"), "仓库")
        if get(payload, "salesmanId") is not None:
            order.salesman_id = as_int(get(payload, "salesmanId"), "业务员")
        if get(payload, "address") is not None:
            order.address = get(payload, "address")
        if get(payload, "note") is not None:
            order.note = get(payload, "note")
        if get(payload, "lines") is not None:
            for line in await self.orders.lines(order.id):
                await self.session.delete(line)
            await self.session.flush()
            await self._write_lines(order, get(payload, "lines") or [])
        await self.write_custom_fields("sales_order", order.id, payload)
        await self.session.flush()
        return await self.detail(order.id)

    async def _write_lines(self, order: SalesOrder, lines: Iterable[Mapping[str, Any]]) -> None:
        if not lines:
            raise AppError(ErrorCode.RULE_VIOLATION, "销售订单至少需要一行明细")
        total_qty, total_amount = ZERO, ZERO
        for index, line in enumerate(lines, start=1):
            product = await self.products.require(
                required(line, "productId", "物料"), message="物料不存在"
            )
            input_qty = q4(get(line, "qty", 0))
            if input_qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "销售数量必须大于 0", detail={"line": index})
            # BR-PLT-020：qty 恒为主单位数量，录入端原值留在 input_* 列
            conv = await self.uom.snapshot(product, input_qty, get(line, "unitId"))
            qty = conv["qty"]
            price = dec(get(line, "price", 0))
            amount = q2(qty * price)
            self.session.add(
                SalesOrderLine(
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
                    shipped_qty=ZERO,
                    status="OPEN",
                    delivery_date=self._date(line, "deliveryDate"),
                    is_make_to_order=1 if get(line, "isMakeToOrder") else 0,
                )
            )
            total_qty += qty
            total_amount += amount
        order.total_qty = q4(total_qty)
        order.total_amount = q2(total_amount)
        await self.session.flush()

    @transactional
    async def audit(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="销售订单不存在")
        order.status = transit("biz_doc", order.status, "AUDIT")
        order.audited_at = dt.datetime.now()
        order.audited_by = self.user_id
        await self.session.flush()
        # IF-22：订单确认事件推送（无订阅者时为空操作）
        from app.services.webhook_service import WebhookService

        await WebhookService(self.session).emit(
            "order.confirmed", entity="sales_order", entity_id=order.id,
            data={
                "soNo": order.so_no,
                "customerName": order.customer_name,
                "totalAmount": float(dec(order.total_amount or 0)),
            },
        )
        return await self.detail(order.id)

    @transactional
    async def submit(self, order_id: int, force: bool = False) -> dict:
        order = await self.orders.require(order_id, message="销售订单不存在")
        if not force:
            await self._ensure_credit(order)
        order.status = transit("biz_doc", order.status, "SUBMIT")
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def reject(self, order_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """审核驳回：待审核 → 已驳回，驳回原因写入 remark。"""
        order = await self.orders.require(order_id, message="销售订单不存在")
        order.status = transit("biz_doc", order.status, "REJECT")
        reason = get(payload, "reason") or get(payload, "remark")
        if reason:
            order.remark = str(reason)[:500]
        await self.session.flush()
        return await self.detail(order.id)

    async def _credit_used(self, customer_id: int) -> Decimal:
        """已用额度 = 未结应收余额合计（FN-007 → MD-029）。"""
        from sqlalchemy import func, select

        from app.models.finance import FinanceInvoice

        stmt = select(
            func.coalesce(func.sum(FinanceInvoice.amount - FinanceInvoice.settled_amount), 0)
        ).where(
            FinanceInvoice.tenant_id == self.tenant_id,
            FinanceInvoice.is_deleted == 0,
            FinanceInvoice.direction == "AR",
            FinanceInvoice.partner_id == customer_id,
            FinanceInvoice.status.in_(("OPEN", "PARTIAL")),
        )
        return dec((await self.session.execute(stmt)).scalar() or 0)

    async def _ensure_credit(self, order: SalesOrder) -> None:
        customer = await self.customers.require(
            order.customer_id, message="客户不存在"
        )
        limit = q2(dec(getattr(customer, "credit_limit", 0) or 0))
        if limit <= 0:
            return
        used = q2(await self._credit_used(order.customer_id))
        projected = q2(used + dec(order.total_amount))
        if projected > limit:
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                "客户信用额度超限，需强制提交权限",
                detail={
                    "creditLimit": str(limit),
                    "creditUsed": str(used),
                    "projected": str(projected),
                    "customerId": order.customer_id,
                },
            )

    async def credit(self, order_id: int) -> dict:
        """信用额度视图：额度 / 已用 / 本单占用 / 是否超限。"""
        order = await self.orders.require(order_id, message="销售订单不存在")
        customer = await self.customers.require(
            order.customer_id, message="客户不存在"
        )
        limit = q2(dec(getattr(customer, "credit_limit", 0) or 0))
        used = q2(await self._credit_used(order.customer_id))
        amount = q2(dec(order.total_amount))
        projected = q2(used + amount)
        unlimited = limit <= 0
        return {
            "customerId": customer.id,
            "customerName": customer.name,
            "creditLimit": str(limit),
            "creditUsed": str(used),
            "orderAmount": str(amount),
            "projected": str(projected),
            "available": str(q2(max(limit - projected, ZERO))),
            "unlimited": unlimited,
            "over": False if unlimited else projected > limit,
        }

    @transactional
    async def close(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="销售订单不存在")
        order.status = transit("biz_doc", order.status, "CLOSE")
        order.closed_at = dt.datetime.now()
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def cancel(self, order_id: int, payload: Mapping[str, Any]) -> dict:
        order = await self.orders.require(order_id, message="销售订单不存在")
        if dec(order.shipped_qty) > 0:
            raise AppError(ErrorCode.RULE_VIOLATION, "已有发货记录，不能取消")
        order.status = transit("biz_doc", order.status, "CANCEL")
        reason = get(payload, "reason") or get(payload, "remark")
        if reason:
            order.remark = f"取消原因：{str(reason)[:200]}"
        for line in await self.orders.lines(order.id):
            line.status = "CLOSED"
        await self.session.flush()
        return await self.detail(order.id)

    @transactional
    async def delete(self, order_id: int) -> dict:
        order = await self.orders.require(order_id, message="销售订单不存在")
        if order.status not in ("DRAFT", "CANCELLED", "REJECTED"):
            raise AppError(ErrorCode.INVALID_STATE, "当前状态不允许删除")
        for line in await self.orders.lines(order.id):
            await self.orders.soft_delete(line)
        await self.orders.soft_delete(order)
        await self.clear_custom_fields("sales_order", order_id)
        return {"success": True, "id": order_id}

    @transactional
    async def close_line(self, so_line_id: int) -> dict:
        """关闭未发完的明细行（剩余数量视为放弃）。"""
        line = await self.lines.require(so_line_id, message="销售订单行不存在")
        if line.status in ("CLOSED", "DONE"):
            raise AppError(ErrorCode.INVALID_STATE, "该明细行已执行完毕，无需关闭")
        line.status = "CLOSED"
        await self.session.flush()
        order = await self.orders.require(line.order_id, message="销售订单不存在")
        await self._refresh_order_status(order)
        return {"success": True, "id": so_line_id}

    async def remaining_lines(self, order_id: int) -> list[dict]:
        order = await self.orders.require(order_id, message="销售订单不存在")
        items = []
        for line in await self.orders.lines(order.id):
            if line.status in ("CLOSED",):
                continue
            remain = q4(dec(line.qty) - dec(line.shipped_qty))
            if remain <= 0:
                continue
            items.append({
                "soLineId": line.id,
                "productId": line.product_id,
                "productCode": line.product_code,
                "productName": line.product_name,
                "unitId": line.unit_id,
                "unitName": line.unit_name,
                "qty": float(remain),
                "orderQty": float(dec(line.qty)),
                "shippedQty": float(dec(line.shipped_qty)),
                "price": float(dec(line.price)),
                "deliveryDate": line.delivery_date.isoformat() if line.delivery_date else None,
            })
        return items

    async def _refresh_order_status(self, order: SalesOrder) -> None:
        """按明细执行情况刷新订单状态（不跨越已关闭/已取消）。"""
        lines = list(await self.orders.lines(order.id))
        shipped_total = q4(sum((dec(line.shipped_qty) for line in lines), ZERO))
        all_done = all(
            dec(line.shipped_qty) >= dec(line.qty) or line.status == "CLOSED"
            for line in lines
        )
        open_lines = [
            line
            for line in lines
            if line.status not in ("CLOSED", "DONE") and dec(line.shipped_qty) < dec(line.qty)
        ]
        order.shipped_qty = shipped_total
        if order.status in ("CLOSED", "CANCELLED", "DELETED"):
            return
        if all_done and shipped_total > 0:
            if order.status == "AUDITED":
                order.status = transit("biz_doc", order.status, "EXECUTE")
            order.status = transit("biz_doc", order.status, "CLOSE")
            order.closed_at = order.closed_at or dt.datetime.now()
        elif shipped_total > 0:
            if order.status == "AUDITED":
                order.status = transit("biz_doc", order.status, "PARTIAL")
            else:
                order.status = "PARTIALLY_EXECUTED"
        elif not open_lines:
            order.status = "CLOSED"
            order.closed_at = order.closed_at or dt.datetime.now()
        await self.session.flush()

    @transactional
    async def ship_from_order(self, so_id: int, shipment_lines: Iterable[Any]) -> None:
        """发货审核通过后：累计已发数量并按执行情况刷新订单状态。"""
        order = await self.orders.require(so_id, message="销售订单不存在")
        if order.status in ("CLOSED", "CANCELLED", "DELETED"):
            raise AppError(ErrorCode.INVALID_STATE, "销售订单已关闭或取消，不能发货")
        lines = {line.id: line for line in await self.orders.lines(order.id)}
        for item in shipment_lines:
            line = lines.get(item.so_line_id or 0)
            if line is None:
                continue
            line.shipped_qty = q4(dec(line.shipped_qty) + dec(item.qty))
            if dec(line.shipped_qty) >= dec(line.qty):
                line.status = "DONE"
            elif dec(line.shipped_qty) > 0:
                line.status = "PARTIAL"
        await self.session.flush()
        await self._refresh_order_status(order)

    async def items_page(self, params: Mapping[str, Any]) -> dict:
        """销售明细（行级）分页：订单头 + 明细行联合查询。"""
        from sqlalchemy import func, or_, select

        from app.repositories.query import count_of, pagination

        page, page_size = pagination(params)
        conditions = [
            SalesOrderLine.tenant_id == self.tenant_id,
            SalesOrderLine.is_deleted == 0,
            SalesOrder.is_deleted == 0,
        ]
        so_no = params.get("soNo")
        if so_no:
            conditions.append(SalesOrder.so_no.like(f"%{so_no}%"))
        customer_id = params.get("customerId")
        if customer_id:
            conditions.append(SalesOrder.customer_id == as_int(customer_id, "客户"))
        so_id = params.get("soId")
        if so_id:
            conditions.append(SalesOrder.id == as_int(so_id, "销售订单"))
        product_id = params.get("productId")
        if product_id:
            conditions.append(SalesOrderLine.product_id == as_int(product_id, "物料"))
        statuses = _split_values(params.get("status"))
        if statuses:
            conditions.append(SalesOrderLine.status.in_(statuses))
        order_statuses = _split_values(params.get("orderStatus"))
        if order_statuses:
            conditions.append(SalesOrder.status.in_(order_statuses))
        start = params.get("deliveryDateStart")
        if start:
            conditions.append(
                SalesOrderLine.delivery_date >= dt.date.fromisoformat(str(start)[:10])
            )
        end = params.get("deliveryDateEnd")
        if end:
            conditions.append(
                SalesOrderLine.delivery_date <= dt.date.fromisoformat(str(end)[:10])
            )
        keyword = params.get("keyword") or params.get("q")
        if isinstance(keyword, str) and keyword.strip():
            like = f"%{keyword.strip()}%"
            conditions.append(
                or_(
                    SalesOrder.so_no.like(like),
                    SalesOrder.customer_name.like(like),
                    SalesOrderLine.product_code.like(like),
                    SalesOrderLine.product_name.like(like),
                )
            )
        stmt = (
            select(SalesOrderLine, SalesOrder)
            .join(SalesOrder, SalesOrder.id == SalesOrderLine.order_id)
            .where(*conditions)
        )
        sort_map = {
            "deliveryDate": SalesOrderLine.delivery_date,
            "qty": SalesOrderLine.qty,
            "amount": SalesOrderLine.amount,
            "productCode": SalesOrderLine.product_code,
            "status": SalesOrderLine.status,
            "soNo": SalesOrder.so_no,
            "orderDate": SalesOrder.order_date,
            "createdAt": SalesOrderLine.created_at,
            "ids": SalesOrderLine.id,
        }
        order_clauses = []
        for item in str(params.get("sort") or "").split(","):
            item = item.strip()
            if not item:
                continue
            descending = item.startswith("-")
            name = item[1:] if descending else item
            column = sort_map.get(name)
            if column is None:
                raise AppError(
                    ErrorCode.SORT_FIELD_INVALID,
                    f"不支持的排序字段：{name}",
                    detail={"field": name},
                )
            order_clauses.append(column.desc() if descending else column.asc())
        if not order_clauses:
            order_clauses.append(SalesOrderLine.delivery_date.asc())
        order_clauses.append(SalesOrderLine.id.asc())
        stmt = stmt.order_by(*order_clauses)
        total = await count_of(self.session, stmt)
        rows = (
            await self.session.execute(
                stmt.offset((page - 1) * page_size).limit(page_size)
            )
        ).all()
        items = []
        for line, order in rows:
            remain = max(q4(dec(line.qty) - dec(line.shipped_qty)), ZERO)
            items.append({
                "soLineId": line.id,
                "soId": order.id,
                "soNo": order.so_no,
                "customerId": order.customer_id,
                "customerName": order.customer_name,
                "orderStatus": order.status,
                "orderStatusLabel": STATUS_LABELS.get(order.status, order.status),
                "orderDate": order.order_date.isoformat() if order.order_date else None,
                "seq": line.seq,
                "productId": line.product_id,
                "productCode": line.product_code,
                "productName": line.product_name,
                "unitId": line.unit_id,
                "unitName": line.unit_name,
                "qty": str(q4(line.qty)),
                "shippedQty": str(q4(line.shipped_qty)),
                "remainQty": str(remain),
                "price": str(q4(line.price)),
                "amount": str(q2(line.amount)),
                "deliveryDate": line.delivery_date.isoformat() if line.delivery_date else None,
                "lineStatus": line.status,
                "lineStatusLabel": line_status_label(line.status),
                "isMakeToOrder": bool(line.is_make_to_order),
            })
        return page_payload(items, total, page, page_size)

    def _date(self, payload: Mapping[str, Any], key: str) -> dt.date | None:
        value = get(payload, key)
        if not value:
            return None
        if isinstance(value, dt.date):
            return value
        return dt.date.fromisoformat(str(value)[:10])


class ShipmentService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.shipments = ShipmentRepo(session)
        self.order_svc = SalesOrderService(session)
        self.products = ProductRepo(session)
        self.warehouses = WarehouseRepo(session)
        self.numbering = NumberService(session)
        self.uom = UnitConverter(session, self.tenant_id)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.shipments.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    async def detail(self, shipment_id: int) -> dict:
        row = await self.shipments.require(shipment_id, message="发货单不存在")
        return {
            **serialize_row(row),
            "statusLabel": STATUS_LABELS.get(row.status, row.status),
            "lines": serialize_list(await self.shipments.lines(row.id)),
        }

    @transactional
    async def create(self, payload: Mapping[str, Any],
                     allow_over_ship: bool = False) -> dict:
        order = await self.order_svc.orders.require(
            required(payload, "soId", "销售订单"), message="销售订单不存在"
        )
        if order.status not in ("AUDITED", "PARTIALLY_EXECUTED"):
            raise AppError(
                ErrorCode.INVALID_STATE,
                "销售订单未审核或已结束，不能发货",
                detail={"status": order.status, "statusLabel": STATUS_LABELS.get(order.status)},
            )
        warehouse = await self.warehouses.require(
            required(payload, "warehouseId", "仓库"), message="仓库不存在"
        )
        carrier = get(payload, "carrier")
        logistics_no = get(payload, "logisticsNo")
        row = Shipment(
            tenant_id=self.tenant_id,
            shipment_no=await self.numbering.generate("shipment"),
            so_id=order.id,
            so_no=order.so_no,
            customer_id=order.customer_id,
            customer_name=order.customer_name,
            status="DRAFT",
            warehouse_id=warehouse.id,
            shipment_date=self._date(payload, "shipmentDate") or dt.date.today(),
            total_qty=ZERO,
            total_amount=ZERO,
            logistics_no=logistics_no,
            carrier=carrier,
            contact_name=get(payload, "contactName"),
            contact_phone=get(payload, "contactPhone"),
            address=get(payload, "address") or order.address,
            note=get(payload, "note"),
            created_by=self.user_id,
        )
        self.session.add(row)
        await self.session.flush()

        order_lines = {
            line.id: line for line in await self.order_svc.orders.lines(order.id)
        }
        total_qty, total_amount = ZERO, ZERO
        for line in get(payload, "lines") or []:
            product = await self.products.require(
                required(line, "productId", "物料"), message="物料不存在"
            )
            input_qty = q4(get(line, "qty", 0))
            if input_qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "发货数量必须大于 0")
            # BR-PLT-020：订单行与库存均以主单位记账，先折算再比对剩余量
            conv = await self.uom.snapshot(product, input_qty, get(line, "unitId"))
            qty = conv["qty"]
            so_line_id = get(line, "soLineId")
            so_line = order_lines.get(as_int(so_line_id, "订单行")) if so_line_id else None
            if so_line_id and so_line is None:
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "发货明细对应的销售订单行不存在",
                    detail={"soLineId": so_line_id},
                )
            if so_line is not None:
                if so_line.status == "CLOSED":
                    raise AppError(
                        ErrorCode.INVALID_STATE,
                        f"订单行「{so_line.product_name}」已关闭，不能发货",
                        detail={"soLineId": so_line.id},
                    )
                remain = dec(so_line.qty) - dec(so_line.shipped_qty)
                if qty > remain:
                    limit = q2(remain * Decimal("1.05"))
                    if qty > limit or not allow_over_ship:
                        raise AppError(
                            ErrorCode.REPORT_QTY_EXCEEDED,
                            "发货数量超过订单剩余数量",
                            detail={
                                "soLineId": so_line.id,
                                "remaining": float(q4(remain)),
                                "overShipLimit": float(limit),
                            },
                        )
            price = dec(get(line, "price", 0))
            amount = q2(qty * price)
            self.session.add(
                ShipmentLine(
                    tenant_id=self.tenant_id,
                    shipment_id=row.id,
                    so_line_id=so_line_id,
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
        if not get(payload, "lines"):
            raise AppError(ErrorCode.RULE_VIOLATION, "发货单至少需要一行明细")
        row.total_qty = q4(total_qty)
        row.total_amount = q2(total_amount)
        await self.session.flush()
        return await self.detail(row.id)

    @transactional
    async def audit(self, shipment_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        from app.services.qc_gate_service import override_from, require_gate
        from app.services.stock_service import StockService

        row = await self.shipments.require(shipment_id, message="发货单不存在")
        # ---- OQC 卡点（QM-011）：未启用时直接放行 ----
        pre_lines = list(await self.shipments.lines(row.id))
        if pre_lines:
            await require_gate(
                self.session,
                scope="OQC",
                tenant_id=self.tenant_id,
                shipment_id=row.id,
                product_id=pre_lines[0].product_id,
                batch_no=pre_lines[0].batch_no,
                override_reason=override_from(payload),
            )
        row.status = transit("biz_doc", row.status, "AUDIT")
        row.audited_at = dt.datetime.now()
        row.audited_by = self.user_id
        await self.session.flush()
        lines = list(await self.shipments.lines(row.id))
        await StockService(self.session).create_and_confirm(
            {
                "warehouseId": row.warehouse_id,
                "srcDocType": "SHIPMENT",
                "srcDocId": row.id,
                "srcDocNo": row.shipment_no,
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
            biz_type="SALES_OUT",
            order_type="OUT",
        )
        row.stock_order_id = await self._stock_order_id(row)
        await self._record_receivable(row)
        if row.so_id:
            await self.order_svc.ship_from_order(row.so_id, lines)
        await self.session.flush()
        # IF-22：发货延误事件推送（计划发货日已过才审核发出）
        if row.shipment_date and row.shipment_date < dt.date.today():
            from app.services.webhook_service import WebhookService

            await WebhookService(self.session).emit(
                "delivery.delayed", entity="shipment", entity_id=row.id,
                data={
                    "shipmentNo": row.shipment_no,
                    "soNo": row.so_no,
                    "customerName": row.customer_name,
                    "daysLate": (dt.date.today() - row.shipment_date).days,
                },
            )
        return await self.detail(row.id)

    async def _record_receivable(self, row: Shipment) -> None:
        """FN-007：销售出库 → 自动生成应收。"""
        from app.services.finance_service import FinanceInvoiceService

        amount = dec(row.total_amount)
        if amount <= ZERO:
            return
        await FinanceInvoiceService(self.session, "AR").record(
            partner_id=row.customer_id,
            partner_name=row.customer_name,
            source_type="SHIPMENT",
            source_id=row.id,
            source_no=row.shipment_no,
            amount=amount,
            doc_date=row.shipment_date,
            order_type="SO",
            order_id=row.so_id,
            order_no=row.so_no,
            remark="销售出库自动生成",
        )

    async def _stock_order_id(self, row: Shipment) -> int | None:
        from sqlalchemy import select

        from app.models.stock import StockOrder
        stmt = (
            select(StockOrder.id)
            .where(
                StockOrder.tenant_id == self.tenant_id,
                StockOrder.src_doc_type == "SHIPMENT",
                StockOrder.src_doc_id == row.id,
            )
            .order_by(StockOrder.id.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar()

    @transactional
    async def delete(self, shipment_id: int) -> dict:
        row = await self.shipments.require(shipment_id, message="发货单不存在")
        if row.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿状态可以删除")
        for line in await self.shipments.lines(row.id):
            await self.shipments.soft_delete(line)
        await self.shipments.soft_delete(row)
        return {"success": True, "id": shipment_id}

    def _date(self, payload: Mapping[str, Any], key: str) -> dt.date | None:
        value = get(payload, key)
        if not value:
            return None
        if isinstance(value, dt.date):
            return value
        return dt.date.fromisoformat(str(value)[:10])


class SalesReturnService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.returns = SalesReturnRepo(session)
        self.customers = CustomerRepo(session)
        self.products = ProductRepo(session)
        self.warehouses = WarehouseRepo(session)
        self.numbering = NumberService(session)
        self.uom = UnitConverter(session, self.tenant_id)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.returns.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    async def detail(self, return_id: int) -> dict:
        row = await self.returns.require(return_id, message="销售退货单不存在")
        return {
            **serialize_row(row),
            "statusLabel": STATUS_LABELS.get(row.status, row.status),
            "lines": serialize_list(await self.returns.lines(row.id)),
        }

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        customer = await self.customers.require(
            required(payload, "customerId", "客户"), message="客户不存在"
        )
        warehouse = await self.warehouses.require(
            required(payload, "warehouseId", "仓库"), message="仓库不存在"
        )
        source_id = get(payload, "sourceShipmentId")
        source = None
        if source_id:
            source = await ShipmentRepo(self.session).require(
                as_int(source_id, "发货单"), message="来源发货单不存在"
            )
            if source.status != "AUDITED":
                raise AppError(ErrorCode.INVALID_STATE, "只有已审核的发货单可以退货")
        returned = await self._returned_map(source.id) if source else {}
        row = SalesReturn(
            tenant_id=self.tenant_id,
            return_no=await self.numbering.generate("sales_return"),
            customer_id=customer.id,
            customer_name=customer.name,
            status="DRAFT",
            warehouse_id=warehouse.id,
            return_date=self._date(payload, "returnDate") or dt.date.today(),
            reason=get(payload, "reason"),
            total_qty=ZERO,
            total_amount=ZERO,
            source_shipment_id=source.id if source else None,
            source_shipment_no=source.shipment_no if source else None,
            is_rework=1 if get(payload, "isRework") else 0,
            created_by=self.user_id,
        )
        self.session.add(row)
        await self.session.flush()
        if not get(payload, "lines"):
            raise AppError(ErrorCode.RULE_VIOLATION, "退货单至少需要一行明细")
        total_qty, total_amount = ZERO, ZERO
        for line in get(payload, "lines") or []:
            product = await self.products.require(
                required(line, "productId", "物料"), message="物料不存在"
            )
            input_qty = q4(get(line, "qty", 0))
            if input_qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "退货数量必须大于 0")
            # BR-PLT-020：可退数量按主单位累计，先折算再比对
            conv = await self.uom.snapshot(product, input_qty, get(line, "unitId"))
            qty = conv["qty"]
            if source is not None:
                avail = await self._returnable_qty(source.id, product.id)
                already = returned.get(product.id, ZERO)
                remain = q4(avail - already)
                if qty > remain:
                    raise AppError(
                        ErrorCode.QTY_RULE,
                        f"物料「{product.name}」退货数量超过可退数量",
                        detail={
                            "productId": product.id,
                            "returnable": float(max(remain, ZERO)),
                        },
                    )
            price = dec(get(line, "price", 0))
            amount = q2(qty * price)
            self.session.add(
                SalesReturnLine(
                    tenant_id=self.tenant_id,
                    return_id=row.id,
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
                )
            )
            total_qty += qty
            total_amount += amount
        row.total_qty = q4(total_qty)
        row.total_amount = q2(total_amount)
        await self.session.flush()
        return await self.detail(row.id)

    async def _shipped_lines(self, shipment_id: int) -> list[ShipmentLine]:
        return list(await ShipmentRepo(self.session).lines(shipment_id))

    async def _returnable_qty(self, shipment_id: int, product_id: int) -> Decimal:
        """可退数量 = 该发货单该物料已发数量（按物料汇总）。"""
        total = ZERO
        for line in await self._shipped_lines(shipment_id):
            if line.product_id == product_id:
                total += dec(line.qty)
        return q4(total)

    async def _returned_map(self, shipment_id: int) -> dict[int, Decimal]:
        """同一来源发货单已开退货单（含草稿）的物料数量汇总。"""
        from sqlalchemy import select

        rows = (
            await self.session.execute(
                select(SalesReturnLine.product_id, SalesReturnLine.qty).where(
                    SalesReturnLine.tenant_id == self.tenant_id,
                    SalesReturnLine.is_deleted == 0,
                    SalesReturnLine.return_id.in_(
                        select(SalesReturn.id).where(
                            SalesReturn.tenant_id == self.tenant_id,
                            SalesReturn.is_deleted == 0,
                            SalesReturn.source_shipment_id == shipment_id,
                            SalesReturn.status != "CANCELLED",
                        )
                    ),
                )
            )
        ).all()
        out: dict[int, Decimal] = {}
        for product_id, qty in rows:
            out[product_id] = out.get(product_id, ZERO) + dec(qty)
        return out

    async def returnable_lines(self, shipment_id: int) -> list[dict]:
        """来源发货单的可退明细（已发 / 已退 / 可退）。"""
        source = await ShipmentRepo(self.session).require(
            shipment_id, message="来源发货单不存在"
        )
        returned = await self._returned_map(source.id)
        agg: dict[int, dict[str, Any]] = {}
        for line in await self._shipped_lines(source.id):
            item = agg.setdefault(
                line.product_id,
                {
                    "productId": line.product_id,
                    "productCode": line.product_code,
                    "productName": line.product_name,
                    "unitId": line.unit_id,
                    "shippedQty": ZERO,
                    "amount": ZERO,
                    "price": dec(line.price),
                    "batchNo": line.batch_no,
                },
            )
            item["shippedQty"] += dec(line.qty)
            item["amount"] += dec(line.amount)
        out: list[dict] = []
        for product_id, item in agg.items():
            already = returned.get(product_id, ZERO)
            remain = q4(item["shippedQty"] - already)
            out.append({
                "productId": item["productId"],
                "productCode": item["productCode"],
                "productName": item["productName"],
                "unitId": item["unitId"],
                "shippedQty": float(q4(item["shippedQty"])),
                "returnedQty": float(q4(already)),
                "returnableQty": float(max(remain, ZERO)),
                "price": float(q4(item["price"])),
                "amount": float(q2(item["amount"])),
                "batchNo": item["batchNo"],
            })
        return {
            "shipmentId": source.id,
            "shipmentNo": source.shipment_no,
            "soNo": source.so_no,
            "customerId": source.customer_id,
            "customerName": source.customer_name,
            "lines": out,
        }

    @transactional
    async def audit(self, return_id: int) -> dict:
        from app.services.stock_service import StockService

        row = await self.returns.require(return_id, message="销售退货单不存在")
        row.status = transit("biz_doc", row.status, "AUDIT")
        row.audited_at = dt.datetime.now()
        row.audited_by = self.user_id
        await self.session.flush()
        lines = list(await self.returns.lines(row.id))
        await StockService(self.session).create_and_confirm(
            {
                "warehouseId": row.warehouse_id,
                "srcDocType": "SALES_RETURN",
                "srcDocId": row.id,
                "srcDocNo": row.return_no,
                "lines": [
                    {
                        "productId": line.product_id,
                        "qty": float(dec(line.qty)),
                        "price": float(dec(line.price)),
                        "batchNo": line.batch_no,
                    }
                    for line in lines
                ],
            },
            biz_type="SALES_RETURN",
            order_type="IN",
        )
        row.stock_order_id = await self._stock_order_id(row)
        await self._record_return_receivable(row)
        await self.session.flush()
        return await self.detail(row.id)

    async def _record_return_receivable(self, row: SalesReturn) -> None:
        """FN-007：销售退货 → 生成负数应收（冲减客户欠款）。"""
        from app.services.finance_service import FinanceInvoiceService

        amount = dec(row.total_amount)
        if amount <= ZERO:
            return
        await FinanceInvoiceService(self.session, "AR").record(
            partner_id=row.customer_id,
            partner_name=row.customer_name,
            source_type="SALES_RETURN",
            source_id=row.id,
            source_no=row.return_no,
            amount=-amount,
            doc_date=row.return_date,
            remark=row.reason or "销售退货自动冲减",
        )

    async def _stock_order_id(self, row: SalesReturn) -> int | None:
        from sqlalchemy import select

        from app.models.stock import StockOrder

        stmt = (
            select(StockOrder.id)
            .where(
                StockOrder.tenant_id == self.tenant_id,
                StockOrder.src_doc_type == "SALES_RETURN",
                StockOrder.src_doc_id == row.id,
            )
            .order_by(StockOrder.id.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar()

    @transactional
    async def delete(self, return_id: int) -> dict:
        row = await self.returns.require(return_id, message="销售退货单不存在")
        if row.status != "DRAFT":
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿状态可以删除")
        for line in await self.returns.lines(row.id):
            await self.returns.soft_delete(line)
        await self.returns.soft_delete(row)
        return {"success": True, "id": return_id}

    def _date(self, payload: Mapping[str, Any], key: str) -> dt.date | None:
        value = get(payload, key)
        if not value:
            return None
        if isinstance(value, dt.date):
            return value
        return dt.date.fromisoformat(str(value)[:10])


class SalesService:
    """销售域门面。"""

    def __init__(self, session) -> None:
        self.orders = SalesOrderService(session)
        self.shipments = ShipmentService(session)
        self.returns = SalesReturnService(session)


__all__ = [
    "SalesService",
    "SalesOrderService",
    "ShipmentService",
    "SalesReturnService",
]
