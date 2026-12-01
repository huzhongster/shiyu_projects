"""财务域仓储：应收应付、收付款单、核销明细、对账单。"""

from __future__ import annotations

from sqlalchemy import select

from app.models.finance import (
    FinanceAllocation,
    FinanceDoc,
    FinanceInvoice,
    StatementDoc,
    StatementLine,
)
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec

_SORTS = {"createdAt": "created_at", "amount": "amount", "dueDate": "due_date"}


class FinanceInvoiceRepo(BaseRepository):
    model = FinanceInvoice
    entity = "应收应付单"
    #: 财务数据不做数据范围裁剪（财务需看全量），也不按创建人过滤
    data_scoped = False
    spec = SearchSpec(
        model=FinanceInvoice,
        filters={
            "id": "id",
            "docNo": "doc_no",
            "direction": "direction",
            "partnerType": "partner_type",
            "partnerId": "partner_id",
            "partnerName": "partner_name",
            "sourceType": "source_type",
            "sourceId": "source_id",
            "orderId": "order_id",
            "orderNo": "order_no",
            "status": "status",
            "badDebtStatus": "bad_debt_status",
            "docDate": "doc_date",
            "dueDate": "due_date",
            "createdAt": "created_at",
        },
        sorts={**_SORTS, "docNo": "doc_no", "docDate": "doc_date"},
        keyword_columns=("doc_no", "partner_name", "source_no", "order_no"),
        default_sort=("-doc_date", "-id"),
        date_columns=("created_at", "doc_date", "due_date"),
    )


class FinanceDocRepo(BaseRepository):
    model = FinanceDoc
    entity = "收付款单"
    data_scoped = False
    spec = SearchSpec(
        model=FinanceDoc,
        filters={
            "id": "id",
            "docNo": "doc_no",
            "direction": "direction",
            "partnerType": "partner_type",
            "partnerId": "partner_id",
            "partnerName": "partner_name",
            "status": "status",
            "method": "method",
            "docDate": "doc_date",
            "bankRef": "bank_ref",
            "createdAt": "created_at",
        },
        sorts={**_SORTS, "docNo": "doc_no", "docDate": "doc_date"},
        keyword_columns=("doc_no", "partner_name", "bank_ref"),
        default_sort=("-doc_date", "-id"),
        date_columns=("created_at", "doc_date"),
    )

    async def allocations(self, doc_id: int) -> list[FinanceAllocation]:
        stmt = (
            select(FinanceAllocation)
            .where(
                FinanceAllocation.tenant_id == self.tenant_id,
                FinanceAllocation.doc_id == doc_id,
                FinanceAllocation.is_deleted == 0,
            )
            .order_by(FinanceAllocation.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class FinanceAllocationRepo(BaseRepository):
    model = FinanceAllocation
    entity = "核销明细"
    data_scoped = False
    spec = SearchSpec(
        model=FinanceAllocation,
        filters={
            "docId": "doc_id",
            "invoiceId": "invoice_id",
            "direction": "direction",
        },
        default_sort=("id",),
    )


class StatementDocRepo(BaseRepository):
    model = StatementDoc
    entity = "对账单"
    data_scoped = False
    spec = SearchSpec(
        model=StatementDoc,
        filters={
            "id": "id",
            "statementNo": "statement_no",
            "direction": "direction",
            "partnerType": "partner_type",
            "partnerId": "partner_id",
            "partnerName": "partner_name",
            "status": "status",
            "periodStart": "period_start",
            "periodEnd": "period_end",
            "createdAt": "created_at",
        },
        sorts={**_SORTS, "statementNo": "statement_no", "periodEnd": "period_end"},
        keyword_columns=("statement_no", "partner_name"),
        default_sort=("-created_at",),
        date_columns=("created_at", "period_start", "period_end"),
    )

    async def lines(self, statement_id: int) -> list[StatementLine]:
        stmt = (
            select(StatementLine)
            .where(
                StatementLine.tenant_id == self.tenant_id,
                StatementLine.statement_id == statement_id,
                StatementLine.is_deleted == 0,
            )
            .order_by(StatementLine.seq.asc(), StatementLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class StatementLineRepo(BaseRepository):
    model = StatementLine
    entity = "对账单明细"
    data_scoped = False
    spec = SearchSpec(
        model=StatementLine,
        filters={"statementId": "statement_id", "invoiceId": "invoice_id"},
        default_sort=("seq", "id"),
    )
