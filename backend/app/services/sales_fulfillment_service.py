"""销售履约助手：需求测算、库存/齐套状态、风险预警与安排生产。

口径（对齐 PRD ``09_PRD_报表看板与大屏.md`` 与 ``04_PRD_生产工单与任务.md``）：

- **待发数量** = 订单行数量 − 已发数量；
- **可用库存** = 现有库存合计 − 安全库存（不足 0 记 0）；
- **缺口数量** = 待发数量 − 可用库存（不足 0 记 0）；
- **生产周期** = 工艺路线各工序标准工时合计 ÷ 8 小时/天，向上取整，最小 1 天；
- **履约风险**：剩余天数 < 0 → 逾期；有缺口且（生产周期×1.2 > 剩余天数 或
  无标准工时且剩余天数 ≤ 3）→ 预警；其余 → 正常。判定命中即停。
"""

from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal
from typing import Any, Mapping

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import Bom, Route, RouteStep
from app.models.sales import SalesOrder, SalesOrderLine
from app.models.stock import StockBalance
from app.models.work_order import WorkOrder
from app.repositories.master_repo import BomRepo, ProductRepo, RouteRepo
from app.repositories.trade_repo import SalesOrderLineRepo, SalesOrderRepo
from app.services.base import BaseService, ZERO, as_id_list, dec, get, q2, q4
from app.services.purchase_service import STATUS_LABELS as DOC_STATUS_LABELS
from app.services.work_order_service import STATUS_LABELS as WO_STATUS_LABELS
from app.services.work_order_service import WorkOrderService

#: 参与履约跟踪的订单状态
TRACK_STATUSES: tuple[str, ...] = ("AUDITED", "PARTIALLY_EXECUTED")
#: 未完工工单状态
WO_OPEN_STATUSES: tuple[str, ...] = ("DRAFT", "PLANNED", "DISPATCHED", "RUNNING", "PAUSED")
#: 工时口径：每天可用工时（分钟）
MINUTES_PER_DAY = 480


class SalesFulfillmentService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.orders = SalesOrderRepo(session)
        self.lines = SalesOrderLineRepo(session)
        self.products = ProductRepo(session)
        self.boms = BomRepo(session)
        self.routes = RouteRepo(session)
        self.work_orders = WorkOrderService(session)

    # ------------------------------------------------------------------ 基础数据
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
        rows = (await self.session.execute(stmt)).all()
        return {
            product_id: {"qty": dec(qty), "locked": dec(locked)}
            for product_id, qty, locked in rows
        }

    async def _wo_map(self) -> dict[int, list[WorkOrder]]:
        stmt = (
            select(WorkOrder).where(
                WorkOrder.tenant_id == self.tenant_id,
                WorkOrder.is_deleted == 0,
                WorkOrder.sales_order_id.is_not(None),
                WorkOrder.status.in_(WO_OPEN_STATUSES),
            )
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        out: dict[int, list[WorkOrder]] = {}
        for wo in rows:
            out.setdefault(wo.sales_order_id or 0, []).append(wo)
        return out

    async def _product_map(self, ids: set[int]) -> dict[int, Any]:
        if not ids:
            return {}
        stmt = select(self.products.model).where(
            self.products.model.tenant_id == self.tenant_id,
            self.products.model.id.in_(ids),
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return {row.id: row for row in rows}

    async def _lead_days(self, product: Any, cache: dict[int, int | None]) -> int | None:
        """生产周期（天）：工艺路线标准工时合计 ÷ 8h，向上取整。"""
        product_id = product.id
        if product_id in cache:
            return cache[product_id]
        route_id = getattr(product, "default_route_id", None)
        route = None
        if route_id:
            route = await self.routes.get_by_id(int(route_id))
        if route is None:
            route = await self.routes.default_for(product_id)
        minutes = ZERO
        if route is not None:
            steps = await self.routes.steps(route.id)
            minutes = sum((dec(step.standard_minutes) for step in steps), ZERO)
        result = int(math.ceil(minutes / MINUTES_PER_DAY)) if minutes > 0 else None
        if result is not None and result < 1:
            result = 1
        cache[product_id] = result
        return result

    async def _kitting(self, product_id: int, demand: Decimal) -> dict:
        """齐套计算：按默认 BOM 展开，逐料比对现有库存。"""
        bom = await self.boms.default_for(product_id)
        if bom is None:
            return {
                "bomId": None,
                "bomCode": None,
                "state": "NONE",
                "stateLabel": "无 BOM",
                "itemTotal": 0,
                "itemReady": 0,
                "items": [],
            }
        lines = list(await self.boms.lines(bom.id))
        stock = await self._stock_map()
        products = await self._product_map({line.material_id for line in lines})
        base_qty = dec(bom.base_qty) or dec(1)
        factor = dec(demand) / base_qty
        items: list[dict] = []
        ready = 0
        for line in lines:
            need = q4(q2(dec(line.qty) * factor * (1 + dec(line.loss_rate))))
            on_hand = stock.get(line.material_id, {}).get("qty", ZERO)
            product = products.get(line.material_id)
            ok = on_hand >= need
            ready += 1 if ok else 0
            items.append({
                "materialId": line.material_id,
                "materialCode": product.code if product else None,
                "materialName": product.name if product else None,
                "unitName": product.unit_name if product else None,
                "qtyPerUnit": float(dec(line.qty)),
                "lossRate": float(dec(line.loss_rate)),
                "requireQty": float(need),
                "onHandQty": float(q4(on_hand)),
                "shortageQty": float(q4(max(need - on_hand, ZERO))),
                "enough": ok,
            })
        total = len(lines)
        return {
            "bomId": bom.id,
            "bomCode": bom.code,
            "state": "READY" if ready == total else "SHORT",
            "stateLabel": "齐套" if ready == total else f"缺料 {total - ready}/{total}",
            "itemTotal": total,
            "itemReady": ready,
            "items": items,
        }

    # ------------------------------------------------------------------ 行的装配
    async def _rows(self) -> list[dict]:
        """全量履约行（订单行级），未分页。"""
        stmt = (
            select(SalesOrderLine, SalesOrder)
            .join(SalesOrder, SalesOrder.id == SalesOrderLine.order_id)
            .where(
                SalesOrderLine.tenant_id == self.tenant_id,
                SalesOrderLine.is_deleted == 0,
                SalesOrder.is_deleted == 0,
                SalesOrder.status.in_(TRACK_STATUSES),
                SalesOrderLine.status.notin_(("CLOSED", "DONE")),
            )
            .order_by(SalesOrderLine.delivery_date.asc(), SalesOrderLine.id.asc())
        )
        pairs = (await self.session.execute(stmt)).all()
        stock = await self._stock_map()
        wo_map = await self._wo_map()
        products = await self._product_map({line.product_id for line, _ in pairs})
        lead_cache: dict[int, int | None] = {}
        today = dt.date.today()
        rows: list[dict] = []
        for line, order in pairs:
            remain = q4(dec(line.qty) - dec(line.shipped_qty))
            if remain <= 0:
                continue
            product = products.get(line.product_id)
            safety = dec(getattr(product, "safety_stock", 0) or 0)
            on_hand = stock.get(line.product_id, {}).get("qty", ZERO)
            available = q4(max(on_hand - safety, ZERO))
            shortage = q4(max(remain - available, ZERO))
            wos = wo_map.get(order.id, [])
            wo_rows = []
            planned = ZERO
            good = ZERO
            expected: dt.datetime | None = None
            for wo in wos:
                if wo.product_id != line.product_id:
                    continue
                planned += dec(wo.plan_qty)
                good += dec(wo.good_qty_total)
                if wo.plan_end_at and (expected is None or wo.plan_end_at > expected):
                    expected = wo.plan_end_at
                wo_rows.append({
                    "id": wo.id,
                    "woNo": wo.wo_no,
                    "status": wo.status,
                    "statusLabel": WO_STATUS_LABELS.get(wo.status, wo.status),
                    "planQty": float(q4(wo.plan_qty)),
                    "goodQty": float(q4(wo.good_qty_total)),
                    "planEndAt": wo.plan_end_at.strftime("%Y-%m-%d") if wo.plan_end_at else None,
                    "progress": float(
                        round(dec(wo.good_qty_total) * 100 / dec(wo.plan_qty), 1)
                    ) if dec(wo.plan_qty) > 0 else 0.0,
                    "isDelayed": bool(wo.is_delayed),
                })
            delivery = line.delivery_date or order.delivery_date
            remain_days = (delivery - today).days if delivery else None
            lead_days = await self._lead_days(product, lead_cache) if product else None
            risk = self._risk(remain_days, shortage, lead_days)
            kitting = await self._kitting(line.product_id, remain)
            target = q4(max(remain - planned, ZERO)) if planned > 0 else remain
            percent = float(round(good * 100 / remain, 1)) if remain > 0 else 0.0
            rows.append({
                "soLineId": line.id,
                "soId": order.id,
                "soNo": order.so_no,
                "customerId": order.customer_id,
                "customerName": order.customer_name,
                "status": order.status,
                "statusLabel": DOC_STATUS_LABELS.get(order.status, order.status),
                "orderDate": order.order_date.isoformat() if order.order_date else None,
                "seq": line.seq,
                "productId": line.product_id,
                "productCode": line.product_code,
                "productName": line.product_name,
                "unitName": line.unit_name,
                "qty": float(q4(line.qty)),
                "shippedQty": float(q4(line.shipped_qty)),
                "remainQty": float(remain),
                "price": float(q4(line.price)),
                "amount": float(q2(line.amount)),
                "deliveryDate": delivery.isoformat() if delivery else None,
                "remainDays": remain_days,
                "onHandQty": float(q4(on_hand)),
                "safetyStock": float(q4(safety)),
                "availableQty": float(available),
                "shortageQty": float(shortage),
                "stockState": "ENOUGH" if shortage <= 0 else "SHORT",
                "stockStateLabel": "充足" if shortage <= 0 else "短缺",
                "kittingState": kitting["state"],
                "kittingLabel": kitting["stateLabel"],
                "workOrders": wo_rows,
                "workOrderNos": [item["woNo"] for item in wo_rows],
                "plannedQty": float(q4(planned)),
                "goodQty": float(q4(good)),
                "progress": percent,
                "expectedFinish": expected.strftime("%Y-%m-%d") if expected else None,
                "leadDays": lead_days,
                "arrangeQty": float(target),
                "isMakeToOrder": bool(line.is_make_to_order),
                "risk": risk,
                "riskLabel": {"OVERDUE": "逾期", "WARN": "预警", "NORMAL": "正常"}[risk],
            })
        return rows

    def _risk(self, remain_days: int | None, shortage: Decimal, lead_days: int | None) -> str:
        if remain_days is not None and remain_days < 0:
            return "OVERDUE"
        if shortage > 0:
            if lead_days is not None:
                if remain_days is not None and remain_days < lead_days * 1.2:
                    return "WARN"
            elif remain_days is not None and remain_days <= 3:
                return "WARN"
        return "NORMAL"

    # ------------------------------------------------------------------ 列表
    async def summary(self) -> dict:
        rows = await self._rows()
        counts = {"total": len(rows), "normal": 0, "warn": 0, "overdue": 0}
        for row in rows:
            key = {"NORMAL": "normal", "WARN": "warn", "OVERDUE": "overdue"}[row["risk"]]
            counts[key] += 1
        shortage_rows = sum(1 for row in rows if row["stockState"] == "SHORT")
        no_wo_rows = sum(1 for row in rows if not row["workOrders"])
        return {
            **counts,
            "shortageRows": shortage_rows,
            "noWorkOrderRows": no_wo_rows,
            "pendingQty": float(q4(sum((dec(row["remainQty"]) for row in rows), ZERO))),
            "updatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    async def page(self, params: Mapping[str, Any]) -> dict:
        from app.repositories.query import pagination

        page_no, page_size = pagination(params)
        rows = await self._rows()
        keyword = str(params.get("keyword") or params.get("q") or "").strip().lower()
        if keyword:
            rows = [
                row for row in rows
                if keyword in str(row["soNo"] or "").lower()
                or keyword in str(row["customerName"] or "").lower()
                or keyword in str(row["productCode"] or "").lower()
                or keyword in str(row["productName"] or "").lower()
            ]
        customer_id = params.get("customerId")
        if customer_id:
            rows = [row for row in rows if row["customerId"] == int(customer_id)]
        risk = params.get("risk")
        if risk:
            wanted = {item.strip() for item in str(risk).split(",") if item.strip()}
            rows = [row for row in rows if row["risk"] in wanted]
        stock_state = params.get("stockState")
        if stock_state:
            rows = [row for row in rows if row["stockState"] == stock_state]
        kitting_state = params.get("kittingState")
        if kitting_state:
            rows = [row for row in rows if row["kittingState"] == kitting_state]
        so_no = params.get("soNo")
        if so_no:
            rows = [row for row in rows if so_no in str(row["soNo"] or "")]
        start = params.get("deliveryDateStart")
        if start:
            rows = [row for row in rows if (row["deliveryDate"] or "") >= str(start)[:10]]
        end = params.get("deliveryDateEnd")
        if end:
            rows = [row for row in rows if (row["deliveryDate"] or "9999-12-31") <= str(end)[:10]]
        only_short = str(params.get("onlyShortage") or "").lower() in {"true", "1"}
        if only_short:
            rows = [row for row in rows if row["stockState"] == "SHORT"]
        total = len(rows)
        offset = (page_no - 1) * page_size
        return {
            "items": rows[offset: offset + page_size],
            "total": total,
            "page": page_no,
            "pageSize": page_size,
        }

    # ------------------------------------------------------------------ 需求
    async def requirement(self, so_line_id: int) -> dict:
        line = await self.lines.require(so_line_id, message="销售订单行不存在")
        order = await self.orders.require(line.order_id, message="销售订单不存在")
        product = await self.products.require(line.product_id, message="产品不存在")
        stock = (await self._stock_map()).get(product.id, {"qty": ZERO, "locked": ZERO})
        wip = await self._wip_demand(product.id)
        on_way = await self._on_way(product.id)
        remain = q4(dec(line.qty) - dec(line.shipped_qty))
        safety = dec(getattr(product, "safety_stock", 0) or 0)
        available = q4(stock["qty"] - safety - stock["locked"])
        if available < 0:
            available = ZERO
        net = q4(max(remain - available - wip - on_way, ZERO))
        lead_days = await self._lead_days(product, {})
        delivery = line.delivery_date or order.delivery_date
        remain_days = (delivery - dt.date.today()).days if delivery else None
        return {
            "soLineId": line.id,
            "soNo": order.so_no,
            "customerName": order.customer_name,
            "productId": product.id,
            "productCode": product.code,
            "productName": product.name,
            "unitName": product.unit_name,
            "remainQty": float(remain),
            "safetyStock": float(q4(safety)),
            "wipDemand": float(q4(wip)),
            "lockedQty": float(q4(stock["locked"])),
            "onHandQty": float(q4(stock["qty"])),
            "availableQty": float(available),
            "onWayQty": float(q4(on_way)),
            "netDemand": float(net),
            "deliveryDate": delivery.isoformat() if delivery else None,
            "remainDays": remain_days,
            "leadDays": lead_days,
            "formula": (
                "净需求 = 待发数量 − 可用库存 − 在制数量 − 在途数量 "
                "（可用库存 = 现有库存 − 安全库存 − 锁定数量）"
            ),
        }

    async def _wip_demand(self, product_id: int) -> Decimal:
        stmt = select(func.coalesce(func.sum(WorkOrder.plan_qty), 0)).where(
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.is_deleted == 0,
            WorkOrder.product_id == product_id,
            WorkOrder.status.in_(WO_OPEN_STATUSES),
        )
        return dec((await self.session.execute(stmt)).scalar() or 0)

    async def _arranged_qty(self, order_id: int, product_id: int,
                            line_id: int | None = None) -> Decimal:
        """该销售订单行已安排且未完工的工单计划量合计。

        优先按销售明细行归集：同一订单出现「同产品多行」（不同交期/价格）时，
        按产品归集会把第二行当成已安排而漏投产。历史工单没有 ``sales_line_id``，
        此时退化为按产品归集。
        """
        stmt = select(func.coalesce(func.sum(WorkOrder.plan_qty), 0)).where(
            WorkOrder.tenant_id == self.tenant_id,
            WorkOrder.is_deleted == 0,
            WorkOrder.sales_order_id == order_id,
            WorkOrder.status.in_(WO_OPEN_STATUSES),
        )
        if line_id:
            stmt = stmt.where(WorkOrder.sales_line_id == line_id)
        else:
            stmt = stmt.where(WorkOrder.product_id == product_id)
        return q4(dec((await self.session.execute(stmt)).scalar() or 0))

    async def _on_way(self, product_id: int) -> Decimal:
        """在途数量：未入库的采购订单行数量合计（无采购数据时返回 0）。"""
        try:
            from app.models.purchase import PurchaseOrder, PurchaseOrderLine

            stmt = (
                select(
                    func.coalesce(
                        func.sum(PurchaseOrderLine.qty - PurchaseOrderLine.received_qty), 0
                    )
                )
                .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
                .where(
                    PurchaseOrder.tenant_id == self.tenant_id,
                    PurchaseOrder.is_deleted == 0,
                    PurchaseOrderLine.is_deleted == 0,
                    PurchaseOrder.status.in_(("AUDITED", "PARTIALLY_EXECUTED")),
                    PurchaseOrderLine.product_id == product_id,
                )
            )
            return dec((await self.session.execute(stmt)).scalar() or 0)
        except Exception:  # pragma: no cover - 采购域缺表时降级为 0
            return ZERO

    # ------------------------------------------------------------------ 安排生产
    @transactional
    async def arrange(self, so_line_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        line = await self.lines.require(so_line_id, message="销售订单行不存在")
        order = await self.orders.require(line.order_id, message="销售订单不存在")
        if order.status not in TRACK_STATUSES:
            raise AppError(ErrorCode.INVALID_STATE, "只有已审核的销售订单可以安排生产")
        remain = q4(dec(line.qty) - dec(line.shipped_qty))
        # 已安排的未完工工单数量：再次下推时必须扣掉，避免重复投产
        arranged = await self._arranged_qty(order.id, int(line.product_id),
                                           line.id)
        available = q4(remain - arranged)
        if available <= 0:
            raise AppError(
                ErrorCode.VALIDATION,
                "该明细已全部安排生产",
                detail={"soLineId": line.id, "remainQty": float(remain),
                        "arrangedQty": float(arranged)},
            )
        qty = q4(get(payload, "qty") or available)
        if qty <= 0:
            raise AppError(ErrorCode.QTY_RULE, "安排生产数量必须大于 0")
        if qty > available:
            qty = available
        delivery = line.delivery_date or order.delivery_date
        plan_end = get(payload, "planEndAt")
        product = await self.products.require(line.product_id, message="产品不存在")
        wo_payload = {
            "productId": product.id,
            "planQty": float(qty),
            "customerId": order.customer_id,
            "salesOrderId": order.id,
            "salesLineId": line.id,
            "source": "SALES",
            "priority": "HIGH" if delivery and (delivery - dt.date.today()).days <= 3 else "NORMAL",
            "planEndAt": plan_end or (f"{delivery.isoformat()} 18:00:00" if delivery else None),
            "remark": f"销售订单 {order.so_no} 履约安排",
        }
        detail = await self.work_orders.create(wo_payload)
        return {
            "created": 1,
            "skipped": 0,
            "workOrderId": detail.get("id"),
            "woNo": detail.get("woNo"),
            "soLineId": line.id,
        }

    @transactional
    async def arrange_batch(self, payload: Mapping[str, Any] | None = None) -> dict:
        ids = as_id_list(get(payload, "soLineIds") or get(payload, "ids"))
        if not ids:
            raise AppError(ErrorCode.VALIDATION, "请选择需要安排生产的销售明细")
        created, skipped = 0, []
        for so_line_id in ids:
            try:
                await self.arrange(so_line_id, {"qty": _qty_of(payload, so_line_id)})
            except AppError as exc:
                skipped.append({"soLineId": so_line_id, "reason": exc.message})
            else:
                created += 1
        return {"created": created, "skipped": len(skipped), "skippedDetail": skipped}

    async def kitting(self, so_line_id: int) -> dict:
        line = await self.lines.require(so_line_id, message="销售订单行不存在")
        remain = q4(dec(line.qty) - dec(line.shipped_qty))
        result = await self._kitting(line.product_id, remain)
        return {"soLineId": line.id, "demandQty": float(remain), **result}


def _qty_of(payload: Mapping[str, Any] | None, so_line_id: int) -> float | None:
    """批量安排时可按行指定数量：``qtys = {"12": 30}``。"""
    if not payload:
        return None
    qtys = get(payload, "qtys")
    if isinstance(qtys, Mapping):
        value = qtys.get(str(so_line_id)) or qtys.get(so_line_id)
        return float(value) if value not in (None, "") else None
    return None


__all__ = ["SalesFulfillmentService"]
