"""工资：明细、期间、调整单、重算日志。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, RemarkMixin, SimpleModel, TimestampMixin


class WageDetail(AuditModel):
    __tablename__ = "wage_detail"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    employee_no: Mapped[str | None] = mapped_column(String(32))
    employee_name: Mapped[str | None] = mapped_column(String(50))
    work_date: Mapped[dt.date] = mapped_column(Date, index=True, nullable=False)
    period_month: Mapped[str] = mapped_column(String(7), index=True, nullable=False)  # YYYY-MM

    piece_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    piece_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    time_minutes: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    time_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    point_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    point_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    metric_value: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))

    adjust_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    deduct_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    round_adjust: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: 当期命中的阶梯与累计口径快照（BR-PLT-008），形如
    #: ``{"scope":"MONTH","offset":900,"tierMin":1000,"tierPrice":0.35}``
    tier_applied: Mapped[dict | None] = mapped_column(JSON)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"), index=True)
    report_count: Mapped[int] = mapped_column(Integer, default=0)
    detail: Mapped[dict | None] = mapped_column(JSON)
    locked: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)


class WagePeriod(Base, TimestampMixin, RemarkMixin):
    __tablename__ = "wage_period"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    period_month: Mapped[str] = mapped_column(String(7), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="OPEN", index=True)
    locked_by: Mapped[int | None] = mapped_column(BigInteger)
    locked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    unlocked_by: Mapped[int | None] = mapped_column(BigInteger)
    unlocked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class WageAdjustment(Base, TimestampMixin, RemarkMixin):
    __tablename__ = "wage_adjustment"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    adjust_no: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    employee_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    employee_name: Mapped[str | None] = mapped_column(String(50))
    period_month: Mapped[str] = mapped_column(String(7), index=True, nullable=False)
    adjust_type: Mapped[str] = mapped_column(String(16), default="BONUS", index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))  # 正加负扣
    reason: Mapped[str | None] = mapped_column(String(255))
    approval_status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    approver_id: Mapped[int | None] = mapped_column(BigInteger)
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    reject_reason: Mapped[str | None] = mapped_column(String(255))
    second_level: Mapped[int] = mapped_column(SmallInteger, default=0)  # 是否二级审批
    effective: Mapped[int] = mapped_column(SmallInteger, default=1)
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    updated_by: Mapped[int | None] = mapped_column(BigInteger)
    is_deleted: Mapped[int] = mapped_column(SmallInteger, default=0)


class WageRecalcLog(SimpleModel):
    __tablename__ = "wage_recalc_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    period_month: Mapped[str] = mapped_column(String(7), index=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(32), default="ALL")
    employee_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    affected_rows: Mapped[int] = mapped_column(Integer, default=0)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    detail: Mapped[dict | None] = mapped_column(JSON)
