"""报价链服务（SM-005~014）。

职责边界：
- **取价/成本** 全部委托 :class:`~app.services.pricing_service.PricingService`，
  本模块只负责把结果落到 ``quotation_line`` / ``quotation_cost_line`` /
  ``quotation_price_ref`` 三张表，并维护单据状态与版本链。
- **AI 解释** 委托 :mod:`app.services.ai_quote_service`，且必须可降级：
  AI 不可用时 ``explain`` 仍返回规则算出的依据，只是 ``degraded = true``。

状态流转复用 ``biz_doc`` 状态机：草稿 → 待审 → 已审 → 部分执行/已关闭；
超有效期走 ``EXPIRE`` → 已过期（终态）。转单成功后锁定，禁止再改（SM-013）。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import func, select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.quotation import Quotation, QuotationCostLine, QuotationLine, QuotationPriceRef
from app.models.master import Product
from app.repositories.master_repo import CustomerRepo, ProductRepo
from app.repositories.quotation_repo import (
    QuotationCostLineRepo,
    QuotationLineRepo,
    QuotationPriceRefRepo,
    QuotationRepo,
)
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService, ZERO, as_id_list, as_int, dec, get, q2, q4, q6, required
from app.services.numbering import NumberService
from app.services.pricing_service import PricingService, margin_of
from app.services.state_machines import transit
from app.services.uom import UnitConverter

STATUS_LABELS = {
    "DRAFT": "草稿",
    "PENDING_AUDIT": "待审核",
    "AUDITED": "已审核",
    "REJECTED": "已驳回",
    "PARTIALLY_EXECUTED": "部分转单",
    "CLOSED": "已关闭",
    "CANCELLED": "已取消",
    "EXPIRED": "已过期",
}

#: 允许修改明细的状态（转单/审核后一律锁定）
EDITABLE_STATUSES = ("DRAFT", "REJECTED")
#: 允许转正式订单的状态
CONVERTIBLE_STATUSES = ("AUDITED", "PARTIALLY_EXECUTED")


def status_label(status: str | None) -> str:
    return STATUS_LABELS.get(status or "", status or "")


class QuotationService(BaseService):
    """报价单：建单、取价、成本测算、审批、版本、转单。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.quotes = QuotationRepo(session)
        self.lines = QuotationLineRepo(session)
        self.costs = QuotationCostLineRepo(session)
        self.refs = QuotationPriceRefRepo(session)
        self.customers = CustomerRepo(session)
        self.products = ProductRepo(session)
        self.numbering = NumberService(session)
        self.uom = UnitConverter(session, self.tenant_id)
        self.pricing = PricingService(session)

    # ================================================================== 查询
    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.quotes.paginate(params)
        items = serialize_list(result.items)
        today = dt.date.today()
        for item in items:
            item["statusLabel"] = status_label(item.get("status"))
            item["expired"] = bool(
                item.get("validUntil") and str(item["validUntil"])[:10] < today.isoformat()
            )
        return page_payload(items, result.total, result.page, result.page_size)

    async def detail(self, quote_id: int) -> dict:
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        data = serialize_row(quote)
        data["statusLabel"] = status_label(quote.status)
        data["customFields"] = await self.read_custom_fields("quotation", quote.id)
        today = dt.date.today()
        data["expired"] = bool(quote.valid_until and quote.valid_until < today)
        amount = dec(quote.total_amount)
        rate = dec(quote.tax_rate)
        data["amountExTax"] = str(q2(amount / (1 + rate))) if rate > -1 else str(amount)
        data["taxAmount"] = str(q2(amount - dec(data["amountExTax"])))
        data["grossAmount"] = str(q2(amount - dec(quote.cost_total)))

        lines = serialize_list(await self.quotes.lines(quote.id))
        cost_rows = await self.quotes.cost_lines(quote.id)
        ref_rows = await self.quotes.price_refs(quote.id)
        for line in lines:
            line["costLines"] = serialize_list(
                [row for row in cost_rows if row.line_id == line["id"]]
            )
            line["priceRefs"] = serialize_list(
                [row for row in ref_rows if row.line_id == line["id"]]
            )
            line["marginAmount"] = str(q2(dec(line["amount"]) - dec(line["costAmount"])))
        data["lines"] = lines
        # 整单公共成本（line_id 为空）
        data["commonCosts"] = serialize_list([row for row in cost_rows if not row.line_id])
        data["priceRefs"] = serialize_list(ref_rows)
        data["advice"] = await self.price_advice(quote.id)
        return data

    async def stats(self, params: Mapping[str, Any] | None = None) -> dict:
        """报价 KPI：按状态计数 + 金额/毛利汇总 + 临期数量。"""
        params = dict(params or {})
        base = self.quotes.query()
        if get(params, "customerId"):
            base = base.where(Quotation.customer_id == as_int(get(params, "customerId"), "客户"))
        rows = list((await self.session.execute(base)).scalars().all())
        today = dt.date.today()
        warn_day = today + dt.timedelta(days=7)
        buckets: dict[str, dict[str, Any]] = {}
        amount_total = ZERO
        cost_total = ZERO
        expiring = 0
        for row in rows:
            bucket = buckets.setdefault(
                row.status, {"status": row.status, "statusLabel": status_label(row.status),
                             "count": 0, "amount": ZERO}
            )
            bucket["count"] += 1
            bucket["amount"] += dec(row.total_amount)
            if row.status in ("AUDITED", "PARTIALLY_EXECUTED"):
                amount_total += dec(row.total_amount)
                cost_total += dec(row.cost_total)
                if row.valid_until and today <= row.valid_until <= warn_day:
                    expiring += 1
        for bucket in buckets.values():
            bucket["statusLabel"] = status_label(bucket["status"])
            bucket["amount"] = str(q2(bucket["amount"]))
        margin = q4((amount_total - cost_total) / amount_total) if amount_total > 0 else ZERO
        return {
            "total": len(rows),
            "buckets": sorted(buckets.values(), key=lambda b: b["status"]),
            "quotedAmount": str(q2(amount_total)),
            "quotedCost": str(q2(cost_total)),
            "quotedMargin": str(margin),
            "expiringIn7Days": expiring,
            "expiredCount": sum(
                1 for row in rows
                if row.status != "EXPIRED" and row.valid_until and row.valid_until < today
                and row.status in ("AUDITED", "PARTIALLY_EXECUTED", "PENDING_AUDIT")
            ),
        }

    # ================================================================== 建单
    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        customer_id = get(payload, "customerId")
        customer = None
        if customer_id:
            customer = await self.customers.require(
                as_int(customer_id, "客户"), message="客户不存在"
            )
        lines = get(payload, "lines") or []
        if not lines:
            raise AppError(ErrorCode.RULE_VIOLATION, "报价单至少需要一行明细")

        today = dt.date.today()
        valid_days = get(payload, "validDays")
        valid_until = self._date(payload, "validUntil")
        if valid_until is None and valid_days not in (None, ""):
            valid_until = today + dt.timedelta(days=int(valid_days))
        if valid_until is None and settings.quote_valid_days > 0:
            valid_until = today + dt.timedelta(days=settings.quote_valid_days)

        quote = Quotation(
            tenant_id=self.tenant_id,
            quote_no=await self.numbering.generate("quotation"),
            inquiry_no=get(payload, "inquiryNo"),
            customer_id=customer.id if customer else None,
            customer_name=(customer.name if customer else get(payload, "customerName")),
            status="DRAFT",
            version_no=as_int(get(payload, "versionNo", 1) or 1, "版本号"),
            valid_from=self._date(payload, "validFrom") or today,
            valid_until=valid_until,
            currency=get(payload, "currency") or "CNY",
            tax_rate=self._tax_rate(get(payload, "taxRate", 0)),
            min_margin_rate=q4(get(payload, "minMarginRate", 0)),
            total_qty=ZERO,
            total_amount=ZERO,
            cost_total=ZERO,
            gross_margin=ZERO,
            applicant_id=self.user_id,
            applicant_name=get(payload, "applicantName"),
            note=get(payload, "note") or get(payload, "remark"),
            created_by=self.user_id,
        )
        self.session.add(quote)
        await self.session.flush()
        quote.version_group = quote.version_group or f"QG{quote.id:08d}"
        await self._write_lines(quote, lines)
        await self.write_custom_fields("quotation", quote.id, payload, enforce_required=True)
        await self.session.flush()
        return await self.detail(quote.id)

    @transactional
    async def update(self, quote_id: int, payload: Mapping[str, Any]) -> dict:
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        self._assert_editable(quote)
        if get(payload, "inquiryNo") is not None:
            quote.inquiry_no = get(payload, "inquiryNo")
        if get(payload, "customerId") is not None:
            customer = await self.customers.require(
                as_int(get(payload, "customerId"), "客户"), message="客户不存在"
            )
            quote.customer_id = customer.id
            quote.customer_name = customer.name
        for key, column in (("validFrom", "valid_from"), ("validUntil", "valid_until")):
            value = self._date(payload, key)
            if value is not None:
                setattr(quote, column, value)
        if get(payload, "validDays") not in (None, ""):
            quote.valid_until = dt.date.today() + dt.timedelta(days=int(get(payload, "validDays")))
        if get(payload, "currency") is not None:
            quote.currency = get(payload, "currency")
        if get(payload, "taxRate") is not None:
            quote.tax_rate = self._tax_rate(get(payload, "taxRate"))
        if get(payload, "minMarginRate") is not None:
            quote.min_margin_rate = q4(get(payload, "minMarginRate"))
        if get(payload, "note") is not None:
            quote.note = get(payload, "note")
        if get(payload, "lines") is not None:
            await self._clear_lines(quote)
            await self._write_lines(quote, get(payload, "lines") or [])
        else:
            await self._recalc_totals(quote)
        await self.write_custom_fields("quotation", quote.id, payload)
        await self.session.flush()
        return await self.detail(quote.id)

    @transactional
    async def delete(self, quote_id: int) -> dict:
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        if quote.status not in ("DRAFT", "REJECTED", "CANCELLED"):
            raise AppError(ErrorCode.INVALID_STATE, "当前状态不允许删除报价单")
        await self._clear_lines(quote)
        await self.quotes.soft_delete(quote)
        await self.clear_custom_fields("quotation", quote_id)
        return {"success": True, "id": quote_id}

    # ================================================================== 明细写入
    @staticmethod
    def _tax_rate(value: Any) -> Decimal:
        """税率统一存小数：前端传 13 视为 13%，传 0.13 视为同一含义。"""
        rate = q4(dec(value))
        if rate > 1:
            rate = q4(rate / 100)
        return rate

    def _assert_editable(self, quote: Quotation) -> None:
        if quote.locked_at is not None:
            raise AppError(ErrorCode.INVALID_STATE, "报价单已转单并锁定，不能修改")
        if quote.status not in EDITABLE_STATUSES:
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"{status_label(quote.status)}状态不允许修改，请先驳回或作废",
            )

    async def _clear_lines(self, quote: Quotation) -> None:
        for row in await self.quotes.cost_lines(quote.id):
            await self.costs.soft_delete(row)
        for row in await self.quotes.price_refs(quote.id):
            await self.refs.soft_delete(row)
        for row in await self.quotes.lines(quote.id):
            await self.lines.soft_delete(row)
        await self.session.flush()

    async def _write_lines(self, quote: Quotation, lines: Iterable[Mapping[str, Any]]) -> None:
        """整单明细重写：逐行取价 → 成本测算 → 落成本行与历史价快照。"""
        seq = 0
        for raw in lines:
            seq += 1
            product: Product | None = None
            product_id = get(raw, "productId")
            if product_id:
                product = await self.products.require(
                    as_int(product_id, "物料"), message="物料不存在"
                )
            if product is None and not (get(raw, "productName") or get(raw, "productCode")):
                raise AppError(
                    ErrorCode.VALIDATION,
                    "明细行必须选择物料或填写临时产品名称",
                    detail={"line": seq},
                )
            input_qty = q4(get(raw, "qty", 0))
            if input_qty <= 0:
                raise AppError(ErrorCode.QTY_RULE, "报价数量必须大于 0", detail={"line": seq})

            # 单位换算：qty 恒为主单位（BR-PLT-020）
            if product is not None:
                conv = await self.uom.snapshot(product, input_qty, get(raw, "unitId"))
                qty = conv["qty"]
                unit_id, unit_name = conv["unit_id"], conv["unit_name"]
            else:
                qty, unit_id, unit_name = input_qty, get(raw, "unitId"), get(raw, "unitName")

            price_list_id = price_list_line_id = None
            history: list[dict[str, Any]] = []
            if product is not None:
                history = await self.pricing.history_prices(
                    product.id, customer_id=quote.customer_id, limit=5
                )

            price = get(raw, "price")
            if price in (None, ""):
                resolved = await self.pricing.resolve_price(
                    product_id=product.id if product is not None else 0,
                    customer_id=quote.customer_id,
                    qty=qty,
                    on_date=quote.valid_from or dt.date.today(),
                    price_list_id=get(raw, "priceListId"),
                    currency=quote.currency,
                )
                price = resolved["price"]
                price_list_id = resolved.get("priceListId")
                price_list_line_id = resolved.get("priceListLineId")
            else:
                price = q4(price)
                if get(raw, "priceListId"):
                    price_list_id = as_int(get(raw, "priceListId"), "价目表")

            unit_price = q4(price)
            line = QuotationLine(
                tenant_id=self.tenant_id,
                quote_id=quote.id,
                seq=seq,
                product_id=product.id if product is not None else None,
                product_code=product.code if product is not None else get(raw, "productCode"),
                product_name=product.name if product is not None else get(raw, "productName"),
                spec=product.spec if product is not None else get(raw, "spec"),
                is_temp_product=0 if product is not None else 1,
                qty=qty,
                unit_id=unit_id,
                unit_name=unit_name,
                price=unit_price,
                amount=q2(qty * unit_price),
                cost_unit=ZERO,
                cost_amount=ZERO,
                gross_margin=margin_of(q2(qty * unit_price), 0),
                lead_days=get(raw, "leadDays"),
                delivery_date=self._date(raw, "deliveryDate"),
                process_options=get(raw, "processOptions"),
                price_list_id=price_list_id,
                price_list_line_id=price_list_line_id,
                remark=get(raw, "remark"),
            )
            self.session.add(line)
            await self.session.flush()

            cost = await self.pricing.estimate_cost(
                product_id=product.id if product is not None else None,
                qty=qty,
                options=get(raw, "costOptions") or {},
                price=unit_price,
            )
            line.cost_unit = q6(dec(cost["unitCost"]))
            line.cost_amount = q2(cost["total"])
            line.gross_margin = margin_of(line.amount, cost["total"])
            if line.lead_days in (None, ""):
                line.lead_days = cost["leadDays"]
            await self._write_cost_items(quote, line, cost["items"])
            await self._write_price_refs(quote, line, product, history)
        await self._recalc_totals(quote)

    async def _write_cost_items(
        self, quote: Quotation, line: QuotationLine, items: Sequence[Mapping[str, Any]]
    ) -> None:
        for item in items:
            self.session.add(
                QuotationCostLine(
                    tenant_id=self.tenant_id,
                    quote_id=quote.id,
                    line_id=line.id,
                    category=item.get("category") or "MATERIAL",
                    item_name=item.get("itemName"),
                    item_code=item.get("itemCode"),
                    spec=item.get("spec"),
                    qty=q4(item.get("qty")),
                    unit=item.get("unit"),
                    unit_cost=q6(item.get("unitCost")),
                    amount=q2(item.get("amount")),
                    source=item.get("source"),
                    is_manual=1 if item.get("isManual") else 0,
                    note=item.get("note"),
                )
            )
        await self.session.flush()

    async def _write_price_refs(
        self,
        quote: Quotation,
        line: QuotationLine,
        product: Product | None,
        history: Sequence[Mapping[str, Any]],
    ) -> None:
        if product is None:
            return
        for item in list(history)[:5]:
            self.session.add(
                QuotationPriceRef(
                    tenant_id=self.tenant_id,
                    quote_id=quote.id,
                    line_id=line.id,
                    product_id=product.id,
                    ref_type=item["refType"],
                    ref_id=item.get("refId"),
                    ref_no=item.get("refNo"),
                    ref_price=q4(item.get("refPrice")),
                    ref_qty=q4(item.get("refQty")),
                    ref_date=self._parse_day(item.get("refDate")),
                    customer_name=item.get("customerName"),
                    similarity=q4(item.get("similarity", 0)),
                )
            )
        await self.session.flush()

    async def _recalc_totals(self, quote: Quotation) -> None:
        total_qty = total_amount = cost_total = ZERO
        for line in await self.quotes.lines(quote.id):
            total_qty += dec(line.qty)
            total_amount += dec(line.amount)
            cost_total += dec(line.cost_amount)
            line.gross_margin = margin_of(line.amount, line.cost_amount)
        quote.total_qty = q4(total_qty)
        quote.total_amount = q2(total_amount)
        quote.cost_total = q2(cost_total)
        quote.gross_margin = margin_of(total_amount, cost_total)
        sources = {
            "PRICE_LIST" if line.price_list_id else "MANUAL"
            for line in await self.quotes.lines(quote.id)
        }
        quote.price_source = sources.pop() if len(sources) == 1 else "MIXED"
        await self.session.flush()

    # ================================================================== 试算（不落库）
    async def quote_preview(self, payload: Mapping[str, Any]) -> dict:
        """询价试算：输入物料+数量，返回取价、历史价、成本与建议价（不写库）。"""
        product_id = as_int(required(payload, "productId", "物料"), "物料")
        product = await self.products.require(product_id, message="物料不存在")
        qty = q4(get(payload, "qty", 1) or 1)
        customer_id = get(payload, "customerId")
        customer_id = as_int(customer_id, "客户") if customer_id else None
        price = get(payload, "price")

        resolved = await self.pricing.resolve_price(
            product_id=product.id,
            customer_id=customer_id,
            qty=qty,
            on_date=self._parse_day(get(payload, "onDate")) or dt.date.today(),
            price_list_id=get(payload, "priceListId"),
        )
        final_price = q4(price) if price not in (None, "") else dec(resolved["price"])
        history = await self.pricing.history_prices(
            product.id, customer_id=customer_id, limit=10
        )
        cost = await self.pricing.estimate_cost(
            product_id=product.id,
            qty=qty,
            options=get(payload, "costOptions") or {},
            price=final_price,
        )
        advice = self.pricing.advise_price(
            price=final_price,
            cost=cost["total"],
            min_margin=get(payload, "minMarginRate", 0) or 0,
            history=history,
        )
        return {
            "productId": product.id,
            "productCode": product.code,
            "productName": product.name,
            "spec": product.spec,
            "unitName": product.unit_name,
            "qty": str(qty),
            "resolve": resolved,
            "price": str(final_price),
            "history": history,
            "cost": cost,
            "advice": advice,
        }

    # ================================================================== 重算
    @transactional
    async def recalculate(self, quote_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """重算整单成本。``payload.lineIds`` 可只重算部分行；人工成本行不覆盖。"""
        payload = dict(payload or {})
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        if quote.locked_at is not None:
            raise AppError(ErrorCode.INVALID_STATE, "报价单已转单并锁定，不能重算")
        only = set(as_id_list(get(payload, "lineIds")))
        touched = 0
        for line in await self.quotes.lines(quote.id):
            if only and line.id not in only:
                continue
            existing = [row for row in await self.quotes.cost_lines(quote.id) if row.line_id == line.id]
            if any(row.is_manual for row in existing):
                # 人工覆盖的行：保留人工值，只刷新毛利
                manual_total = q2(sum((dec(row.amount) for row in existing), ZERO))
                line.cost_amount = manual_total
                line.cost_unit = q6(manual_total / dec(line.qty)) if dec(line.qty) else ZERO
                line.gross_margin = margin_of(line.amount, manual_total)
                touched += 1
                continue
            for row in existing:
                await self.costs.soft_delete(row)
            await self.session.flush()
            cost = await self.pricing.estimate_cost(
                product_id=line.product_id,
                qty=dec(line.qty),
                options=get(payload, "costOptions") or {},
                price=line.price,
            )
            line.cost_unit = q6(dec(cost["unitCost"]))
            line.cost_amount = q2(cost["total"])
            line.gross_margin = margin_of(line.amount, cost["total"])
            await self._write_cost_items(quote, line, cost["items"])
            touched += 1
        await self._recalc_totals(quote)
        await self.session.flush()
        data = await self.detail(quote.id)
        data["recalculated"] = touched
        return data

    # ================================================================== 价格建议
    async def price_advice(self, quote_id: int) -> dict:
        """整单价格建议：毛利率、保底价、与历史价比。"""
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        advice = self.pricing.advise_price(
            price=quote.total_amount,
            cost=quote.cost_total,
            min_margin=quote.min_margin_rate,
            history=[{"refPrice": str(quote.total_amount)}],
        )
        lines = []
        for line in await self.quotes.lines(quote.id):
            # 行级建议按「金额口径」计算：含税总额 vs 成本总额，避免单价×数量混算
            line_amount = dec(line.amount)
            line_advice = self.pricing.advise_price(
                price=line_amount,
                cost=line.cost_amount,
                min_margin=quote.min_margin_rate,
                history=[
                    {"refPrice": str(q2(dec(row.ref_price) * dec(line.qty)))}
                    for row in await self.quotes.price_refs(quote.id)
                    if row.line_id == line.id
                ],
            )
            line_advice.update({"lineId": line.id, "seq": line.seq,
                                "productName": line.product_name})
            lines.append(line_advice)
        advice["lines"] = lines
        advice["belowFloorLines"] = [row["lineId"] for row in lines if row["belowFloor"]]
        return advice

    # ================================================================== 状态流转
    @transactional
    async def submit(self, quote_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = dict(payload or {})
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        lines = await self.quotes.lines(quote.id)
        if not lines:
            raise AppError(ErrorCode.RULE_VIOLATION, "报价单没有明细，不能提交")
        advice = await self.price_advice(quote.id)
        if advice["belowFloor"] and settings.quote_margin_block and not get(payload, "force"):
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                "整单毛利率低于最低要求，需调整价格或申请强制提交",
                detail={
                    "grossMargin": advice["grossMargin"],
                    "minMarginRate": advice["minMarginRate"],
                    "floorPrice": advice["floorPrice"],
                    "lines": advice["belowFloorLines"],
                },
            )
        quote.status = transit("biz_doc", quote.status, "SUBMIT")
        await self.session.flush()
        data = await self.detail(quote.id)
        data["advice"] = advice
        return data

    @transactional
    async def audit(self, quote_id: int) -> dict:
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        if quote.status not in ("DRAFT", "PENDING_AUDIT"):
            raise AppError(ErrorCode.INVALID_STATE, "只有草稿或待审核的报价单可以审核")
        quote.status = transit("biz_doc", quote.status, "AUDIT")
        quote.audited_at = dt.datetime.now()
        quote.audited_by = self.user_id
        await self.session.flush()
        return await self.detail(quote.id)

    @transactional
    async def reject(self, quote_id: int, payload: Mapping[str, Any]) -> dict:
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        quote.status = transit("biz_doc", quote.status, "REJECT")
        quote.rejected_reason = (get(payload, "reason") or get(payload, "remark") or "")[:500] or None
        await self.session.flush()
        return await self.detail(quote.id)

    @transactional
    async def cancel(self, quote_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        payload = dict(payload or {})
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        if quote.converted_order_id:
            raise AppError(ErrorCode.INVALID_STATE, "报价单已转正式订单，不能取消")
        quote.status = transit("biz_doc", quote.status, "CANCEL")
        reason = get(payload, "reason") or get(payload, "remark")
        if reason:
            quote.note = f"{quote.note or ''}\n取消原因：{str(reason)[:200]}".strip()
        await self.session.flush()
        return await self.detail(quote.id)

    @transactional
    async def expire(self, quote_id: int) -> dict:
        """单张报价过期（SM-013）。"""
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        if quote.status in ("CLOSED", "CANCELLED", "EXPIRED"):
            raise AppError(ErrorCode.INVALID_STATE, f"{status_label(quote.status)}状态无需过期处理")
        quote.status = transit("biz_doc", quote.status, "EXPIRE")
        await self.session.flush()
        return await self.detail(quote.id)

    @transactional
    async def expire_scan(self, payload: Mapping[str, Any] | None = None) -> dict:
        """批量把「已超过有效期」的报价置为已过期，返回处理清单。"""
        payload = dict(payload or {})
        day = self._parse_day(get(payload, "today")) or dt.date.today()
        rows = await self.quotes.expiring(day)
        done: list[dict[str, Any]] = []
        for quote in rows:
            try:
                quote.status = transit("biz_doc", quote.status, "EXPIRE")
            except AppError:
                continue
            done.append({"id": quote.id, "quoteNo": quote.quote_no,
                         "validUntil": quote.valid_until.isoformat() if quote.valid_until else None})
        await self.session.flush()
        return {"scannedAt": day.isoformat(), "count": len(done), "items": done}

    # ================================================================== 改价
    @transactional
    async def adjust_price(self, quote_id: int, payload: Mapping[str, Any]) -> dict:
        """整单/按行改价（SM-012：调价留痕，重算毛利与建议）。"""
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        if quote.status in ("CLOSED", "CANCELLED", "EXPIRED"):
            raise AppError(ErrorCode.INVALID_STATE, f"{status_label(quote.status)}状态不允许调价")
        changes = get(payload, "lines") or []
        if not changes and get(payload, "rate") in (None, "", 0):
            raise AppError(ErrorCode.VALIDATION, "请提供调价比例或逐行价格")
        rate = dec(get(payload, "rate", 0))
        lines = {line.id: line for line in await self.quotes.lines(quote.id)}
        applied = 0
        for item in changes:
            line_id = as_int(get(item, "lineId"), "明细行")
            line = lines.get(line_id)
            if line is None:
                raise AppError(ErrorCode.VALIDATION, f"报价明细 {line_id} 不存在")
            new_price = get(item, "price")
            if new_price in (None, ""):
                new_price = q4(dec(line.price) * (1 + rate))
            line.price = q4(new_price)
            line.amount = q2(dec(line.qty) * dec(line.price))
            line.gross_margin = margin_of(line.amount, line.cost_amount)
            applied += 1
        if applied == 0 and rate:
            for line in lines.values():
                line.price = q4(dec(line.price) * (1 + rate))
                line.amount = q2(dec(line.qty) * dec(line.price))
                line.gross_margin = margin_of(line.amount, line.cost_amount)
                applied += 1
        if get(payload, "reason"):
            note = f"调价：{str(get(payload, 'reason'))[:200]}"
            quote.note = f"{quote.note or ''}\n{note}".strip()
        await self._recalc_totals(quote)
        await self.session.flush()
        data = await self.detail(quote.id)
        data["adjustedLines"] = applied
        return data

    # ================================================================== 版本
    @transactional
    async def new_version(self, quote_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """基于当前报价复制一张新版本（旧版转为历史版本，仅新版本为终版）。"""
        payload = dict(payload or {})
        source = await self.quotes.require(quote_id, message="报价单不存在")
        if source.locked_at is not None or source.converted_order_id:
            raise AppError(ErrorCode.INVALID_STATE, "已转单的报价不能再出新版本")
        group = source.version_group or f"QG{source.id:08d}"
        source.version_group = group
        siblings = await self.quotes.siblings(group)
        next_no = max([source.version_no or 1] + [row.version_no or 1 for row in siblings]) + 1
        for row in siblings:
            row.is_final = 0

        today = dt.date.today()
        clone = Quotation(
            tenant_id=self.tenant_id,
            quote_no=await self.numbering.generate("quotation"),
            inquiry_no=source.inquiry_no,
            customer_id=source.customer_id,
            customer_name=source.customer_name,
            status="DRAFT",
            version_no=next_no,
            version_group=group,
            is_final=1,
            valid_from=today,
            valid_until=today + dt.timedelta(days=settings.quote_valid_days or 30),
            currency=source.currency,
            tax_rate=source.tax_rate,
            total_qty=ZERO,
            total_amount=ZERO,
            cost_total=ZERO,
            gross_margin=ZERO,
            min_margin_rate=source.min_margin_rate,
            price_source=source.price_source,
            applicant_id=self.user_id,
            note=get(payload, "note") or source.note,
            created_by=self.user_id,
        )
        self.session.add(clone)
        await self.session.flush()

        cost_rows = await self.quotes.cost_lines(source.id)
        ref_rows = await self.quotes.price_refs(source.id)
        for line in await self.quotes.lines(source.id):
            new_line = QuotationLine(
                tenant_id=self.tenant_id,
                quote_id=clone.id,
                seq=line.seq,
                product_id=line.product_id,
                product_code=line.product_code,
                product_name=line.product_name,
                spec=line.spec,
                is_temp_product=line.is_temp_product,
                qty=line.qty,
                unit_id=line.unit_id,
                unit_name=line.unit_name,
                price=line.price,
                amount=line.amount,
                cost_unit=line.cost_unit,
                cost_amount=line.cost_amount,
                gross_margin=line.gross_margin,
                lead_days=line.lead_days,
                delivery_date=line.delivery_date,
                process_options=line.process_options,
                price_list_id=line.price_list_id,
                price_list_line_id=line.price_list_line_id,
                remark=line.remark,
            )
            self.session.add(new_line)
            await self.session.flush()
            for row in cost_rows:
                if row.line_id != line.id:
                    continue
                self.session.add(
                    QuotationCostLine(
                        tenant_id=self.tenant_id, quote_id=clone.id, line_id=new_line.id,
                        category=row.category, item_name=row.item_name, item_code=row.item_code,
                        spec=row.spec, qty=row.qty, unit=row.unit, unit_cost=row.unit_cost,
                        amount=row.amount, source=row.source, is_manual=row.is_manual,
                        note=row.note,
                    )
                )
            for row in ref_rows:
                if row.line_id != line.id:
                    continue
                self.session.add(
                    QuotationPriceRef(
                        tenant_id=self.tenant_id, quote_id=clone.id, line_id=new_line.id,
                        product_id=row.product_id, ref_type=row.ref_type, ref_id=row.ref_id,
                        ref_no=row.ref_no, ref_price=row.ref_price, ref_qty=row.ref_qty,
                        ref_date=row.ref_date, customer_name=row.customer_name,
                        similarity=row.similarity,
                    )
                )
        # 整单公共成本一并复制
        for row in cost_rows:
            if row.line_id:
                continue
            self.session.add(
                QuotationCostLine(
                    tenant_id=self.tenant_id, quote_id=clone.id, line_id=None,
                    category=row.category, item_name=row.item_name, item_code=row.item_code,
                    spec=row.spec, qty=row.qty, unit=row.unit, unit_cost=row.unit_cost,
                    amount=row.amount, source=row.source, is_manual=row.is_manual, note=row.note,
                )
            )
        await self._recalc_totals(clone)
        await self.session.flush()
        data = await self.detail(clone.id)
        data["sourceQuoteId"] = source.id
        data["sourceQuoteNo"] = source.quote_no
        return data

    @transactional
    async def mark_final(self, quote_id: int) -> dict:
        """把某个版本标记为终版（同组其他版本自动取消终版标记）。"""
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        group = quote.version_group or f"QG{quote.id:08d}"
        quote.version_group = group
        for row in await self.quotes.siblings(group, exclude_id=quote.id):
            row.is_final = 0
        quote.is_final = 1
        await self.session.flush()
        return await self.detail(quote.id)

    async def versions(self, quote_id: int) -> list[dict[str, Any]]:
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        group = quote.version_group or f"QG{quote.id:08d}"
        rows = [quote] + await self.quotes.siblings(group, exclude_id=quote.id)
        rows.sort(key=lambda row: row.version_no or 1)
        items = serialize_list(rows)
        for item in items:
            item["statusLabel"] = status_label(item.get("status"))
        return items

    # ================================================================== 转单
    @transactional
    async def convert_to_order(self, quote_id: int, payload: Mapping[str, Any] | None = None) -> dict:
        """报价转销售订单（SM-010）。支持只转部分行 → 报价单进入「部分转单」。"""
        from app.services.sales_service import SalesOrderService

        payload = dict(payload or {})
        quote = await self.quotes.require(quote_id, message="报价单不存在")
        if quote.status not in CONVERTIBLE_STATUSES:
            raise AppError(
                ErrorCode.INVALID_STATE,
                f"{status_label(quote.status)}状态不能转订单，请先审核通过",
            )
        if quote.valid_until and quote.valid_until < dt.date.today() and not get(payload, "allowExpired"):
            raise AppError(ErrorCode.RULE_VIOLATION, "报价已过有效期，需先延期或强制转单")
        lines = await self.quotes.lines(quote.id)
        if not lines:
            raise AppError(ErrorCode.RULE_VIOLATION, "报价单没有明细，不能转单")
        only = set(as_id_list(get(payload, "lineIds")))
        picked = [line for line in lines if not only or line.id in only]
        if not picked:
            raise AppError(ErrorCode.VALIDATION, "请选择要转单的明细行")
        temp = [line.seq for line in picked if not line.product_id]
        if temp:
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                f"第 {', '.join(str(x) for x in temp)} 行为临时产品，请先建立物料档案",
                detail={"lines": temp},
            )

        order_payload: dict[str, Any] = {
            "customerId": quote.customer_id,
            "orderDate": (self._parse_day(get(payload, "orderDate")) or dt.date.today()).isoformat(),
            "deliveryDate": get(payload, "deliveryDate"),
            "warehouseId": get(payload, "warehouseId"),
            "address": get(payload, "address"),
            "note": get(payload, "note") or f"由报价单 {quote.quote_no} 转入",
            "lines": [
                {
                    "productId": line.product_id,
                    "qty": str(line.qty),
                    "unitId": line.unit_id,
                    "price": str(line.price),
                    "deliveryDate": get(payload, "deliveryDate")
                    or (line.delivery_date.isoformat() if line.delivery_date else None),
                }
                for line in picked
            ],
        }
        if not quote.customer_id:
            raise AppError(ErrorCode.VALIDATION, "报价单缺少客户，不能转销售订单")
        created = await SalesOrderService(self.session).create(order_payload)

        # 建立双向追溯
        from app.repositories.trade_repo import SalesOrderRepo

        order = await SalesOrderRepo(self.session).require(
            as_int(created["id"], "销售订单"), message="销售订单不存在"
        )
        order.source_quote_id = quote.id
        order.source_quote_no = quote.quote_no
        quote.converted_order_id = order.id
        quote.converted_order_no = order.so_no
        quote.converted_at = dt.datetime.now()
        quote.locked_at = dt.datetime.now()
        remain = [line for line in lines if line.id not in {x.id for x in picked}]
        quote.status = transit(
            "biz_doc", quote.status, "PARTIAL" if remain else "CLOSE"
        )
        await self.session.flush()
        data = await self.detail(quote.id)
        data["order"] = {"id": order.id, "soNo": order.so_no,
                         "totalAmount": str(q2(dec(order.total_amount)))}
        data["convertedLineIds"] = [line.id for line in picked]
        data["remainingLineIds"] = [line.id for line in remain]
        return data

    # ================================================================== 小工具
    def _date(self, payload: Mapping[str, Any], key: str) -> dt.date | None:
        value = get(payload, key)
        if not value:
            return None
        if isinstance(value, dt.datetime):
            return value.date()
        if isinstance(value, dt.date):
            return value
        try:
            return dt.date.fromisoformat(str(value)[:10])
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION, f"{key} 格式应为 YYYY-MM-DD") from exc

    def _parse_day(self, value: Any) -> dt.date | None:
        if value in (None, ""):
            return None
        if isinstance(value, dt.datetime):
            return value.date()
        if isinstance(value, dt.date):
            return value
        try:
            return dt.date.fromisoformat(str(value)[:10])
        except ValueError:
            return None


__all__ = ["QuotationService", "STATUS_LABELS", "status_label"]
