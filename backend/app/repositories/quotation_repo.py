"""报价链仓储（SM-005~014）。"""

from __future__ import annotations

from sqlalchemy import select

from app.models.quotation import Quotation, QuotationCostLine, QuotationLine, QuotationPriceRef
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class QuotationRepo(BaseRepository):
    model = Quotation
    entity = "报价单"
    spec = SearchSpec(
        model=Quotation,
        filters={
            "id": "id",
            "quoteNo": "quote_no",
            "inquiryNo": "inquiry_no",
            "customerId": "customer_id",
            "status": "status",
            "versionGroup": "version_group",
            "isFinal": "is_final",
            "validFrom": "valid_from",
            "validUntil": "valid_until",
            "convertedOrderId": "converted_order_id",
            "applicantId": "applicant_id",
            "createdAt": "created_at",
        },
        sorts={
            "createdAt": "created_at",
            "status": "status",
            "quoteNo": "quote_no",
            "validUntil": "valid_until",
            "totalAmount": "total_amount",
            "grossMargin": "gross_margin",
        },
        keyword_columns=("quote_no", "inquiry_no", "customer_name"),
        default_sort=("-created_at",),
        date_columns=("created_at", "valid_from", "valid_until"),
    )

    async def lines(self, quote_id: int) -> list[QuotationLine]:
        stmt = (
            select(QuotationLine)
            .where(
                QuotationLine.tenant_id == self.tenant_id,
                QuotationLine.quote_id == quote_id,
                QuotationLine.is_deleted == 0,
            )
            .order_by(QuotationLine.seq.asc(), QuotationLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def cost_lines(self, quote_id: int) -> list[QuotationCostLine]:
        stmt = (
            select(QuotationCostLine)
            .where(
                QuotationCostLine.tenant_id == self.tenant_id,
                QuotationCostLine.quote_id == quote_id,
                QuotationCostLine.is_deleted == 0,
            )
            .order_by(QuotationCostLine.line_id.asc(), QuotationCostLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def price_refs(self, quote_id: int) -> list[QuotationPriceRef]:
        stmt = (
            select(QuotationPriceRef)
            .where(
                QuotationPriceRef.tenant_id == self.tenant_id,
                QuotationPriceRef.quote_id == quote_id,
                QuotationPriceRef.is_deleted == 0,
            )
            .order_by(QuotationPriceRef.line_id.asc(), QuotationPriceRef.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def siblings(self, version_group: str, exclude_id: int | None = None) -> list[Quotation]:
        stmt = self.query().where(Quotation.version_group == version_group)
        if exclude_id:
            stmt = stmt.where(Quotation.id != exclude_id)
        stmt = stmt.order_by(Quotation.version_no.desc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def expiring(self, today, *, limit: int = 200) -> list[Quotation]:
        """已过期但仍处于有效状态、且尚未转单的报价（供定时任务扫描）。"""
        stmt = (
            self.query()
            .where(
                Quotation.valid_until.is_not(None),
                Quotation.valid_until < today,
                Quotation.status.in_(("DRAFT", "PENDING_AUDIT", "AUDITED")),
            )
            .order_by(Quotation.valid_until.asc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())


class QuotationLineRepo(BaseRepository):
    model = QuotationLine
    entity = "报价明细"
    spec = SearchSpec(
        model=QuotationLine,
        filters={"quoteId": "quote_id", "productId": "product_id"},
        default_sort=("seq", "id"),
    )


class QuotationCostLineRepo(BaseRepository):
    model = QuotationCostLine
    entity = "报价成本明细"
    spec = SearchSpec(
        model=QuotationCostLine,
        filters={"quoteId": "quote_id", "lineId": "line_id", "category": "category",
                 "source": "source"},
        default_sort=("line_id", "id"),
    )


class QuotationPriceRefRepo(BaseRepository):
    model = QuotationPriceRef
    entity = "报价历史价"
    spec = SearchSpec(
        model=QuotationPriceRef,
        filters={"quoteId": "quote_id", "lineId": "line_id", "productId": "product_id",
                 "refType": "ref_type"},
        default_sort=("line_id", "id"),
    )


__all__ = [
    "QuotationRepo",
    "QuotationLineRepo",
    "QuotationCostLineRepo",
    "QuotationPriceRefRepo",
]
