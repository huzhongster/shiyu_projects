"""订单成本与毛利（FN-016~023）。

数据来源（全部为既有业务数据，不新增采集点）：

==================  =====================================================
成本类型            取数口径
==================  =====================================================
材料 ``MATERIAL``   ``stock_txn`` 中 ``biz_type`` 为 ``WO_ISSUE`` / ``WO_RETURN``
                    的流水（出库 ``unit_cost`` 用移动加权平均），
                    材料成本 = ``-(direction × amount)``，退料自动冲减
加工 ``LABOR``      ``work_report`` 的 ``wage_amount``（工时×费率 或 计件单价），
                    只统计 ``is_counted=1`` 且审批通过/未走审批的报工
外协 ``OUTSOURCE``  ``outsource_order`` 的 ``returned_qty × unit_price``（FN-018）
制造费用 ``OVERHEAD`` ``cost_overhead_rule`` 按「工时 / 产量 / 材料成本」三种基准
                    分摊到工单（FN-019）
报废 ``SCRAP``      ``scrap_order`` 已批准/已出库的 ``amount``（BR-83 报废损失
                    计入订单成本）
==================  =====================================================

毛利 = 收入 − 材料 − 加工 − 外协 − 分摊 − 报废；未完工订单按 BR-84 只给
「在制成本 + 预计毛利」，不做完工冻结。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Mapping, Sequence

from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.cost import CostCollect, CostOverheadRule, CostSnapshot
from app.models.quality import ScrapOrder
from app.models.stock import StockOrder, StockTxn
from app.models.work_order import OutsourceOrder, WorkOrder
from app.models.work_report import WorkReport
from app.repositories.cost_repo import (
    CostCollectRepo,
    CostOverheadRuleRepo,
    CostSnapshotRepo,
)
from app.repositories.production_repo import counted_report_clause
from app.repositories.trade_repo import SalesOrderRepo
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import ZERO, BaseService, dec, get, q2, q4, q6
from app.services.numbering import NumberService

COST_TYPES: dict[str, str] = {
    "MATERIAL": "材料成本",
    "LABOR": "加工成本",
    "OUTSOURCE": "外协成本",
    "OVERHEAD": "制造费用",
    "SCRAP": "报废损失",
}
PRICE_SOURCES: dict[str, str] = {
    "AVG_COST": "移动加权平均",
    "PIECE_RATE": "计件单价",
    "HOURLY_RATE": "工时费率",
    "OUTSOURCE_PRICE": "外协单价",
    "ALLOCATED": "费用分摊",
}
OVERHEAD_BASES: dict[str, str] = {
    "LABOR_HOURS": "按工时",
    "OUTPUT_QTY": "按产量",
    "MATERIAL_COST": "按材料成本",
}
FINISHED_WO_STATUSES = ("FINISHED", "RECEIVED")
CLOSED_WO_STATUSES = ("CANCELLED", "SPLIT", "MERGED")
SNAPSHOT_STATUS_LABELS = {"DRAFT": "在制预估", "FROZEN": "已冻结"}
#: 默认毛利率预警阈值（FN-022：毛利率 < 阈值即判定亏损订单）
DEFAULT_MARGIN_THRESHOLD = Decimal("0")


def _cost_label(cost_type: str) -> str:
    return COST_TYPES.get(cost_type, cost_type)


class CostService(BaseService):
    """订单成本归集、毛利分析与成本快照。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.collects = CostCollectRepo(session)
        self.snapshots = CostSnapshotRepo(session)
        self.rules = CostOverheadRuleRepo(session)
        self.orders = SalesOrderRepo(session)
        self.numbering = NumberService(session)

    # ------------------------------------------------------------------ 元数据
    def meta(self) -> dict:
        return {
            "costTypes": [{"value": k, "label": v} for k, v in COST_TYPES.items()],
            "priceSources": [{"value": k, "label": v} for k, v in PRICE_SOURCES.items()],
            "overheadBases": [{"value": k, "label": v} for k, v in OVERHEAD_BASES.items()],
            "snapshotStatuses": [
                {"value": k, "label": v} for k, v in SNAPSHOT_STATUS_LABELS.items()
            ],
            "defaultMarginThreshold": str(DEFAULT_MARGIN_THRESHOLD),
        }

    # ------------------------------------------------------------------ 取数
    async def _work_orders(self, so_id: int) -> list[WorkOrder]:
        stmt = (
            select(WorkOrder)
            .where(
                WorkOrder.tenant_id == self.tenant_id,
                WorkOrder.sales_order_id == so_id,
                WorkOrder.is_deleted == 0,
                WorkOrder.status.notin_(CLOSED_WO_STATUSES),
            )
            .order_by(WorkOrder.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def _material_rows(self, wo: WorkOrder) -> list[dict]:
        """材料成本：工单领料 − 退料（按物料汇总）。"""
        stmt = (
            select(
                StockTxn.product_id,
                func.coalesce(func.sum(StockTxn.direction * StockTxn.qty), 0).label("qty"),
                func.coalesce(func.sum(StockTxn.direction * StockTxn.amount), 0).label("amount"),
                func.count(StockTxn.id).label("cnt"),
            )
            .join(StockOrder, StockOrder.id == StockTxn.biz_id)
            .where(
                StockTxn.tenant_id == self.tenant_id,
                StockOrder.wo_id == wo.id,
                StockTxn.biz_type.in_(("WO_ISSUE", "WO_RETURN")),
            )
            .group_by(StockTxn.product_id)
        )
        rows = (await self.session.execute(stmt)).all()
        items: list[dict] = []
        for product_id, qty, amount, cnt in rows:
            # 出库 direction=-1 使 amount 为负、入库 direction=+1 为正 → 取反即消耗额
            cost = q2(-dec(amount))
            consume_qty = dec(qty) * -1
            if cost == ZERO and consume_qty == ZERO:
                continue
            items.append(
                {
                    "cost_type": "MATERIAL",
                    "ref_type": "STOCK_ORDER",
                    "ref_id": None,
                    "ref_no": f"领退料 {cnt} 笔",
                    "product_id": product_id,
                    "qty": q4(consume_qty),
                    "unit_cost": q6(cost / consume_qty) if consume_qty else ZERO,
                    "amount": cost,
                    "price_source": "AVG_COST",
                    "occur_date": None,
                }
            )
        return items

    async def _labor_rows(self, wo: WorkOrder) -> tuple[list[dict], Decimal, Decimal]:
        """加工成本：报工工资（按工序汇总），同时返回工时与产出量。"""
        stmt = (
            select(
                WorkReport.process_id,
                func.count(WorkReport.id).label("cnt"),
                func.coalesce(func.sum(WorkReport.good_qty), 0).label("good_qty"),
                func.coalesce(func.sum(WorkReport.duration_min), 0).label("minutes"),
                func.coalesce(func.sum(WorkReport.wage_amount), 0).label("wage"),
            )
            .where(
                WorkReport.tenant_id == self.tenant_id,
                WorkReport.wo_id == wo.id,
                WorkReport.is_deleted == 0,
                WorkReport.is_reverse == 0,
                counted_report_clause(),
            )
            .group_by(WorkReport.process_id)
        )
        rows = (await self.session.execute(stmt)).all()
        items: list[dict] = []
        minutes = ZERO
        good_qty = ZERO
        for process_id, cnt, qty, mins, wage in rows:
            amount = q2(wage)
            minutes += dec(mins)
            good_qty += dec(qty)
            if amount == ZERO:
                continue
            items.append(
                {
                    "cost_type": "LABOR",
                    "ref_type": "WORK_REPORT",
                    "ref_id": process_id,
                    "ref_no": f"报工 {cnt} 笔",
                    "product_id": wo.product_id,
                    "qty": q4(qty),
                    "unit_cost": q6(amount / dec(qty)) if dec(qty) else ZERO,
                    "amount": amount,
                    "price_source": "PIECE_RATE",
                    "occur_date": None,
                }
            )
        return items, minutes, good_qty

    async def _outsource_rows(self, wo: WorkOrder) -> list[dict]:
        """外协成本：回厂量 × 外协单价（FN-018）。"""
        stmt = select(OutsourceOrder).where(
            OutsourceOrder.tenant_id == self.tenant_id,
            OutsourceOrder.wo_id == wo.id,
            OutsourceOrder.is_deleted == 0,
            OutsourceOrder.status.notin_(("CANCELLED", "DRAFT")),
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        items: list[dict] = []
        for row in rows:
            qty = dec(row.returned_qty)
            price = dec(row.unit_price)
            if qty <= ZERO:
                continue
            amount = q2(qty * price)
            if amount == ZERO:
                continue
            items.append(
                {
                    "cost_type": "OUTSOURCE",
                    "ref_type": "OUTSOURCE_ORDER",
                    "ref_id": row.id,
                    "ref_no": row.os_no,
                    "product_id": wo.product_id,
                    "qty": q4(qty),
                    "unit_cost": price,
                    "amount": amount,
                    "price_source": "OUTSOURCE_PRICE",
                    "occur_date": row.returned_at.date() if row.returned_at else None,
                }
            )
        return items

    async def _scrap_rows(self, wo: WorkOrder) -> list[dict]:
        """报废损失：已批准/已出库的报废单金额（BR-83）。"""
        stmt = select(ScrapOrder).where(
            ScrapOrder.tenant_id == self.tenant_id,
            ScrapOrder.wo_id == wo.id,
            ScrapOrder.is_deleted == 0,
            ScrapOrder.status.in_(("APPROVED", "EXECUTED")),
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        items: list[dict] = []
        for row in rows:
            amount = q2(row.amount)
            if amount == ZERO:
                continue
            items.append(
                {
                    "cost_type": "SCRAP",
                    "ref_type": "SCRAP_ORDER",
                    "ref_id": row.id,
                    "ref_no": row.scrap_no,
                    "product_id": row.product_id or wo.product_id,
                    "qty": q4(row.qty),
                    "unit_cost": dec(row.unit_cost),
                    "amount": amount,
                    "price_source": "AVG_COST",
                    "occur_date": row.created_at.date() if row.created_at else None,
                }
            )
        return items

    async def _active_rules(self) -> list[CostOverheadRule]:
        rows = await self.rules.find_all(status="ACTIVE")
        return [row for row in rows if row]

    # ------------------------------------------------------------------ 计算
    async def _compute(self, so_id: int) -> dict:
        """只读计算：订单 → 工单 → 五类成本 → 毛利。"""
        order = await self.orders.get_by_id(so_id)
        if order is None:
            raise AppError(ErrorCode.NOT_FOUND, "销售订单不存在")
        work_orders = await self._work_orders(so_id)
        rules = await self._active_rules()
        buckets: list[dict] = []
        totals = {key: ZERO for key in COST_TYPES}
        material_total = ZERO
        hour_total = ZERO
        output_total = ZERO
        for wo in work_orders:
            material_rows = await self._material_rows(wo)
            labor_rows, minutes, good_qty = await self._labor_rows(wo)
            outsource_rows = await self._outsource_rows(wo)
            scrap_rows = await self._scrap_rows(wo)
            material = sum((item["amount"] for item in material_rows), ZERO)
            labor = sum((item["amount"] for item in labor_rows), ZERO)
            outsource = sum((item["amount"] for item in outsource_rows), ZERO)
            scrap = sum((item["amount"] for item in scrap_rows), ZERO)
            output = dec(wo.output_qty_total) or dec(wo.good_qty_total) or good_qty
            buckets.append(
                {
                    "woId": wo.id,
                    "woNo": wo.wo_no,
                    "productId": wo.product_id,
                    "productCode": wo.product_code,
                    "productName": wo.product_name,
                    "planQty": str(q4(wo.plan_qty)),
                    "outputQty": str(q4(output)),
                    "status": wo.status,
                    "isFinished": wo.status in FINISHED_WO_STATUSES,
                    "hours": q2(minutes / Decimal("60")),
                    "material": material,
                    "labor": labor,
                    "outsource": outsource,
                    "scrap": scrap,
                    "overhead": ZERO,
                    "items": material_rows + labor_rows + outsource_rows + scrap_rows,
                }
            )
            material_total += material
            hour_total += minutes / Decimal("60")
            output_total += output
        # 制造费用分摊（FN-019）
        overhead_total = ZERO
        allocation_detail: list[dict] = []
        for rule in rules:
            basis = str(rule.basis or "").upper()
            rate = dec(rule.rate)
            if rate == ZERO:
                continue
            if basis == "LABOR_HOURS":
                pool = q2(rate * hour_total)
                weights = [bucket["hours"] for bucket in buckets]
            elif basis == "OUTPUT_QTY":
                pool = q2(rate * output_total)
                weights = [dec(bucket["outputQty"]) for bucket in buckets]
            else:
                pool = q2(material_total * rate / Decimal("100"))
                weights = [bucket["material"] for bucket in buckets]
            if pool == ZERO:
                continue
            weight_total = sum((dec(item) for item in weights), ZERO)
            overhead_total += pool
            for index, bucket in enumerate(buckets):
                if weight_total > ZERO:
                    share = q2(pool * dec(weights[index]) / weight_total)
                else:  # 无权重时按工单数均摊
                    share = q2(pool / Decimal(len(buckets) or 1))
                if share == ZERO:
                    continue
                bucket["overhead"] += share
                bucket["items"].append(
                    {
                        "cost_type": "OVERHEAD",
                        "ref_type": "ALLOCATION",
                        "ref_id": rule.id,
                        "ref_no": rule.rule_no,
                        "product_id": bucket["productId"],
                        "qty": ZERO,
                        "unit_cost": ZERO,
                        "amount": share,
                        "price_source": "ALLOCATED",
                        "occur_date": None,
                    }
                )
            allocation_detail.append(
                {
                    "ruleId": rule.id,
                    "ruleNo": rule.rule_no,
                    "ruleName": rule.rule_name,
                    "basis": basis,
                    "basisLabel": OVERHEAD_BASES.get(basis, basis),
                    "rate": str(rate),
                    "pool": str(pool),
                }
            )
        for bucket in buckets:
            totals["MATERIAL"] += bucket["material"]
            totals["LABOR"] += bucket["labor"]
            totals["OUTSOURCE"] += bucket["outsource"]
            totals["OVERHEAD"] += bucket["overhead"]
            totals["SCRAP"] += bucket["scrap"]
            bucket["total"] = q2(
                bucket["material"]
                + bucket["labor"]
                + bucket["outsource"]
                + bucket["overhead"]
                + bucket["scrap"]
            )
            bucket["unitCost"] = (
                q4(dec(bucket["total"]) / dec(bucket["outputQty"]))
                if dec(bucket["outputQty"]) > ZERO
                else ZERO
            )
            bucket["material"] = str(q2(bucket["material"]))
            bucket["labor"] = str(q2(bucket["labor"]))
            bucket["outsource"] = str(q2(bucket["outsource"]))
            bucket["overhead"] = str(q2(bucket["overhead"]))
            bucket["scrap"] = str(q2(bucket["scrap"]))
            bucket["total"] = str(bucket["total"])
            bucket["unitCost"] = str(bucket["unitCost"])
            bucket["hours"] = str(bucket["hours"])
            bucket["items"] = [
                {
                    "costType": item["cost_type"],
                    "costTypeLabel": _cost_label(item["cost_type"]),
                    "refType": item.get("ref_type"),
                    "refId": item.get("ref_id"),
                    "refNo": item.get("ref_no"),
                    "productId": item.get("product_id"),
                    "qty": str(q4(dec(item.get("qty") or 0))),
                    "unitCost": str(q6(dec(item.get("unit_cost") or 0))),
                    "amount": str(q2(dec(item.get("amount") or 0))),
                    "priceSource": item.get("price_source"),
                    "priceSourceLabel": PRICE_SOURCES.get(item.get("price_source") or "", ""),
                    "occurDate": (
                        item["occur_date"].isoformat()
                        if isinstance(item.get("occur_date"), dt.date)
                        else item.get("occur_date")
                    ),
                }
                for item in bucket["items"]
            ]
        revenue = q2(order.total_amount)
        cost_total = q2(sum(totals.values(), ZERO))
        gross_profit = q2(revenue - cost_total)
        gross_margin = q2(gross_profit / revenue * Decimal("100")) if revenue > ZERO else ZERO
        finished = bool(buckets) and all(bucket["isFinished"] for bucket in buckets)
        return {
            "soId": order.id,
            "soNo": order.so_no,
            "customerId": order.customer_id,
            "customerName": order.customer_name,
            "orderDate": order.order_date.isoformat() if order.order_date else None,
            "status": order.status,
            "revenue": str(revenue),
            "materialCost": str(q2(totals["MATERIAL"])),
            "laborCost": str(q2(totals["LABOR"])),
            "outsourceCost": str(q2(totals["OUTSOURCE"])),
            "overheadCost": str(q2(totals["OVERHEAD"])),
            "scrapCost": str(q2(totals["SCRAP"])),
            "totalCost": str(cost_total),
            "grossProfit": str(gross_profit),
            "grossMargin": str(gross_margin),
            "isFinished": finished,
            "stage": "FINISHED" if finished else "WIP",
            "stageLabel": "已完工" if finished else "在制（预估）",
            "workOrderCount": len(buckets),
            "hours": str(q2(hour_total)),
            "outputQty": str(q4(output_total)),
            "costBreakdown": [
                {"type": key, "label": label, "amount": str(q2(totals[key]))}
                for key, label in COST_TYPES.items()
            ],
            "overheadRules": allocation_detail,
            "workOrders": buckets,
            "_raw": {
                "order": order,
                "workOrders": work_orders,
                "totals": totals,
                "revenue": revenue,
                "costTotal": cost_total,
                "grossProfit": gross_profit,
                "grossMargin": gross_margin,
                "finished": finished,
            },
        }

    @staticmethod
    def _public(payload: dict) -> dict:
        return {key: value for key, value in payload.items() if not key.startswith("_")}

    async def order_cost(self, so_id: int) -> dict:
        return self._public(await self._compute(so_id))

    # ------------------------------------------------------------------ 归集落库
    @transactional
    async def collect(self, so_id: int) -> dict:
        """重算并覆盖写 ``cost_collect``（幂等，可反复调用）。"""
        snapshot = await self._compute(so_id)
        await self._persist(snapshot)
        return self._public(snapshot)

    async def _persist(self, computed: dict) -> None:
        raw = computed["_raw"]
        order = raw["order"]
        for wo in raw["workOrders"]:
            for old in await self.collects.for_work_order(wo.id):
                await self.collects.soft_delete(old)
        for bucket in computed["workOrders"]:
            for item in bucket["items"]:
                occur = item.get("occurDate")
                if isinstance(occur, str):
                    occur = dt.date.fromisoformat(occur[:10])
                self.collects.new(
                    wo_id=bucket["woId"],
                    wo_no=bucket["woNo"],
                    so_id=order.id,
                    so_no=order.so_no,
                    product_id=item.get("productId"),
                    product_code=bucket.get("productCode"),
                    product_name=bucket.get("productName"),
                    cost_type=item["costType"],
                    ref_type=item.get("refType"),
                    ref_id=item.get("refId"),
                    ref_no=item.get("refNo"),
                    occur_date=occur or dt.date.today(),
                    qty=dec(item.get("qty")),
                    unit_cost=dec(item.get("unitCost")),
                    amount=dec(item.get("amount")),
                    price_source=item.get("priceSource"),
                )
        await self.session.flush()

    async def collect_page(self, params: Mapping[str, Any]) -> dict:
        """成本归集明细（按行分页），供 FN-023 下钻使用。"""
        result = await self.collects.paginate(params, scope=self.data_scope())
        items = serialize_list(result.items)
        for item in items:
            item["costTypeLabel"] = _cost_label(item.get("costType") or "")
            item["priceSourceLabel"] = PRICE_SOURCES.get(item.get("priceSource") or "", "")
        return page_payload(items, result.total, result.page, result.page_size)

    # ------------------------------------------------------------------ 订单毛利列表
    async def page(self, params: Mapping[str, Any]) -> dict:
        """订单毛利列表（RPT-15 / FN-020 / FN-022）。"""
        result = await self.orders.paginate(params, scope=self.data_scope())
        threshold = dec(get(params, "marginThreshold") or DEFAULT_MARGIN_THRESHOLD)
        only_loss = str(get(params, "onlyLoss") or "").lower() in ("1", "true", "yes")
        rows: list[dict] = []
        for order in result.items:
            computed = self._public(await self._compute(order.id))
            computed["isLoss"] = dec(computed["grossMargin"]) < threshold
            computed["workOrders"] = []
            if only_loss and not computed["isLoss"]:
                continue
            rows.append(computed)
        total_revenue = sum((dec(row["revenue"]) for row in rows), ZERO)
        total_cost = sum((dec(row["totalCost"]) for row in rows), ZERO)
        summary = {
            "count": len(rows),
            "revenue": str(q2(total_revenue)),
            "totalCost": str(q2(total_cost)),
            "grossProfit": str(q2(total_revenue - total_cost)),
            "grossMargin": (
                str(q2((total_revenue - total_cost) / total_revenue * Decimal("100")))
                if total_revenue > ZERO
                else "0"
            ),
            "lossCount": len([row for row in rows if row["isLoss"]]),
            "marginThreshold": str(threshold),
        }
        payload = page_payload(rows, result.total, result.page, result.page_size)
        payload["summary"] = summary
        return payload

    async def loss_orders(self, params: Mapping[str, Any]) -> dict:
        """亏损订单识别（FN-022）。"""
        query = dict(params)
        query["onlyLoss"] = 1
        return await self.page(query)

    # ------------------------------------------------------------------ 下钻
    async def drill(self, so_id: int) -> dict:
        """成本明细下钻：订单 → 工单 → 领料 / 报工 / 外协 / 报废（FN-023）。"""
        computed = await self._compute(so_id)
        wo_ids = [bucket["woId"] for bucket in computed["workOrders"]]
        issues: list[dict] = []
        reports: list[dict] = []
        if wo_ids:
            issue_stmt = (
                select(StockTxn, StockOrder)
                .join(StockOrder, StockOrder.id == StockTxn.biz_id)
                .where(
                    StockTxn.tenant_id == self.tenant_id,
                    StockOrder.wo_id.in_(wo_ids),
                    StockTxn.biz_type.in_(("WO_ISSUE", "WO_RETURN")),
                )
                .order_by(StockTxn.id.asc())
            )
            for txn, stock_order in (await self.session.execute(issue_stmt)).all():
                issues.append(
                    {
                        "txnId": txn.id,
                        "woId": stock_order.wo_id,
                        "orderNo": stock_order.order_no,
                        "bizType": txn.biz_type,
                        "bizTypeLabel": "领料" if txn.biz_type == "WO_ISSUE" else "退料",
                        "productId": txn.product_id,
                        "qty": str(q4(txn.qty)),
                        "unitCost": str(q4(txn.unit_cost)),
                        "amount": str(q2(-dec(txn.direction) * dec(txn.amount))),
                        "occurAt": txn.created_at.isoformat() if txn.created_at else None,
                    }
                )
            report_stmt = (
                select(WorkReport)
                .where(
                    WorkReport.tenant_id == self.tenant_id,
                    WorkReport.wo_id.in_(wo_ids),
                    WorkReport.is_deleted == 0,
                    WorkReport.is_reverse == 0,
                    counted_report_clause(),
                )
                .order_by(WorkReport.id.asc())
            )
            for row in (await self.session.execute(report_stmt)).scalars().all():
                reports.append(
                    {
                        "reportId": row.id,
                        "reportNo": row.report_no,
                        "woId": row.wo_id,
                        "processId": row.process_id,
                        "reporterName": row.reporter_name,
                        "goodQty": str(q4(row.good_qty)),
                        "durationMin": str(q2(row.duration_min)),
                        "wageAmount": str(q2(row.wage_amount)),
                        "reportDate": row.report_date.isoformat() if row.report_date else None,
                    }
                )
        return {
            "order": {key: computed[key] for key in (
                "soId", "soNo", "customerName", "revenue", "totalCost",
                "grossProfit", "grossMargin", "stage", "stageLabel",
            )},
            "workOrders": computed["workOrders"],
            "materials": issues,
            "reports": reports,
            "costBreakdown": computed["costBreakdown"],
            "hours": computed["hours"],
            "outputQty": computed["outputQty"],
        }

    # ------------------------------------------------------------------ 快照
    @transactional
    async def snapshot(self, so_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """冻结成本快照（FN-021）：完工后固化，后续业务变动不再影响历史毛利。"""
        payload = payload or {}
        computed = await self._compute(so_id)
        await self._persist(computed)
        force = str(get(payload, "force") or "").lower() in ("1", "true", "yes")
        finished = computed["isFinished"]
        status = "FROZEN" if (finished or force) else "DRAFT"
        threshold = dec(get(payload, "marginThreshold") or DEFAULT_MARGIN_THRESHOLD)
        raw = computed["_raw"]
        order = raw["order"]
        row = self.snapshots.new(
            snapshot_no=await self.numbering.generate("cost_snapshot"),
            so_id=order.id,
            so_no=order.so_no,
            customer_id=order.customer_id,
            customer_name=order.customer_name,
            revenue=raw["revenue"],
            material_cost=dec(computed["materialCost"]),
            labor_cost=dec(computed["laborCost"]),
            outsource_cost=dec(computed["outsourceCost"]),
            overhead_cost=dec(computed["overheadCost"]),
            scrap_cost=dec(computed["scrapCost"]),
            total_cost=raw["costTotal"],
            gross_profit=raw["grossProfit"],
            gross_margin=raw["grossMargin"],
            is_loss=1 if raw["grossMargin"] < threshold else 0,
            margin_threshold=threshold,
            status=status,
            frozen_at=dt.datetime.now() if status == "FROZEN" else None,
            work_order_count=len(raw["workOrders"]),
            detail={
                "workOrders": computed["workOrders"],
                "costBreakdown": computed["costBreakdown"],
                "overheadRules": computed["overheadRules"],
                "hours": computed["hours"],
                "outputQty": computed["outputQty"],
            },
            note=get(payload, "note"),
        )
        await self.session.flush()
        return await self.snapshot_detail(row.id)

    async def snapshot_detail(self, snapshot_id: int) -> dict:
        row = await self.snapshots.require(snapshot_id, message="成本快照不存在")
        data = serialize_row(row)
        data["statusLabel"] = SNAPSHOT_STATUS_LABELS.get(row.status or "", row.status)
        return data

    async def snapshot_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.snapshots.paginate(params, scope=self.data_scope())
        items = [self._decorate_snapshot(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    def _decorate_snapshot(self, row: CostSnapshot) -> dict:
        data = serialize_row(row)
        data["statusLabel"] = SNAPSHOT_STATUS_LABELS.get(row.status or "", row.status)
        return data

    # ------------------------------------------------------------------ 费用分摊规则
    async def rule_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.rules.paginate(params, scope=self.data_scope())
        items = [self._decorate_rule(row) for row in result.items]
        return page_payload(items, result.total, result.page, result.page_size)

    def _decorate_rule(self, row: CostOverheadRule) -> dict:
        data = serialize_row(row)
        data["basisLabel"] = OVERHEAD_BASES.get(row.basis or "", row.basis)
        return data

    @transactional
    async def save_rule(self, payload: Mapping[str, Any]) -> dict:
        rule_id = get(payload, "id")
        basis = str(get(payload, "basis") or "LABOR_HOURS").upper()
        if basis not in OVERHEAD_BASES:
            raise AppError(
                ErrorCode.VALIDATION,
                "分摊基准不合法",
                detail={"field": "basis", "allowed": list(OVERHEAD_BASES)},
            )
        rate = dec(get(payload, "rate"))
        if rate < ZERO:
            raise AppError(ErrorCode.QTY_RULE, "分摊费率不能为负")
        name = get(payload, "ruleName")
        if not name:
            raise AppError(
                ErrorCode.MISSING_PARAM,
                "请填写规则名称",
                detail={"field": "ruleName"},
                errors=[{"field": "ruleName", "message": "请填写规则名称"}],
            )
        if rule_id:
            row = await self.rules.require(int(rule_id), message="分摊规则不存在", for_update=True)
        else:
            row = self.rules.new(
                rule_no=await self.numbering.generate("cost_overhead"),
                status="ACTIVE",
            )
        row.rule_name = str(name)[:128]
        row.basis = basis
        row.rate = rate
        row.period = get(payload, "period")
        if (status := get(payload, "status")) is not None:
            row.status = str(status).upper()
        if (remark := get(payload, "remark")) is not None:
            row.remark = remark
        await self.session.flush()
        return self._decorate_rule(row)

    @transactional
    async def delete_rule(self, rule_id: int) -> dict:
        row = await self.rules.require(rule_id, message="分摊规则不存在")
        await self.rules.soft_delete(row)
        return {"success": True, "id": rule_id}


__all__ = [
    "COST_TYPES",
    "PRICE_SOURCES",
    "OVERHEAD_BASES",
    "DEFAULT_MARGIN_THRESHOLD",
    "CostService",
]
