"""租户、订阅与功能开关。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import BigInteger, Date, DateTime, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, RemarkMixin, TimestampMixin


class Tenant(Base, TimestampMixin, RemarkMixin):
    __tablename__ = "tenant"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    industry: Mapped[str | None] = mapped_column(String(50))
    contact_name: Mapped[str | None] = mapped_column(String(50))
    contact_phone: Mapped[str | None] = mapped_column(String(20))
    timezone: Mapped[str] = mapped_column(String(50), default="Asia/Shanghai")
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")  # ACTIVE / DISABLED


class Subscription(Base, TimestampMixin):
    __tablename__ = "subscription"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    plan_code: Mapped[str] = mapped_column(String(32), default="STANDARD")
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    start_date: Mapped[dt.date | None] = mapped_column(Date)
    end_date: Mapped[dt.date | None] = mapped_column(Date)


class TenantFeature(Base, TimestampMixin):
    __tablename__ = "tenant_feature"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    feature_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    quota: Mapped[int | None] = mapped_column(BigInteger)
    used: Mapped[int] = mapped_column(BigInteger, default=0)
    expire_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    # 开关治理（BR-PLT-103）：关闭必须留因、留审批工单
    reason: Mapped[str | None] = mapped_column(String(500))
    enabled_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    enabled_by: Mapped[int | None] = mapped_column(BigInteger)
    ticket_no: Mapped[str | None] = mapped_column(String(64))
