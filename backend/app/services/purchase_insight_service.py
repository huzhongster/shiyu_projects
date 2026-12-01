"""采购洞察服务：采购明细、智能补货、采购履约跟踪。

口径（对齐 PRD ``07_PRD_采购与销售.md``）：

- **采购明细**：以采购订单行为粒度，剩余量 = 订单量 − 已到货 − 已关闭；
- **智能补货需求** = 安全库存 + 在制需求（未完工工单计划量）+ 已锁定库存；
- **智能补货供给** = 现存量 + 采购在途（已审核/部分执行的未到货数量）；
- **建议补货量** = max(0, 需求 − 供给)；
- **履约风险**：剩余天数 < 0 → 逾期；剩余天数 ≤ 3 且仍有未到货 → 预警；其余 → 正常。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Mapping

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import Product
from app.models.purchase import (
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReceipt,
    PurchaseReceiptLine,
)
from app.models.stock import StockBalance
from app.models.work_order import WorkOrder
from app.repositories.master_repo import ProductRepo
from app.repositories.query import pagination
from app.services.base import BaseService, ZERO, dec, get, q2, q4
from app.services.purchase_service import (
    DISPOSAL_LABELS,
    LINE_STATUS_LABELS,
    STATUS_LABELS,
    PurchaseOrderService,
)

#: 参与履约跟踪的采购订单状态
TRACK_STATUSES: tuple[str, ...] = ("AUDITED", "PARTIALLY_EXECUTED")
#: 未完工工单状态（计入在制需求）
WO_OPEN_STATUSES: tuple[str, ...] = ("DRAFT", "PLANNED", "DISPATCHED", "RUNNING", "PAUSED")
#: 不计入采购明细的订单状态
HIDDEN_STATUSES: tuple[str, ...] = ("CANCELLED", "DELETED", "REJECTED")


def _int_param(params: Mapping[str, Any], key: str) -> int | None:
    value = get(params, key)
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise AppError(ErrorCode.VALIDATION, f"{key} 必须为整数") from exc


def _date_param(params: Mapping[str, Any], key: str) -> str | None:
    value = get(params, key)
    if value in (None, ""):
        return None
    return str(value)[:10]


def _flag(params: Mapping[str, Any], key: str) -> bool:
    return str(get(params, key) or "").strip().lower() in {"true", "1", "yes"}


def _today() -> dt.date:
    return dt.date.today()


def _risk_of(remain_days: int | None, remain: Decimal) -> str:
    if remain <= 0:
        return "normal"
    if remain_days is None:
        return "warn"
    if remain_days < 0:
        return "overdue"
    if remain_days <= 3:
        return "warn"
    return "normal"


class PurchaseItemService(BaseService):
    """采购明细：跨订单的物料到货进度视图（PUR-04）。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.orders = PurchaseOrderService(session)

    async def _rows(self) -> list[dict]:
        stmt = (
            select(PurchaseOrderLine, PurchaseOrder)
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrder.is_deleted == 0,
                PurchaseOrder.status.notin_(HIDDEN_STATUSES),
            )
            .order_by(PurchaseOrder.expect_date.asc(), PurchaseOrder.po_no.asc())
        )
        rows = (await self.session.execute(stmt)).all()
        today = _today()
        items: list[dict] = []
        for line, order in rows:
            qty = q4(dec(line.qty))
            received = q4(dec(line.received_qty))
            closed = q4(dec(line.closed_qty))
            remain = qty - received - closed
            remain = q4(remain if remain > 0 else ZERO)
            expect = line.expect_date or order.expect_date
            remain_days = (expect - today).days if expect else None
            price = q4(dec(line.price))
            amount = q2(dec(line.amount))
            items.append({
                "poLineId": line.id,
                "poId": order.id,
                "poNo": order.po_no,
                "status": order.status,
                "statusLabel": STATUS_LABELS.get(order.status, order.status),
                "lineStatus": line.status,
                "lineStatusLabel": LINE_STATUS_LABELS.get(line.status or "", line.status),
                "supplierId": order.supplier_id,
                "supplierName": order.supplier_name,
                "productId": line.product_id,
                "productCode": line.product_code,
                "productName": line.product_name,
                "unitName": line.unit_name,
                "qty": str(qty),
                "receivedQty": str(received),
                "closedQty": str(closed),
                "remainQty": str(remain),
                "price": str(price),
                "amount": str(amount),
                "orderDate": order.order_date.isoformat() if order.order_date else None,
                "expectDate": expect.isoformat() if expect else None,
                "remainDays": remain_days,
                "overdue": bool(remain > 0 and remain_days is not None and remain_days < 0),
                "progress": 0 if qty <= 0 else int(min(100, round(float(received / qty) * 100))),
                "buyerId": order.buyer_id,
            })
        return items

    async def page(self, params: Mapping[str, Any]) -> dict:
        from app.schemas.serializer import page_payload

        page_no, page_size = pagination(params)
        rows = await self._filtered(params)
        total = len(rows)
        offset = (page_no - 1) * page_size
        return page_payload(rows[offset:offset + page_size], total, page_no, page_size)

    async def _filtered(self, params: Mapping[str, Any]) -> list[dict]:
        """按查询参数过滤明细行（列表与汇总共用同一口径）。"""
        rows = await self._rows()
        keyword = str(params.get("keyword") or params.get("q") or "").strip().lower()
        if keyword:
            rows = [
                row for row in rows
                if keyword in str(row["poNo"] or "").lower()
                or keyword in str(row["supplierName"] or "").lower()
                or keyword in str(row["productCode"] or "").lower()
                or keyword in str(row["productName"] or "").lower()
            ]
        for key, field in (("supplierId", "supplierId"), ("productId", "productId"),
                           ("poId", "poId")):
            value = _int_param(params, key)
            if value is not None:
                rows = [row for row in rows if row[field] == value]
        status = params.get("status")
        if status:
            wanted = {item.strip() for item in str(status).split(",") if item.strip()}
            rows = [row for row in rows if row["status"] in wanted]
        line_status = params.get("lineStatus")
        if line_status:
            wanted = {item.strip() for item in str(line_status).split(",") if item.strip()}
            rows = [row for row in rows if row["lineStatus"] in wanted]
        start = _date_param(params, "expectDateStart")
        if start:
            rows = [row for row in rows if (row["expectDate"] or "") >= start]
        end = _date_param(params, "expectDateEnd")
        if end:
            rows = [row for row in rows if (row["expectDate"] or "9999-12-31") <= end]
        if _flag(params, "onlyOpen"):
            rows = [row for row in rows if dec(row["remainQty"]) > 0]
        if _flag(params, "onlyOverdue"):
            rows = [row for row in rows if row["overdue"]]
        return rows

    async def summary(self, params: Mapping[str, Any]) -> dict:
        rows = await self._filtered(params)
        open_rows = [row for row in rows if dec(row["remainQty"]) > 0]
        return {
            "lineCount": len(rows),
            "openLineCount": len(open_rows),
            "overdueLineCount": sum(1 for row in open_rows if row["overdue"]),
            "totalQty": float(q4(sum((dec(row["qty"]) for row in rows), ZERO))),
            "receivedQty": float(q4(sum((dec(row["receivedQty"]) for row in rows), ZERO))),
            "remainQty": float(q4(sum((dec(row["remainQty"]) for row in rows), ZERO))),
            "remainAmount": float(q2(sum(
                (q2(dec(row["remainQty"]) * dec(row["price"])) for row in rows), ZERO
            ))),
            "updatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    @transactional
    async def close_line(self, po_line_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """关闭采购明细的剩余数量（BR-PUR-030：剩余不再收货，不计入在途）。"""
        payload = payload or {}
        stmt = select(PurchaseOrderLine).where(
            PurchaseOrderLine.tenant_id == self.tenant_id,
            PurchaseOrderLine.id == po_line_id,
            PurchaseOrderLine.is_deleted == 0,
        )
        line = (await self.session.execute(stmt)).scalars().first()
        if line is None:
            raise AppError(ErrorCode.NOT_FOUND, "采购明细不存在")
        order = await self.orders.orders.require(line.order_id, message="采购订单不存在")
        if order.status not in TRACK_STATUSES:
            raise AppError(
                ErrorCode.INVALID_STATE,
                "只有已审核或部分执行的采购订单可以关闭明细",
                detail={"status": order.status},
            )
        remain = q4(dec(line.qty) - dec(line.received_qty) - dec(line.closed_qty))
        if remain <= 0:
            raise AppError(ErrorCode.INVALID_STATE, "该明细已无可关闭数量")
        line.closed_qty = q4(dec(line.closed_qty) + remain)
        line.status = "CLOSED"
        line.remark = get(payload, "reason") or line.remark
        await self.session.flush()
        # 整单：全部到货或关闭后自动结案
        lines = list(await self.orders.orders.lines(order.id))
        done = all(
            dec(row.received_qty) + dec(row.closed_qty) >= dec(row.qty) for row in lines
        )
        if done:
            order.status = "CLOSED"
            order.closed_at = order.closed_at or dt.datetime.now()
        elif dec(order.received_qty) > 0:
            order.status = "PARTIALLY_EXECUTED"
        await self.session.flush()
        return await self.orders.detail(order.id)


class PurchaseReplenishmentService(BaseService):
    """智能补货：安全库存 + 在制需求 − 供给，给出建议采购量（PUR-05）。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.products = ProductRepo(session)
        self.order_svc = PurchaseOrderService(session)

    # ------------------------------------------------------------------ 数据源
    async def _stock_map(self) -> dict[int, dict[str, Decimal]]:
        stmt = (
            select(
                StockBalance.product_id,
                func.coalesce(func.sum(StockBalance.qty), 0),
                func.coalesce(func.sum(StockBalance.locked_qty), 0),
            )
            .where(StockBalance.tenant_id == self.tenant_id)
            .group_by(StockBalance.product_id)
        )
        return {
            int(pid): {"qty": q4(dec(qty)), "locked": q4(dec(locked))}
            for pid, qty, locked in (await self.session.execute(stmt)).all()
        }

    async def _wip_map(self) -> dict[int, Decimal]:
        stmt = (
            select(
                WorkOrder.product_id,
                func.coalesce(func.sum(WorkOrder.plan_qty), 0),
            )
            .where(
                WorkOrder.tenant_id == self.tenant_id,
                WorkOrder.is_deleted == 0,
                WorkOrder.status.in_(WO_OPEN_STATUSES),
            )
            .group_by(WorkOrder.product_id)
        )
        return {
            int(pid): q4(dec(total))
            for pid, total in (await self.session.execute(stmt)).all()
        }

    async def _on_way_map(self) -> dict[int, Decimal]:
        stmt = (
            select(
                PurchaseOrderLine.product_id,
                func.coalesce(
                    func.sum(
                        PurchaseOrderLine.qty
                        - PurchaseOrderLine.received_qty
                        - PurchaseOrderLine.closed_qty
                    ),
                    0,
                ),
            )
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrder.is_deleted == 0,
                PurchaseOrder.status.in_(TRACK_STATUSES),
            )
            .group_by(PurchaseOrderLine.product_id)
        )
        return {
            int(pid): q4(dec(total)) if dec(total) > 0 else ZERO
            for pid, total in (await self.session.execute(stmt)).all()
        }

    async def _last_purchase_map(self) -> dict[int, dict]:
        """每个物料最近一次采购的供应商与单价，用于给出建议供应商。"""
        stmt = (
            select(
                PurchaseOrderLine.product_id,
                PurchaseOrderLine.price,
                PurchaseOrder.supplier_id,
                PurchaseOrder.supplier_name,
                PurchaseOrder.order_date,
            )
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrder.is_deleted == 0,
                PurchaseOrder.status.notin_(HIDDEN_STATUSES),
            )
            .order_by(PurchaseOrder.order_date.desc().nullslast(), PurchaseOrder.id.desc())
        )
        result: dict[int, dict] = {}
        for pid, price, supplier_id, supplier_name, order_date in (
            await self.session.execute(stmt)
        ).all():
            key = int(pid)
            if key in result:
                continue
            result[key] = {
                "supplierId": supplier_id,
                "supplierName": supplier_name,
                "price": q4(dec(price)),
                "lastOrderDate": order_date.isoformat() if order_date else None,
            }
        return result

    # ------------------------------------------------------------------ 明细
    async def _rows(self) -> list[dict]:
        stmt = (
            select(Product)
            .where(
                Product.tenant_id == self.tenant_id,
                Product.is_deleted == 0,
                Product.status == "ACTIVE",
            )
            .order_by(Product.code.asc())
        )
        products = list((await self.session.execute(stmt)).scalars().all())
        stock = await self._stock_map()
        wip = await self._wip_map()
        on_way = await self._on_way_map()
        latest = await self._last_purchase_map()
        items: list[dict] = []
        for product in products:
            balance = stock.get(product.id, {"qty": ZERO, "locked": ZERO})
            safety = q4(dec(product.safety_stock))
            locked = q4(balance["locked"])
            wip_qty = q4(wip.get(product.id, ZERO))
            demand = q4(safety + wip_qty + locked)
            supply = q4(balance["qty"] + on_way.get(product.id, ZERO))
            if demand <= 0 and supply <= 0:
                continue
            need = q4(demand - supply)
            suggest = need if need > 0 else ZERO
            last = latest.get(product.id) or {}
            price = q4(dec(last.get("price") or product.standard_cost))
            items.append({
                "productId": product.id,
                "productCode": product.code,
                "productName": product.name,
                "spec": product.spec,
                "unitId": product.unit_id,
                "unitName": product.unit_name,
                "category": product.category,
                "safetyStock": str(safety),
                "onHandQty": str(q4(balance["qty"])),
                "lockedQty": str(locked),
                "wipQty": str(wip_qty),
                "demandQty": str(demand),
                "onWayQty": str(q4(on_way.get(product.id, ZERO))),
                "supplyQty": str(supply),
                "suggestQty": str(suggest),
                "suggestAmount": str(q2(suggest * price)),
                "suggestSupplierId": last.get("supplierId"),
                "suggestSupplierName": last.get("supplierName"),
                "suggestPrice": str(price),
                "lastOrderDate": last.get("lastOrderDate"),
                "shortage": suggest > 0,
            })
        return items

    async def summary(self, params: Mapping[str, Any] | None = None) -> dict:
        rows = await self._rows()
        shortage = [row for row in rows if row["shortage"]]
        return {
            "productCount": len(rows),
            "shortageCount": len(shortage),
            "suggestQty": float(q4(sum((dec(row["suggestQty"]) for row in rows), ZERO))),
            "suggestAmount": float(q2(sum(
                (dec(row["suggestAmount"]) for row in rows), ZERO
            ))),
            "wipQty": float(q4(sum((dec(row["wipQty"]) for row in rows), ZERO))),
            "onWayQty": float(q4(sum((dec(row["onWayQty"]) for row in rows), ZERO))),
            "updatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    async def page(self, params: Mapping[str, Any]) -> dict:
        from app.schemas.serializer import page_payload

        page_no, page_size = pagination(params)
        rows = await self._rows()
        keyword = str(params.get("keyword") or params.get("q") or "").strip().lower()
        if keyword:
            rows = [
                row for row in rows
                if keyword in str(row["productCode"] or "").lower()
                or keyword in str(row["productName"] or "").lower()
            ]
        supplier_id = _int_param(params, "supplierId")
        if supplier_id is not None:
            rows = [row for row in rows if row["suggestSupplierId"] == supplier_id]
        category = params.get("category")
        if category:
            rows = [row for row in rows if row["category"] == category]
        if str(params.get("onlyShortage") or "true").strip().lower() in {"true", "1"}:
            rows = [row for row in rows if row["shortage"]]
        total = len(rows)
        offset = (page_no - 1) * page_size
        return page_payload(rows[offset:offset + page_size], total, page_no, page_size)

    # ------------------------------------------------------------------ 生成
    @transactional
    async def generate(self, payload: Mapping[str, Any]) -> dict:
        """按供应商分组生成**草稿**采购订单（BR-PUR-021：不自动审核）。"""
        raw_items = list(get(payload, "items") or [])
        if not raw_items:
            product_ids = {int(pid) for pid in (get(payload, "productIds") or [])}
            rows = await self._rows()
            if product_ids:
                rows = [row for row in rows if row["productId"] in product_ids]
            raw_items = [
                {
                    "productId": row["productId"],
                    "qty": row["suggestQty"],
                    "price": row["suggestPrice"],
                    "supplierId": row["suggestSupplierId"],
                }
                for row in rows
                if row["shortage"]
            ]
        if not raw_items:
            raise AppError(ErrorCode.RULE_VIOLATION, "没有可生成的补货明细")
        groups: dict[int, list[dict]] = {}
        skipped: list[dict] = []
        for item in raw_items:
            supplier_id = get(item, "supplierId")
            qty = q4(dec(get(item, "qty") or 0))
            if not supplier_id:
                skipped.append({
                    "productId": get(item, "productId"),
                    "reason": "未指定供应商，请先在采购订单中选择默认供应商",
                })
                continue
            if qty <= 0:
                skipped.append({"productId": get(item, "productId"), "reason": "建议数量为 0"})
                continue
            groups.setdefault(int(supplier_id), []).append({
                "productId": int(get(item, "productId")),
                "qty": str(qty),
                "price": str(q4(dec(get(item, "price") or 0))),
            })
        created: list[dict] = []
        expect_date = get(payload, "expectDate") or _today().isoformat()
        for supplier_id, lines in groups.items():
            order = await self.order_svc._create({
                "supplierId": supplier_id,
                "warehouseId": get(payload, "warehouseId"),
                "orderDate": _today().isoformat(),
                "expectDate": expect_date,
                "note": get(payload, "note") or "智能补货建议生成",
                "lines": lines,
            })
            created.append({
                "poId": order["id"],
                "poNo": order["poNo"],
                "supplierId": supplier_id,
                "supplierName": order.get("supplierName"),
                "lineCount": len(lines),
                "totalQty": order.get("totalQty"),
                "totalAmount": order.get("totalAmount"),
            })
        return {"created": created, "skipped": skipped}


class PurchaseFulfillmentService(BaseService):
    """采购履约跟踪：在途数量、到货风险与逾期预警（PUR-06）。"""

    def __init__(self, session) -> None:
        super().__init__(session)

    async def _rows(self) -> list[dict]:
        stmt = (
            select(PurchaseOrderLine, PurchaseOrder)
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrder.is_deleted == 0,
                PurchaseOrder.status.in_(TRACK_STATUSES),
            )
            .order_by(PurchaseOrder.expect_date.asc(), PurchaseOrder.po_no.asc())
        )
        rows = (await self.session.execute(stmt)).all()
        today = _today()
        items: list[dict] = []
        for line, order in rows:
            qty = q4(dec(line.qty))
            received = q4(dec(line.received_qty))
            closed = q4(dec(line.closed_qty))
            remain = q4(qty - received - closed)
            if remain <= 0:
                continue
            expect = line.expect_date or order.expect_date
            remain_days = (expect - today).days if expect else None
            risk = _risk_of(remain_days, remain)
            items.append({
                "poLineId": line.id,
                "poId": order.id,
                "poNo": order.po_no,
                "supplierId": order.supplier_id,
                "supplierName": order.supplier_name,
                "productId": line.product_id,
                "productCode": line.product_code,
                "productName": line.product_name,
                "unitName": line.unit_name,
                "qty": str(qty),
                "receivedQty": str(received),
                "closedQty": str(closed),
                "remainQty": str(remain),
                "remainAmount": str(q2(remain * dec(line.price))),
                "price": str(q4(dec(line.price))),
                "orderDate": order.order_date.isoformat() if order.order_date else None,
                "expectDate": expect.isoformat() if expect else None,
                "remainDays": remain_days,
                "delayDays": max(0, -remain_days) if remain_days is not None else 0,
                "risk": risk,
                "status": order.status,
                "statusLabel": STATUS_LABELS.get(order.status, order.status),
                "progress": 0 if qty <= 0 else int(min(100, round(float(received / qty) * 100))),
            })
        return items

    async def page(self, params: Mapping[str, Any]) -> dict:
        from app.schemas.serializer import page_payload

        page_no, page_size = pagination(params)
        rows = await self._rows()
        keyword = str(params.get("keyword") or params.get("q") or "").strip().lower()
        if keyword:
            rows = [
                row for row in rows
                if keyword in str(row["poNo"] or "").lower()
                or keyword in str(row["supplierName"] or "").lower()
                or keyword in str(row["productCode"] or "").lower()
                or keyword in str(row["productName"] or "").lower()
            ]
        supplier_id = _int_param(params, "supplierId")
        if supplier_id is not None:
            rows = [row for row in rows if row["supplierId"] == supplier_id]
        risk = params.get("risk")
        if risk:
            wanted = {item.strip() for item in str(risk).split(",") if item.strip()}
            rows = [row for row in rows if row["risk"] in wanted]
        start = _date_param(params, "expectDateStart")
        if start:
            rows = [row for row in rows if (row["expectDate"] or "") >= start]
        end = _date_param(params, "expectDateEnd")
        if end:
            rows = [row for row in rows if (row["expectDate"] or "9999-12-31") <= end]
        total = len(rows)
        offset = (page_no - 1) * page_size
        return page_payload(rows[offset:offset + page_size], total, page_no, page_size)

    async def summary(self, params: Mapping[str, Any] | None = None) -> dict:
        rows = await self._rows()
        counts = {"normal": 0, "warn": 0, "overdue": 0}
        for row in rows:
            counts[row["risk"]] = counts.get(row["risk"], 0) + 1
        return {
            "lineCount": len(rows),
            "supplierCount": len({row["supplierId"] for row in rows if row["supplierId"]}),
            "remainQty": float(q4(sum((dec(row["remainQty"]) for row in rows), ZERO))),
            "remainAmount": float(q2(sum(
                (dec(row["remainAmount"]) for row in rows), ZERO
            ))),
            **counts,
            "updatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }


class PurchaseInsightService:
    """采购洞察门面，方便 API 层一次性注入。"""

    def __init__(self, session) -> None:
        self.items = PurchaseItemService(session)
        self.replenishment = PurchaseReplenishmentService(session)
        self.fulfillment = PurchaseFulfillmentService(session)


__all__ = [
    "DISPOSAL_LABELS",
    "PurchaseFulfillmentService",
    "PurchaseInsightService",
    "PurchaseItemService",
    "PurchaseReplenishmentService",
    "PurchaseReceipt",
    "PurchaseReceiptLine",
]
