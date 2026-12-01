"""报价链取价与成本测算（SM-006 / SM-007 / SM-011 / SM-014 / AI-023）。

本模块只做**纯计算 + 取数**，不落库、不事务：调用方（``quotation_service``）决定
是否把结果写进 ``quotation_line`` / ``quotation_cost_line`` / ``quotation_price_ref``。
这样「重算」可以反复调用而无需担心脏写，也让 AI 解释层能拿到同一份依据快照。

四条主链路：

1. **取价** ``resolve_price``：客户专属价目表 → 通用价目表 → 日期区间 → 数量阶梯
   → ``price × (1 - discount)``。命中哪一行全部回传，便于前端展示取价依据。
2. **历史价** ``history_prices``：最近 N 条成交价/报价（销售订单 + 已生效报价），
   并给出相似度（同客户同产品 = 1.0）。仅作为**参考**，不参与自动取价。
3. **成本** ``estimate_cost``：BOM 递归展开（层数上限防环）→ 材料单价三级回退
   （最近采购价 → 库存移动加权平均 → 标准成本）→ 工序工时人工 → 外协历史价
   → 包装 → 制造费用。人工费率优先取 ``PriceConfig``，否则回退
   ``settings.labor_rate_per_hour``。
4. **交期** ``lead_days``：材料最长采购周期（缺料才计）+ 工序总工时折算天数。

口径约定（与 ``docs/00`` §七一致）：
- 数量 4 位、单价 4 位、金额 2 位、成本单价 6 位，一律 ROUND_HALF_UP；
- 毛利率恒按售价口径 ``(price - cost) / price``（BR-39），入参为 **百分比**，
  ``0.25`` 表示 25%；
- 所有 Decimal 出参转字符串，避免 JSON 精度丢失。
"""

from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import func, select

from app.core.config import settings
from app.models.master import PriceConfig, PriceList, PriceListLine, Process, Product
from app.models.purchase import PurchaseOrder, PurchaseOrderLine
from app.models.sales import SalesOrder, SalesOrderLine
from app.models.stock import StockBalance
from app.models.work_order import OutsourceOrder
from app.repositories.master_repo import (
    BomRepo,
    PriceConfigRepo,
    PriceListRepo,
    ProductRepo,
    RouteRepo,
)
from app.repositories.trade_repo import SalesOrderLineRepo
from app.services.base import BaseService, ZERO, dec, get, q2, q4, q6

#: 默认采购周期（天）：材料缺货时按此估算交期（无供应商交期主数据）
DEFAULT_PURCHASE_DAYS = 7
#: 每天有效工时（小时），用于把标准工时折算成生产天数
HOURS_PER_DAY = 8.0
#: 视为「已成交」的报价状态，用于历史价取样
QUOTED_STATUSES = ("AUDITED", "PARTIALLY_EXECUTED", "CLOSED")
#: 视为「已成交」的销售订单状态（草稿/取消不算历史价）
ORDERED_STATUSES = ("PENDING_AUDIT", "AUDITED", "PARTIALLY_EXECUTED", "CLOSED")


def margin_of(price: Any, cost: Any) -> Decimal:
    """毛利率（售价口径）：``(price - cost) / price``，price 为 0 时返回 0。"""
    p, c = dec(price), dec(cost)
    if p <= 0:
        return ZERO
    return q4((p - c) / p)


def floor_price(cost: Any, min_margin: Any) -> Decimal:
    """保底价：``cost / (1 - min_margin)``；毛利率 >= 1 时无解，返回 0。"""
    rate = dec(min_margin)
    if rate >= 1:
        return ZERO
    return q2(dec(cost) / (1 - rate))


class PricingService(BaseService):
    """取价 / 历史价 / 成本测算 / 交期推算。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.products = ProductRepo(session)
        self.boms = BomRepo(session)
        self.routes = RouteRepo(session)
        self.price_lists = PriceListRepo(session)
        self.price_configs = PriceConfigRepo(session)
        self.so_lines = SalesOrderLineRepo(session)

    # ================================================================== 取价
    async def resolve_price(
        self,
        *,
        product_id: int,
        customer_id: int | None = None,
        qty: Any = 1,
        on_date: dt.date | None = None,
        price_list_id: int | None = None,
        currency: str | None = None,
    ) -> dict[str, Any]:
        """按价目表取价（SM-006）。

        优先级：显式指定价目表 > 客户专属 > 通用（``partner_id`` 为空）。
        同一层内再按「生效起始日倒序 + id 倒序」取最新，避免同一天两张表打架。
        明细行取 ``min_qty <= qty`` 中阶梯最高的一行。
        """
        on_date = on_date or dt.date.today()
        need_qty = q4(qty)
        lists = await self._candidate_price_lists(customer_id, on_date, price_list_id, currency)
        for price_list, scope in lists:
            line = await self._match_price_line(price_list.id, product_id, need_qty)
            if line is None:
                continue
            price = q4(dec(line.price) * (1 - dec(line.discount)))
            return {
                "productId": product_id,
                "qty": str(need_qty),
                "price": str(price),
                "listPrice": str(q4(line.price)),
                "discount": str(q4(line.discount)),
                "minQty": str(q4(line.min_qty)),
                "source": "PRICE_LIST",
                "scope": scope,
                "priceListId": price_list.id,
                "priceListCode": price_list.code,
                "priceListName": price_list.name,
                "priceListLineId": line.id,
                "effectiveFrom": price_list.effective_from,
                "effectiveTo": price_list.effective_to,
                "currency": price_list.currency or "CNY",
            }
        # 未命中价目表：回退最近一次成交价（仅提示，不算协议价）
        history = await self.history_prices(product_id, customer_id=customer_id, limit=1)
        if history:
            latest = history[0]
            return {
                "productId": product_id,
                "qty": str(need_qty),
                "price": latest["price"],
                "listPrice": latest["price"],
                "discount": "0",
                "minQty": "0",
                "source": "HISTORY",
                "scope": "HISTORY",
                "priceListId": None,
                "priceListLineId": None,
                "refNo": latest["refNo"],
                "refDate": latest["refDate"],
                "currency": currency or "CNY",
            }
        return {
            "productId": product_id,
            "qty": str(need_qty),
            "price": "0",
            "listPrice": "0",
            "discount": "0",
            "minQty": "0",
            "source": "NONE",
            "scope": "NONE",
            "priceListId": None,
            "priceListLineId": None,
            "currency": currency or "CNY",
        }

    async def _candidate_price_lists(
        self,
        customer_id: int | None,
        on_date: dt.date,
        price_list_id: int | None,
        currency: str | None,
    ) -> list[tuple[PriceList, str]]:
        """候选价目表（已按优先级排序）：``[(价目表, 命中范围)]``。"""
        if price_list_id:
            row = await self.price_lists.get_by_id(int(price_list_id))
            return [(row, "EXPLICIT")] if row is not None else []
        stmt = self.price_lists.query().where(
            PriceList.type == "SALES",
            PriceList.status == "ACTIVE",
        )
        if customer_id:
            stmt = stmt.where(
                (PriceList.partner_id == int(customer_id)) | (PriceList.partner_id.is_(None))
            )
        else:
            stmt = stmt.where(PriceList.partner_id.is_(None))
        if currency:
            stmt = stmt.where(PriceList.currency == currency)
        stmt = stmt.order_by(
            PriceList.partner_id.is_(None).asc(),
            PriceList.effective_from.desc(),
            PriceList.id.desc(),
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        out: list[tuple[PriceList, str]] = []
        day = on_date.isoformat()
        for row in rows:
            if row.effective_from and row.effective_from > day:
                continue
            if row.effective_to and row.effective_to < day:
                continue
            scope = "CUSTOMER" if row.partner_id else "GENERIC"
            out.append((row, scope))
        return out

    async def _match_price_line(
        self, price_list_id: int, product_id: int, qty: Decimal
    ) -> PriceListLine | None:
        stmt = (
            select(PriceListLine)
            .where(
                PriceListLine.tenant_id == self.tenant_id,
                PriceListLine.price_list_id == price_list_id,
                PriceListLine.product_id == product_id,
                PriceListLine.is_deleted == 0,
                PriceListLine.min_qty <= qty,
            )
            .order_by(PriceListLine.min_qty.desc(), PriceListLine.id.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()

    # ================================================================== 历史价
    async def history_prices(
        self,
        product_id: int,
        *,
        customer_id: int | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """最近成交价（销售订单）与已生效报价，按日期倒序合并。"""
        from app.models.quotation import Quotation, QuotationLine

        rows: list[dict[str, Any]] = []

        stmt = (
            select(SalesOrderLine, SalesOrder)
            .join(SalesOrder, SalesOrder.id == SalesOrderLine.order_id)
            .where(
                SalesOrderLine.tenant_id == self.tenant_id,
                SalesOrderLine.is_deleted == 0,
                SalesOrderLine.product_id == product_id,
                SalesOrder.is_deleted == 0,
                SalesOrder.status.in_(ORDERED_STATUSES),
            )
            .order_by(SalesOrder.order_date.desc().nullslast(), SalesOrder.id.desc())
            .limit(limit)
        )
        for line, order in (await self.session.execute(stmt)).all():
            rows.append(
                {
                    "refType": "SALES_ORDER",
                    "refId": order.id,
                    "refNo": order.so_no,
                    "refPrice": str(q4(line.price)),
                    "refQty": str(q4(line.qty)),
                    "refDate": order.order_date.isoformat() if order.order_date else None,
                    "customerId": order.customer_id,
                    "customerName": order.customer_name,
                }
            )

        stmt = (
            select(QuotationLine, Quotation)
            .join(Quotation, Quotation.id == QuotationLine.quote_id)
            .where(
                QuotationLine.tenant_id == self.tenant_id,
                QuotationLine.is_deleted == 0,
                QuotationLine.product_id == product_id,
                Quotation.is_deleted == 0,
                Quotation.status.in_(QUOTED_STATUSES),
            )
            .order_by(Quotation.valid_from.desc().nullslast(), Quotation.id.desc())
            .limit(limit)
        )
        for line, quote in (await self.session.execute(stmt)).all():
            rows.append(
                {
                    "refType": "QUOTATION",
                    "refId": quote.id,
                    "refNo": quote.quote_no,
                    "refPrice": str(q4(line.price)),
                    "refQty": str(q4(line.qty)),
                    "refDate": quote.valid_from.isoformat() if quote.valid_from else None,
                    "customerId": quote.customer_id,
                    "customerName": quote.customer_name,
                }
            )

        for row in rows:
            same_customer = bool(customer_id) and row.get("customerId") == customer_id
            row["similarity"] = "1.0000" if same_customer else ("0.6000" if not customer_id else "0.4000")
            row["price"] = row["refPrice"]
            row["refNo"] = row["refNo"]
        # 同客户优先、再按日期倒序
        rows.sort(
            key=lambda r: (dec(r["similarity"]), r.get("refDate") or ""), reverse=True
        )
        return rows[:limit]

    # ================================================================== 成本测算
    async def estimate_cost(
        self,
        *,
        product_id: int | None,
        qty: Any = 1,
        options: Mapping[str, Any] | None = None,
        price: Any | None = None,
    ) -> dict[str, Any]:
        """单行成本测算（SM-007 / SM-014）。

        ``options`` 可包含：
        - ``packRate`` / ``overheadRate``：覆盖配置里的包装/制造费用比例；
        - ``outsource``：``[{processId, qty, unitPrice}]``，``unitPrice`` 缺省按外协历史均价；
        - ``manualCost``：整行人工覆盖的总成本（不再拆分料工费）；
        - ``laborHours``：直接指定工时（小时），覆盖按工艺路线推算的工时。
        """
        options = dict(options or {})
        need_qty = q4(qty)
        items: list[dict[str, Any]] = []
        warnings: list[str] = []

        product = await self.products.get_by_id(int(product_id)) if product_id else None

        # ---- 1. 材料（BOM 递归展开）
        if product is not None:
            materials = await self._expand_bom(product, need_qty, depth=0, seen=set())
            items.extend(materials)
        elif not options.get("manualCost"):
            warnings.append("未选择物料且未填成本，成本按 0 计")

        material_total = q2(sum((dec(row["amount"]) for row in items), ZERO))

        # ---- 2. 人工（工艺路线标准工时 × 费率）
        labor_total = ZERO
        standard_minutes = ZERO
        if product is not None:
            labor_items, standard_minutes = await self._labor_rows(product, need_qty, options)
            items.extend(labor_items)
            labor_total = q2(sum((dec(row["amount"]) for row in labor_items), ZERO))

        # ---- 3. 外协（显式选项 → 历史均价）
        outsource_items = await self._outsource_rows(options, need_qty)
        items.extend(outsource_items)
        outsource_total = q2(sum((dec(row["amount"]) for row in outsource_items), ZERO))

        base_total = q2(material_total + labor_total + outsource_total)

        # ---- 4. 包装（默认按料工外的比例，可由选项覆盖）
        pack_rate = dec(options.get("packRate", settings.quote_pack_rate))
        pack_amount = q2(base_total * pack_rate)
        if pack_amount:
            items.append(
                {
                    "category": "PACK",
                    "itemCode": None,
                    "itemName": "包装费",
                    "spec": None,
                    "qty": str(need_qty),
                    "unit": product.unit_name if product is not None else None,
                    "unitCost": str(q6(pack_amount / need_qty)) if need_qty else "0",
                    "amount": str(pack_amount),
                    "source": "DEFAULT_RATE",
                    "isManual": 0,
                    "note": f"按料工外 {pack_rate * 100:.2f}% 计提",
                }
            )

        # ---- 5. 制造费用（同上，按比例分摊）
        overhead_rate = dec(options.get("overheadRate", settings.quote_overhead_rate))
        overhead_amount = q2(base_total * overhead_rate)
        if overhead_amount:
            items.append(
                {
                    "category": "OVERHEAD",
                    "itemCode": None,
                    "itemName": "制造费用",
                    "spec": None,
                    "qty": str(need_qty),
                    "unit": product.unit_name if product is not None else None,
                    "unitCost": str(q6(overhead_amount / need_qty)) if need_qty else "0",
                    "amount": str(overhead_amount),
                    "source": "DEFAULT_RATE",
                    "isManual": 0,
                    "note": f"按料工外 {overhead_rate * 100:.2f}% 分摊",
                }
            )

        total = q2(base_total + pack_amount + overhead_amount)

        # ---- 6. 人工整行覆盖（SM-014：允许手工填一个总成本）
        manual = options.get("manualCost")
        if manual not in (None, ""):
            total = q2(manual)
            if not items:
                items.append(
                    {
                        "category": "MANUAL",
                        "itemCode": None,
                        "itemName": "手工成本",
                        "spec": None,
                        "qty": str(need_qty),
                        "unit": None,
                        "unitCost": str(q6(dec(manual) / need_qty)) if need_qty else "0",
                        "amount": str(total),
                        "source": "MANUAL",
                        "isManual": 1,
                        "note": "人工填写",
                    }
                )
            else:
                diff = q2(total - sum((dec(r["amount"]) for r in items), ZERO))
                items.append(
                    {
                        "category": "MANUAL",
                        "itemCode": None,
                        "itemName": "手工调整",
                        "spec": None,
                        "qty": str(need_qty),
                        "unit": None,
                        "unitCost": "0",
                        "amount": str(diff),
                        "source": "MANUAL",
                        "isManual": 1,
                        "note": "把总成本手工改为目标值",
                    }
                )

        unit_cost = q6(total / need_qty) if need_qty > 0 else ZERO
        lead_days = await self._lead_days(product, need_qty, standard_minutes, items)

        result: dict[str, Any] = {
            "productId": product.id if product is not None else None,
            "productCode": product.code if product is not None else None,
            "productName": product.name if product is not None else None,
            "qty": str(need_qty),
            "items": items,
            "materialTotal": str(material_total),
            "laborTotal": str(labor_total),
            "outsourceTotal": str(outsource_total),
            "packTotal": str(pack_amount),
            "overheadTotal": str(overhead_amount),
            "total": str(total),
            "unitCost": str(unit_cost),
            "standardMinutes": str(q4(standard_minutes)),
            "leadDays": lead_days,
            "warnings": warnings,
            "config": {
                "laborRatePerHour": str(q2(settings.labor_rate_per_hour)),
                "overheadRate": str(q4(overhead_rate)),
                "packRate": str(q4(pack_rate)),
                "bomDepth": settings.quote_bom_depth,
            },
        }
        if price not in (None, ""):
            result["price"] = str(q4(price))
            result["grossMargin"] = str(margin_of(price, total))
        return result

    # ------------------------------------------------------------------ BOM 展开
    async def _expand_bom(
        self, product: Product, qty: Decimal, *, depth: int, seen: set[int]
    ) -> list[dict[str, Any]]:
        """递归展开 BOM，相同物料跨层级合并；``depth`` 超限即停止（防环）。"""
        if depth >= max(1, int(settings.quote_bom_depth)):
            return []
        if product.id in seen:  # 环形 BOM
            return []
        bom = await self.boms.default_for(product.id)
        if bom is None:
            return []
        seen = seen | {product.id}
        base_qty = dec(bom.base_qty) or Decimal("1")
        merged: dict[int, dict[str, Any]] = {}
        for line in await self.boms.lines(bom.id):
            material = await self.products.get_by_id(line.material_id)
            if material is None:
                continue
            # 按 1 个成品需要多少材料折算：qty / base_qty × 单耗 × (1 + 损耗率)
            factor = qty / base_qty
            need = q4(factor * dec(line.qty) * (Decimal("1") + dec(line.loss_rate)))
            if need <= 0:
                continue
            sub = await self._expand_bom(material, need, depth=depth + 1, seen=seen)
            if sub:
                for row in sub:
                    key = int(row["materialId"])
                    if key in merged:
                        cur = merged[key]
                        total_qty = q4(dec(cur["qty"]) + dec(row["qty"]))
                        cur["qty"] = str(total_qty)
                        cur["amount"] = str(q2(total_qty * dec(cur["unitCost"])))
                    else:
                        merged[key] = dict(row)
                continue
            unit_cost, source = await self._material_unit_cost(material)
            key = material.id
            if key in merged:
                cur = merged[key]
                total_qty = q4(dec(cur["qty"]) + need)
                cur["qty"] = str(total_qty)
                cur["amount"] = str(q2(total_qty * dec(cur["unitCost"])))
                continue
            merged[key] = {
                "category": "MATERIAL",
                "materialId": material.id,
                "itemCode": material.code,
                "itemName": material.name,
                "spec": material.spec,
                "qty": str(need),
                "unit": material.unit_name,
                "unitCost": str(q6(unit_cost)),
                "amount": str(q2(need * unit_cost)),
                "source": source,
                "isManual": 0,
                "note": "第 %d 层" % (depth + 1),
            }
        return list(merged.values())

    async def _material_unit_cost(self, material: Product) -> tuple[Decimal, str]:
        """材料单价三级回退：最近采购价 → 库存移动加权平均 → 标准成本。"""
        stmt = (
            select(PurchaseOrderLine.price)
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.order_id)
            .where(
                PurchaseOrderLine.tenant_id == self.tenant_id,
                PurchaseOrderLine.is_deleted == 0,
                PurchaseOrderLine.product_id == material.id,
                PurchaseOrder.status.notin_(("DRAFT", "CANCELLED")),
            )
            .order_by(
                PurchaseOrder.order_date.desc().nullslast(),
                PurchaseOrderLine.id.desc(),
            )
            .limit(1)
        )
        price = (await self.session.execute(stmt)).scalars().first()
        if price is not None and dec(price) > 0:
            return q6(price), "PURCHASE"

        avg = (
            await self.session.execute(
                select(func.max(StockBalance.avg_cost)).where(
                    StockBalance.tenant_id == self.tenant_id,
                    StockBalance.product_id == material.id,
                    StockBalance.qty > 0,
                )
            )
        ).scalar()
        if avg is not None and dec(avg) > 0:
            return q6(avg), "STOCK_AVG"

        standard = dec(getattr(material, "standard_cost", 0) or 0)
        return q6(standard), "STD_COST"

    # ------------------------------------------------------------------ 人工
    async def _labor_rows(
        self, product: Product, qty: Decimal, options: Mapping[str, Any]
    ) -> tuple[list[dict[str, Any]], Decimal]:
        """按工艺路线标准工时折算人工；返回 ``(明细行, 标准工时合计)``。"""
        route = await self.routes.default_for(product.id)
        if route is None:
            return [], ZERO
        hours_override = options.get("laborHours")
        rate_default = dec(settings.labor_rate_per_hour)
        rows: list[dict[str, Any]] = []
        total_minutes = ZERO
        for step in await self.routes.steps(route.id):
            minutes = dec(step.standard_minutes)
            total_minutes += minutes
            if hours_override not in (None, ""):
                continue
            if minutes <= 0:
                continue
            process = await self.session.get(Process, step.process_id)
            if process is not None and int(getattr(process, "tenant_id", 0) or 0) != int(self.tenant_id):
                process = None
            rate, source = await self._labor_rate(step.process_id, process, rate_default)
            if rate <= 0:
                continue
            # 计件工序（pricing_type = PIECE）单价即单件工资，不再乘工时
            if process is not None and (process.pricing_type or "PIECE").upper() == "PIECE":
                amount = q2(rate * qty)
                unit_cost = rate
                note = "计件单价"
            else:
                amount = q2(minutes * qty / Decimal("60") * rate)
                unit_cost = q6(amount / qty) if qty else ZERO
                note = f"{q4(minutes)} 分/件 × {q2(rate)} 元/时"
            rows.append(
                {
                    "category": "LABOR",
                    "materialId": None,
                    "itemCode": process.code if process is not None else None,
                    "itemName": process.name if process is not None else "工序人工",
                    "spec": None,
                    "qty": str(qty),
                    "unit": product.unit_name,
                    "unitCost": str(q6(unit_cost)),
                    "amount": str(amount),
                    "source": source,
                    "isManual": 0,
                    "note": note,
                }
            )
        if hours_override not in (None, ""):
            rate, source = rate_default, "CONFIG_RATE"
            amount = q2(dec(hours_override) * rate)
            rows.append(
                {
                    "category": "LABOR",
                    "materialId": None,
                    "itemCode": None,
                    "itemName": "人工（工时直填）",
                    "spec": None,
                    "qty": str(qty),
                    "unit": product.unit_name,
                    "unitCost": str(q6(amount / qty)) if qty else "0",
                    "amount": str(amount),
                    "source": source,
                    "isManual": 1,
                    "note": f"{q4(hours_override)} 小时 × {q2(rate)} 元/时",
                }
            )
        return rows, total_minutes

    async def _labor_rate(
        self, process_id: int, process: Process | None, default: Decimal
    ) -> tuple[Decimal, str]:
        """人工费率：``PriceConfig`` 命中优先，否则配置默认值。"""
        stmt = (
            self.price_configs.query()
            .where(
                PriceConfig.process_id == process_id,
                PriceConfig.status == "ACTIVE",
            )
            .order_by(PriceConfig.priority.desc(), PriceConfig.id.desc())
            .limit(1)
        )
        row = (await self.session.execute(stmt)).scalars().first()
        if row is not None and dec(row.unit_price) > 0:
            return dec(row.unit_price), "PRICE_CONFIG"
        return default, "CONFIG_RATE"

    # ------------------------------------------------------------------ 外协
    async def _outsource_rows(
        self, options: Mapping[str, Any], qty: Decimal
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for item in options.get("outsource") or []:
            if not isinstance(item, Mapping):
                continue
            process_id = get(item, "processId")
            need_qty = q4(get(item, "qty", qty) or qty)
            unit_price = get(item, "unitPrice")
            process = None
            if process_id:
                process = await self.session.get(Process, int(process_id))
                if process is not None and int(getattr(process, "tenant_id", 0) or 0) != int(self.tenant_id):
                    process = None
            if unit_price in (None, ""):
                unit_price, source = await self._outsource_history(process_id), "OUTSOURCE_HIS"
            else:
                source = "MANUAL"
            unit_price = dec(unit_price)
            rows.append(
                {
                    "category": "OUTSOURCE",
                    "materialId": None,
                    "itemCode": process.code if process is not None else None,
                    "itemName": (process.name if process is not None else None) or "外协加工",
                    "spec": None,
                    "qty": str(need_qty),
                    "unit": None,
                    "unitCost": str(q6(unit_price)),
                    "amount": str(q2(need_qty * unit_price)),
                    "source": source,
                    "isManual": 1 if source == "MANUAL" else 0,
                    "note": "外协历史均价" if source == "OUTSOURCE_HIS" else "手工填写",
                }
            )
        return rows

    async def _outsource_history(self, process_id: Any) -> Decimal:
        if not process_id:
            return ZERO
        avg = (
            await self.session.execute(
                select(func.avg(OutsourceOrder.unit_price)).where(
                    OutsourceOrder.tenant_id == self.tenant_id,
                    OutsourceOrder.is_deleted == 0,
                    OutsourceOrder.process_id == int(process_id),
                    OutsourceOrder.unit_price > 0,
                )
            )
        ).scalar()
        return q6(avg or 0)

    # ------------------------------------------------------------------ 交期
    async def _lead_days(
        self,
        product: Product | None,
        qty: Decimal,
        standard_minutes: Decimal,
        items: Sequence[Mapping[str, Any]],
    ) -> int:
        """交期 = 材料采购周期（仅缺料时计）+ 生产工时折算天数。"""
        produce_days = 0
        if standard_minutes > 0:
            hours = float(standard_minutes) * float(qty) / 60.0
            produce_days = max(1, math.ceil(hours / HOURS_PER_DAY))
        if product is None:
            return produce_days
        short = False
        for row in items:
            if row.get("category") != "MATERIAL" or not row.get("materialId"):
                continue
            on_hand = (
                await self.session.execute(
                    select(func.coalesce(func.sum(StockBalance.qty), 0)).where(
                        StockBalance.tenant_id == self.tenant_id,
                        StockBalance.product_id == int(row["materialId"]),
                    )
                )
            ).scalar()
            if dec(on_hand) < dec(row.get("qty")):
                short = True
                break
        return produce_days + (DEFAULT_PURCHASE_DAYS if short else 0)

    # ================================================================== 价格建议
    def advise_price(
        self,
        *,
        price: Any,
        cost: Any,
        min_margin: Any = 0,
        history: Iterable[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """价格建议（SM-014）：毛利率、保底价、参考上限、是否低于保底。

        - 保底价 = ``cost / (1 - min_margin)``；
        - 参考上限 = ``max(历史最高成交价, 当前报价)``；
        - ``belowFloor`` 为真时提交会被 ``quote_margin_block`` 拦截（默认只告警）。
        """
        p, c = q4(price), q2(cost)
        margin = margin_of(p, c)
        floor = floor_price(c, min_margin)
        hist = [dec(row.get("refPrice") or row.get("price") or 0) for row in (history or [])]
        hist_max = max(hist) if hist else ZERO
        hist_min = min(hist) if hist else ZERO
        hist_avg = q2(sum(hist, ZERO) / Decimal(len(hist))) if hist else ZERO
        ceiling = max(q4(hist_max), p)
        return {
            "price": str(p),
            "cost": str(c),
            "grossMargin": str(margin),
            "grossAmount": str(q2(p - c)),
            "minMarginRate": str(q4(min_margin)),
            "floorPrice": str(floor),
            "ceilingPrice": str(q4(ceiling)),
            "gapToFloor": str(q2(p - floor)),
            "belowFloor": bool(p > 0 and p < floor),
            "historyMax": str(q4(hist_max)),
            "historyMin": str(q4(hist_min)),
            "historyAvg": str(hist_avg),
            "historyCount": len(hist),
            "marginBlockEnabled": bool(settings.quote_margin_block),
        }


__all__ = ["PricingService", "margin_of", "floor_price"]
