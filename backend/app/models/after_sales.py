"""售后与客诉（AS-001~023）。

``Complaint`` 是客诉主单，状态机对齐 PRD §15.7：
待受理 → 已受理 → 责任判定中 → 处理中 → 待客户确认 → 已关闭。

关闭的前置条件（``settings.as_close_requires_improvement``）：
改进措施全部完成并验证 + 回访已登记。这是 PRD §15.7 的硬约束。

``AfterSalesOrder`` 承载六种售后工单（退货/换货/维修/补发/上门/索赔），
通过 ``link_type`` + ``link_id`` 与既有的销售退货 / 发货 / 返修单关联，
默认只做"手工关联"（``as_auto_create_document=False``），避免历史数据被
售后流程意外改动。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, SimpleModel, TimestampMixin
from app.models.ext import CustomFieldMixin


class Complaint(CustomFieldMixin, AuditModel):
    """客诉单。"""

    __tablename__ = "complaint"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    complaint_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: PHONE / WECHAT / EMAIL / PORTAL / SALES / VISIT / OPEN_API
    source: Mapped[str] = mapped_column(String(16), default="PHONE", index=True)
    customer_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    customer_name: Mapped[str | None] = mapped_column(String(128))
    contact: Mapped[str | None] = mapped_column(String(64))
    contact_phone: Mapped[str | None] = mapped_column(String(32))
    sales_order_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    sales_order_no: Mapped[str | None] = mapped_column(String(64))
    shipment_id: Mapped[int | None] = mapped_column(BigInteger)
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    batch_no: Mapped[str | None] = mapped_column(String(64), index=True)
    serial_no: Mapped[str | None] = mapped_column(String(64))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    unit_name: Mapped[str | None] = mapped_column(String(32))
    #: APPEARANCE / DIMENSION / FUNCTION / PACKAGE / DELIVERY / OTHER
    category: Mapped[str] = mapped_column(String(16), default="OTHER", index=True)
    #: L1 / L2 / L3（与 SLA 对应：2h / 8h / 24h 首次响应）
    severity: Mapped[str] = mapped_column(String(8), default="L2", index=True)
    priority: Mapped[str] = mapped_column(String(16), default="NORMAL", index=True)
    description: Mapped[str | None] = mapped_column(Text)
    expectation: Mapped[str | None] = mapped_column(Text)
    photos: Mapped[list | None] = mapped_column(JSON)
    #: NEW / ACCEPTED / ANALYZING / PROCESSING / PENDING_CUSTOMER / CLOSED / CANCELLED
    status: Mapped[str] = mapped_column(String(24), default="NEW", index=True)
    reported_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.now, index=True)
    accepted_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    analyzed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    processed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    responded_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    close_note: Mapped[str | None] = mapped_column(Text)
    #: 首次响应 SLA 截止
    response_due_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    responded_flag: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    #: COMPANY / CUSTOMER / CARRIER / SUPPLIER
    responsibility: Mapped[str | None] = mapped_column(String(16), index=True)
    responsibility_note: Mapped[str | None] = mapped_column(Text)
    #: 责任工序/供应商推荐（AS-015 / AS-016）
    responsible_process_id: Mapped[int | None] = mapped_column(BigInteger)
    responsible_process_name: Mapped[str | None] = mapped_column(String(128))
    supplier_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    supplier_name: Mapped[str | None] = mapped_column(String(128))
    #: 费用合计（运费 / 返修 / 赔偿）
    cost_total: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: 3 天内回访（AS-011）
    visit_due_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    visited_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    visit_note: Mapped[str | None] = mapped_column(Text)
    satisfaction: Mapped[int | None] = mapped_column(Integer)
    #: 重复问题标记（90 天内同因，AS-018）
    repeat_flag: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    repeat_of_id: Mapped[int | None] = mapped_column(BigInteger)
    #: 去重合并来源（7 天内同客户同批次同问题）
    merged_into_id: Mapped[int | None] = mapped_column(BigInteger)
    escalated: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    escalated_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    handler_id: Mapped[int | None] = mapped_column(BigInteger)
    handler_name: Mapped[str | None] = mapped_column(String(50))
    dept_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    #: AI 归因建议快照（AS-020）
    ai_suggestion: Mapped[dict | None] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(Text)


class ComplaintAction(Base, TimestampMixin):
    """客诉处理动作留痕。"""

    __tablename__ = "complaint_action"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    complaint_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    #: ACCEPT / ANALYZE / PROCESS / RESPOND / VISIT / CLOSE / REOPEN / CANCEL / MERGE / ESCALATE
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str | None] = mapped_column(String(24))
    user_id: Mapped[int | None] = mapped_column(BigInteger)
    user_name: Mapped[str | None] = mapped_column(String(50))
    note: Mapped[str | None] = mapped_column(String(500))


class ComplaintImprovement(SimpleModel):
    """改进措施（AS-019）：未全部完成并验证时不允许关闭客诉。"""

    __tablename__ = "complaint_improvement"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    complaint_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    dept_id: Mapped[int | None] = mapped_column(BigInteger)
    dept_name: Mapped[str | None] = mapped_column(String(100))
    owner_id: Mapped[int | None] = mapped_column(BigInteger)
    owner_name: Mapped[str | None] = mapped_column(String(50))
    due_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    #: PENDING / DOING / DONE / VERIFIED / CANCELLED
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    done_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    verified_by: Mapped[int | None] = mapped_column(BigInteger)
    verify_note: Mapped[str | None] = mapped_column(String(500))
    note: Mapped[str | None] = mapped_column(Text)


class AfterSalesOrder(AuditModel):
    """售后工单（AS-005~AS-009）。"""

    __tablename__ = "after_sales_order"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    aso_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    complaint_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    complaint_no: Mapped[str | None] = mapped_column(String(64))
    #: RETURN / EXCHANGE / REPAIR / REPLENISH / ONSITE / CLAIM
    type: Mapped[str] = mapped_column(String(16), default="REPAIR", index=True)
    #: DRAFT / SUBMITTED / APPROVED / PROCESSING / COMPLETED / CLOSED / REJECTED / CANCELLED
    status: Mapped[str] = mapped_column(String(24), default="DRAFT", index=True)
    customer_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    customer_name: Mapped[str | None] = mapped_column(String(128))
    product_id: Mapped[int | None] = mapped_column(BigInteger)
    product_name: Mapped[str | None] = mapped_column(String(128))
    batch_no: Mapped[str | None] = mapped_column(String(64))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    unit_name: Mapped[str | None] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    #: 关联单据类型：SALES_RETURN / SHIPMENT / REWORK / NONE
    link_type: Mapped[str | None] = mapped_column(String(16))
    link_id: Mapped[int | None] = mapped_column(BigInteger)
    link_no: Mapped[str | None] = mapped_column(String(64))
    #: 上门服务：服务内容 + 备件
    service_content: Mapped[str | None] = mapped_column(Text)
    spare_parts: Mapped[list | None] = mapped_column(JSON)
    service_date: Mapped[dt.date | None] = mapped_column(Date)
    service_engineer: Mapped[str | None] = mapped_column(String(50))
    cost_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    expect_finish_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    applicant_id: Mapped[int | None] = mapped_column(BigInteger)
    applicant_name: Mapped[str | None] = mapped_column(String(50))
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)


class AfterSalesCost(SimpleModel):
    """售后费用归集（AS-010）：可归集到订单成本或质量成本。"""

    __tablename__ = "after_sales_cost"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    aso_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    complaint_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    #: FREIGHT / REWORK / COMPENSATION / REPAIR / PARTS / OTHER
    cost_type: Mapped[str] = mapped_column(String(16), default="FREIGHT", index=True)
    #: COMPANY / CUSTOMER / SUPPLIER / CARRIER
    bearer: Mapped[str] = mapped_column(String(16), default="COMPANY", index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: ORDER（订单成本）/ QUALITY（质量成本）
    cost_target: Mapped[str] = mapped_column(String(16), default="QUALITY")
    occurred_on: Mapped[dt.date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(255))


class ComplaintKnowledge(SimpleModel):
    """客诉知识库（AS-021）：症状 → 原因 → 方案。"""

    __tablename__ = "complaint_knowledge"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str | None] = mapped_column(String(16), index=True)
    symptom: Mapped[str | None] = mapped_column(Text)
    cause: Mapped[str | None] = mapped_column(Text)
    solution: Mapped[str | None] = mapped_column(Text)
    keywords: Mapped[str | None] = mapped_column(String(255), index=True)
    hit_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


__all__ = [
    "Complaint",
    "ComplaintAction",
    "ComplaintImprovement",
    "AfterSalesOrder",
    "AfterSalesCost",
    "ComplaintKnowledge",
]
