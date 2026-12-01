"""报工单、冲销关系、不良记录。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, SimpleModel, UnitConversionMixin
from app.models.ext import CustomFieldMixin


class WorkReport(CustomFieldMixin, UnitConversionMixin, AuditModel):
    __tablename__ = "work_report"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    report_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    wo_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    wo_no: Mapped[str | None] = mapped_column(String(64), index=True)
    task_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    process_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_id: Mapped[int | None] = mapped_column(BigInteger)
    reporter_id: Mapped[int | None] = mapped_column(BigInteger, index=True)  # employee.id
    reporter_name: Mapped[str | None] = mapped_column(String(50))
    reporter_user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)

    report_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    good_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    defect_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    defect_items: Mapped[list | None] = mapped_column(JSON)  # [{"defectItemId":1,"qty":2}]

    start_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    end_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    duration_min: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))

    pricing_type: Mapped[str] = mapped_column(String(16), default="PIECE")
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    point_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    metric_value: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    #: 计量值单位（F-PLT-001）：metric 为 WEIGHT/LENGTH/AREA/CYCLE/BATCH/POINT 时记录采集单位
    metric_unit_id: Mapped[int | None] = mapped_column(BigInteger)
    metric_unit_name: Mapped[str | None] = mapped_column(String(32))
    #: 归属日期（按 end_at 落库），供 tier_scope=DAY/MONTH 的阶梯累计使用
    report_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    wage_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    pay_snapshot: Mapped[dict | None] = mapped_column(JSON)
    price_missing: Mapped[int] = mapped_column(SmallInteger, default=0)

    approve_status: Mapped[str] = mapped_column(String(20), default="NONE", index=True)
    #: counted = approve_status in (NONE, APPROVED) —— 由 service 统一判定
    approver_id: Mapped[int | None] = mapped_column(BigInteger)
    approver_name: Mapped[str | None] = mapped_column(String(50))
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    reject_reason: Mapped[str | None] = mapped_column(String(255))

    is_counted: Mapped[int] = mapped_column(SmallInteger, default=1, index=True)  # 冗余：是否已计入累计
    source: Mapped[str] = mapped_column(String(16), default="WEB")
    device: Mapped[str | None] = mapped_column(String(20))
    #: 关联设备台账（Device.id），有值时设备稼动率优先按报工工时反推
    device_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    client_uuid: Mapped[str | None] = mapped_column(String(64), index=True)
    import_batch_no: Mapped[str | None] = mapped_column(String(64), index=True)
    sop_viewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)

    is_reverse: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    reverses_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    reversed_by: Mapped[int | None] = mapped_column(BigInteger)
    reverse_reason: Mapped[str | None] = mapped_column(String(255))
    reverse_reason_code: Mapped[str | None] = mapped_column(String(32))
    wage_locked: Mapped[int] = mapped_column(SmallInteger, default=0)


class ReportDefect(SimpleModel):
    """报工-不良明细（冗余便于统计与追溯）。"""

    __tablename__ = "report_defect"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    defect_item_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    defect_item_name: Mapped[str | None] = mapped_column(String(128))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    responsibility: Mapped[str | None] = mapped_column(String(32))


class ReportAuditLog(SimpleModel):
    __tablename__ = "report_audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(20))  # SUBMIT/APPROVE/REJECT/REVERSE
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    operator_name: Mapped[str | None] = mapped_column(String(50))
    reason: Mapped[str | None] = mapped_column(String(255))
    extra: Mapped[dict | None] = mapped_column(JSON)


class ReconcileNote(SimpleModel):
    """报工与工资对账差异备注（预留）。"""

    __tablename__ = "reconcile_note"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    period_month: Mapped[str] = mapped_column(String(7), index=True, nullable=False)
    employee_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    diff_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="OPEN")


__all__ = ["WorkReport", "ReportDefect", "ReportAuditLog", "ReconcileNote"]
