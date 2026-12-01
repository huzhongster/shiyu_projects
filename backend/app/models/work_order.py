"""生产工单、工单工序任务、派工记录、外协单。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, RemarkMixin, SimpleModel, TimestampMixin
from app.models.ext import CustomFieldMixin


class WorkOrder(CustomFieldMixin, AuditModel):
    __tablename__ = "work_order"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    wo_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    product_spec: Mapped[str | None] = mapped_column(String(128))
    plan_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    unit_name: Mapped[str | None] = mapped_column(String(32))
    route_id: Mapped[int | None] = mapped_column(BigInteger)
    bom_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    priority: Mapped[str] = mapped_column(String(16), default="NORMAL", index=True)
    source: Mapped[str] = mapped_column(String(16), default="MANUAL")  # MANUAL/SALES/IMPORT
    customer_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    customer_name: Mapped[str | None] = mapped_column(String(128))
    sales_order_id: Mapped[int | None] = mapped_column(BigInteger)
    #: 销售订单行：同订单同产品多行时，安排生产的去重必须按行而不是按产品
    sales_line_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    plan_start_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    plan_end_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    actual_start_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    actual_end_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    good_qty_total: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    # 末道汇聚良品（BR-PLT-047）：工单「产出」口径，用于完工判定/成品入库/进度
    output_qty_total: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )
    defect_qty_total: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    report_count: Mapped[int] = mapped_column(Integer, default=0)
    is_delayed: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    split_from_id: Mapped[int | None] = mapped_column(BigInteger)
    merged_into_id: Mapped[int | None] = mapped_column(BigInteger)
    cancel_reason: Mapped[str | None] = mapped_column(String(255))
    cancelled_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    # ---- 状态机补齐（MF-005）：已排产 / 已派工 / 已暂停 / 已入库节点时间戳
    planned_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    dispatched_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    paused_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    pause_reason: Mapped[str | None] = mapped_column(String(255))
    received_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 已完工入库数量（缓存，来源为 biz_type=PROD_IN 的已确认入库单）
    received_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default="0"
    )
    owner_user_id: Mapped[int | None] = mapped_column(BigInteger)
    dept_id: Mapped[int | None] = mapped_column(BigInteger, index=True)


class WorkOrderTask(CustomFieldMixin, SimpleModel):
    __tablename__ = "work_order_task"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    wo_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    process_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    process_name_snapshot: Mapped[str | None] = mapped_column(String(128))
    process_code_snapshot: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    task_type: Mapped[str] = mapped_column(String(20), default="NORMAL")  # NORMAL/REWORK/OUTSOURCE_RETURN
    plan_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    good_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    defect_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    dispatched_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    assignee_type: Mapped[str | None] = mapped_column(String(16))  # EMPLOYEE/TEAM/DEVICE
    assignee_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    assignee_name: Mapped[str | None] = mapped_column(String(50))
    assigned_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    claimed_by: Mapped[int | None] = mapped_column(BigInteger)
    claimed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    plan_start_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    plan_end_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    actual_start_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    actual_end_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    is_last: Mapped[int] = mapped_column(SmallInteger, default=0)
    is_key: Mapped[int] = mapped_column(SmallInteger, default=0)
    pre_task_ids: Mapped[list | None] = mapped_column(JSON)
    rework_to: Mapped[int | None] = mapped_column(BigInteger)  # 返工来源任务
    outsource_order_id: Mapped[int | None] = mapped_column(BigInteger)
    outsource_status: Mapped[str | None] = mapped_column(String(20))
    device_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    qr_code: Mapped[str | None] = mapped_column(String(128))


class DispatchRecord(Base, TimestampMixin):
    __tablename__ = "dispatch_record"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    task_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    wo_id: Mapped[int] = mapped_column(BigInteger, index=True)
    action: Mapped[str] = mapped_column(String(20), default="DISPATCH")  # DISPATCH/REASSIGN/CLAIM/RELEASE/SKIP
    from_type: Mapped[str | None] = mapped_column(String(16))
    from_id: Mapped[int | None] = mapped_column(BigInteger)
    to_type: Mapped[str | None] = mapped_column(String(16))
    to_id: Mapped[int | None] = mapped_column(BigInteger)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    reason: Mapped[str | None] = mapped_column(String(255))
    operator_id: Mapped[int | None] = mapped_column(BigInteger)


class OutsourceOrder(AuditModel):
    __tablename__ = "outsource_order"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    os_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    task_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    wo_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    supplier_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    supplier_name: Mapped[str | None] = mapped_column(String(128))
    process_id: Mapped[int | None] = mapped_column(BigInteger)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    returned_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    defect_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    expect_return_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    returned_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)
