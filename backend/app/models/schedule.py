"""排产（MF-011~016）：产能日历、日历例外、排产运行记录。

设计上不引入 APS 求解器（PRD §12 明确不做重型 APS），而是给甘特图提供
"可人工拖动 + 规则排序 + 产能提示"的数据底座：

* ``CapacityCalendar``：按工厂 / 部门 / 设备 / 班组维护工作日、班次与日可用工时；
* ``CapacityException``：节假日、加班、停机、保养等单日例外；
* ``ScheduleRun``：每次排产（手工拖动 / 规则排序 / 插单 / AI 建议）留痕，
  保存前后快照，支撑 MF-014 的"插单影响"回看与 MF-016 的 AI 建议审计。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, SimpleModel, TimestampMixin


class CapacityCalendar(AuditModel):
    """产能日历（按作用域维护）。"""

    __tablename__ = "capacity_calendar"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    #: FACTORY / DEPT / DEVICE / TEAM
    scope_type: Mapped[str] = mapped_column(String(16), default="FACTORY", index=True)
    scope_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    scope_name: Mapped[str | None] = mapped_column(String(128))
    #: 工作日：1~7（周一=1），JSON 数组
    workdays: Mapped[list | None] = mapped_column(JSON)
    #: 班次：``[{"code":"D","name":"白班","start":"08:00","end":"17:00","hours":8}]``
    shifts: Mapped[list | None] = mapped_column(JSON)
    #: 每日可用工时（未配置班次时使用）
    daily_hours: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal("8"))
    #: 是否默认日历（每种作用域最多一个默认）
    is_default: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    note: Mapped[str | None] = mapped_column(Text)


class CapacityException(SimpleModel):
    """产能例外（节假日 / 加班 / 停机 / 保养）。"""

    __tablename__ = "capacity_exception"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    calendar_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    #: FACTORY / DEPT / DEVICE / TEAM（未绑定日历时按作用域直接生效）
    scope_type: Mapped[str] = mapped_column(String(16), default="FACTORY", index=True)
    scope_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    start_date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    end_date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    #: HOLIDAY（停机）/ OVERTIME（加班）/ DOWNTIME（设备停机）/ MAINTENANCE（保养）
    kind: Mapped[str] = mapped_column(String(16), default="HOLIDAY", index=True)
    #: 生效工时（HOLIDAY 传 0），OVERTIME 传加班小时数
    hours: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal("0"))
    device_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    reason: Mapped[str | None] = mapped_column(String(255))
    note: Mapped[str | None] = mapped_column(Text)


class ScheduleRun(Base, TimestampMixin):
    """排产运行记录（手工拖动 / 规则排序 / 插单 / AI 建议）。"""

    __tablename__ = "schedule_run"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    run_no: Mapped[str | None] = mapped_column(String(64), index=True)
    #: MANUAL / EDD / PRIORITY / SPT / CHANGEOVER / INSERT / AI
    mode: Mapped[str] = mapped_column(String(16), default="MANUAL", index=True)
    rule: Mapped[str | None] = mapped_column(String(32))
    apply: Mapped[int] = mapped_column(SmallInteger, default=0)
    affected_count: Mapped[int] = mapped_column(Integer, default=0)
    overload_count: Mapped[int] = mapped_column(Integer, default=0)
    before: Mapped[list | None] = mapped_column(JSON)
    after: Mapped[list | None] = mapped_column(JSON)
    #: 建议与理由（AI/规则排序）
    suggestions: Mapped[list | None] = mapped_column(JSON)
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    operator_name: Mapped[str | None] = mapped_column(String(50))
    note: Mapped[str | None] = mapped_column(Text)


__all__ = ["CapacityCalendar", "CapacityException", "ScheduleRun"]
