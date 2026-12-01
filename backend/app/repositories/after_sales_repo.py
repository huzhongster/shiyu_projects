"""售后与客诉（AS-001~023）仓储：客诉 / 动作 / 改进措施 / 售后工单 / 费用 / 知识库。"""

from __future__ import annotations

import datetime as dt
from typing import Sequence

from sqlalchemy import func, or_, select

from app.models.after_sales import (
    AfterSalesCost,
    AfterSalesOrder,
    Complaint,
    ComplaintAction,
    ComplaintImprovement,
    ComplaintKnowledge,
)
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec

OPEN_STATUSES = ("NEW", "ACCEPTED", "ANALYZING", "PROCESSING", "PENDING_CUSTOMER")


class ComplaintRepo(BaseRepository):
    model = Complaint
    entity = "客诉单"
    spec = SearchSpec(
        model=Complaint,
        filters={
            "id": "id",
            "complaintNo": "complaint_no",
            "source": "source",
            "status": "status",
            "category": "category",
            "severity": "severity",
            "priority": "priority",
            "customerId": "customer_id",
            "customerName": "customer_name",
            "productId": "product_id",
            "batchNo": "batch_no",
            "serialNo": "serial_no",
            "responsibility": "responsibility",
            "handlerId": "handler_id",
            "deptId": "dept_id",
            "escalated": "escalated",
            "repeatFlag": "repeat_flag",
            "respondedFlag": "responded_flag",
            "supplierId": "supplier_id",
            "salesOrderId": "sales_order_id",
            "mergedIntoId": "merged_into_id",
            "soNo": "sales_order_no",
        },
        sorts={
            "createdAt": "created_at",
            "reportedAt": "reported_at",
            "severity": "severity",
            "status": "status",
            "responseDueAt": "response_due_at",
            "closedAt": "closed_at",
            "costTotal": "cost_total",
        },
        keyword_columns=("complaint_no", "customer_name", "product_name", "description",
                         "batch_no", "serial_no", "contact", "contact_phone"),
        default_sort=("-reported_at", "-id"),
        date_columns=("created_at", "reported_at", "response_due_at", "closed_at",
                      "visit_due_at", "visited_at"),
    )

    async def open_rows(self, limit: int = 500) -> list[Complaint]:
        stmt = (
            select(Complaint)
            .where(
                Complaint.tenant_id == self.tenant_id,
                Complaint.status.in_(OPEN_STATUSES),
            )
            .order_by(Complaint.reported_at.asc(), Complaint.id.asc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def overdue(self, now: dt.datetime | None = None, limit: int = 200) -> list[Complaint]:
        """超时未首次响应 / 超时未关闭的客诉。"""
        moment = now or dt.datetime.now()
        stmt = (
            select(Complaint)
            .where(
                Complaint.tenant_id == self.tenant_id,
                Complaint.status.in_(OPEN_STATUSES),
                Complaint.escalated == 0,
            )
            .order_by(Complaint.reported_at.asc())
            .limit(limit)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return [
            row for row in rows
            if row.response_due_at is not None and row.responded_flag == 0
            and row.response_due_at <= moment
        ]

    async def duplicate_candidates(
        self,
        *,
        customer_id: int | None,
        batch_no: str | None,
        category: str | None,
        since: dt.datetime,
        exclude_id: int | None = None,
        limit: int = 20,
    ) -> list[Complaint]:
        """查重（AS-005）：同客户 + 同批次/同类别、N 天内未关闭的客诉。"""
        if not customer_id:
            return []
        conditions = [Complaint.customer_id == customer_id]
        similar = []
        if batch_no:
            similar.append(Complaint.batch_no == batch_no)
        if category:
            similar.append(Complaint.category == category)
        if not similar:
            return []
        stmt = (
            select(Complaint)
            .where(
                Complaint.tenant_id == self.tenant_id,
                Complaint.reported_at >= since,
                Complaint.is_deleted == 0,
                *conditions,
                or_(*similar),
            )
            .order_by(Complaint.reported_at.desc())
            .limit(limit)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return [row for row in rows if exclude_id is None or row.id != exclude_id]

    async def count_since(self, since: dt.datetime) -> int:
        stmt = select(func.count(Complaint.id)).where(
            Complaint.tenant_id == self.tenant_id,
            Complaint.reported_at >= since,
            Complaint.is_deleted == 0,
        )
        return int((await self.session.execute(stmt)).scalar() or 0)

    async def repeat_of(
        self, *, customer_id: int | None, category: str, product_id: int | None,
        since: dt.datetime, exclude_id: int | None = None,
    ) -> Complaint | None:
        """重复问题识别（AS-021）。"""
        if not customer_id or not product_id:
            return None
        stmt = (
            select(Complaint)
            .where(
                Complaint.tenant_id == self.tenant_id,
                Complaint.customer_id == customer_id,
                Complaint.product_id == product_id,
                Complaint.category == category,
                Complaint.reported_at >= since,
                Complaint.is_deleted == 0,
            )
            .order_by(Complaint.reported_at.desc())
            .limit(5)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        for row in rows:
            if exclude_id is None or row.id != exclude_id:
                return row
        return None


class ComplaintActionRepo(BaseRepository):
    model = ComplaintAction
    entity = "客诉处理动作"
    soft_delete_enabled = False
    data_scoped = False
    spec = SearchSpec(
        model=ComplaintAction,
        filters={"id": "id", "complaintId": "complaint_id", "action": "action",
                 "userId": "user_id"},
        sorts={"createdAt": "created_at"},
        keyword_columns=("note", "user_name"),
        default_sort=("id",),
        date_columns=("created_at",),
    )

    async def of(self, complaint_id: int) -> list[ComplaintAction]:
        stmt = (
            select(ComplaintAction)
            .where(
                ComplaintAction.tenant_id == self.tenant_id,
                ComplaintAction.complaint_id == complaint_id,
            )
            .order_by(ComplaintAction.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class ComplaintImprovementRepo(BaseRepository):
    model = ComplaintImprovement
    entity = "改进措施"
    spec = SearchSpec(
        model=ComplaintImprovement,
        filters={"id": "id", "complaintId": "complaint_id", "status": "status",
                 "ownerId": "owner_id", "deptId": "dept_id"},
        sorts={"dueDate": "due_date", "status": "status"},
        keyword_columns=("content", "owner_name", "dept_name"),
        default_sort=("id",),
        date_columns=("due_date", "done_at", "verified_at", "created_at"),
    )

    async def of(self, complaint_id: int) -> list[ComplaintImprovement]:
        stmt = (
            select(ComplaintImprovement)
            .where(
                ComplaintImprovement.tenant_id == self.tenant_id,
                ComplaintImprovement.complaint_id == complaint_id,
            )
            .order_by(ComplaintImprovement.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def open_of(self, complaint_id: int) -> list[ComplaintImprovement]:
        stmt = (
            select(ComplaintImprovement)
            .where(
                ComplaintImprovement.tenant_id == self.tenant_id,
                ComplaintImprovement.complaint_id == complaint_id,
                ComplaintImprovement.status.in_(("PENDING", "DOING")),
            )
        )
        return list((await self.session.execute(stmt)).scalars().all())


class AfterSalesOrderRepo(BaseRepository):
    model = AfterSalesOrder
    entity = "售后工单"
    spec = SearchSpec(
        model=AfterSalesOrder,
        filters={
            "id": "id",
            "asoNo": "aso_no",
            "complaintId": "complaint_id",
            "type": "type",
            "status": "status",
            "customerId": "customer_id",
            "productId": "product_id",
            "batchNo": "batch_no",
            "linkType": "link_type",
            "linkId": "link_id",
            "applicantId": "applicant_id",
        },
        sorts={"createdAt": "created_at", "type": "type", "status": "status",
               "serviceDate": "service_date", "costAmount": "cost_amount"},
        keyword_columns=("aso_no", "complaint_no", "customer_name", "product_name",
                         "reason", "batch_no", "link_no"),
        default_sort=("-id",),
        date_columns=("created_at", "service_date", "expect_finish_at", "finished_at",
                      "closed_at"),
    )

    async def of_complaint(self, complaint_id: int) -> list[AfterSalesOrder]:
        stmt = (
            select(AfterSalesOrder)
            .where(
                AfterSalesOrder.tenant_id == self.tenant_id,
                AfterSalesOrder.complaint_id == complaint_id,
            )
            .order_by(AfterSalesOrder.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class AfterSalesCostRepo(BaseRepository):
    model = AfterSalesCost
    entity = "售后费用"
    data_scoped = False
    spec = SearchSpec(
        model=AfterSalesCost,
        filters={"id": "id", "asoId": "aso_id", "complaintId": "complaint_id",
                 "costType": "cost_type", "bearer": "bearer",
                 "costTarget": "cost_target"},
        sorts={"amount": "amount", "occurredOn": "occurred_on"},
        keyword_columns=("note",),
        default_sort=("-id",),
        date_columns=("occurred_on", "created_at"),
    )

    async def of_complaint(self, complaint_id: int) -> list[AfterSalesCost]:
        stmt = (
            select(AfterSalesCost)
            .where(
                AfterSalesCost.tenant_id == self.tenant_id,
                AfterSalesCost.complaint_id == complaint_id,
                AfterSalesCost.is_deleted == 0,
            )
            .order_by(AfterSalesCost.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def of_order(self, aso_id: int) -> list[AfterSalesCost]:
        stmt = (
            select(AfterSalesCost)
            .where(
                AfterSalesCost.tenant_id == self.tenant_id,
                AfterSalesCost.aso_id == aso_id,
                AfterSalesCost.is_deleted == 0,
            )
            .order_by(AfterSalesCost.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class ComplaintKnowledgeRepo(BaseRepository):
    model = ComplaintKnowledge
    entity = "客诉知识库"
    data_scoped = False
    spec = SearchSpec(
        model=ComplaintKnowledge,
        filters={"id": "id", "category": "category", "status": "status"},
        sorts={"hitCount": "hit_count", "createdAt": "created_at"},
        keyword_columns=("title", "symptom", "cause", "solution", "keywords"),
        default_sort=("-hit_count", "-id"),
    )

    async def search(self, keywords: Sequence[str], *, category: str | None = None,
                     limit: int = 5) -> list[ComplaintKnowledge]:
        """按症状关键词召回知识条目（AS-023）。"""
        clauses = []
        for word in keywords:
            word = (word or "").strip()
            if not word:
                continue
            like = f"%{word}%"
            clauses.append(ComplaintKnowledge.keywords.like(like))
            clauses.append(ComplaintKnowledge.symptom.like(like))
            clauses.append(ComplaintKnowledge.title.like(like))
        if not clauses:
            return []
        conditions = [
            ComplaintKnowledge.tenant_id == self.tenant_id,
            ComplaintKnowledge.status == "ACTIVE",
            or_(*clauses),
        ]
        if category:
            conditions.append(ComplaintKnowledge.category == category)
        stmt = (
            select(ComplaintKnowledge)
            .where(*conditions)
            .order_by(ComplaintKnowledge.hit_count.desc(), ComplaintKnowledge.id.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())


__all__ = [
    "OPEN_STATUSES",
    "ComplaintRepo",
    "ComplaintActionRepo",
    "ComplaintImprovementRepo",
    "AfterSalesOrderRepo",
    "AfterSalesCostRepo",
    "ComplaintKnowledgeRepo",
]
