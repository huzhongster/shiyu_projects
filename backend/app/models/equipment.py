"""设备运行与保养：保养计划、点检记录、设备日报。

与 ``master.Device``（设备台账）配合使用：

* ``DeviceMaintenancePlan`` —— 周期性保养计划，到期后由 EQ-02 保养计划页提示
* ``DeviceSpotCheck`` —— 班前/班后点检记录（正常项 / 异常项 + 上报状态）
* ``DeviceDailyReport`` —— 设备日报（运行工时、停机工时、产量），支撑手工稼动率口径
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, SimpleModel


class DeviceMaintenancePlan(AuditModel):
    __tablename__ = "device_maintenance_plan"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    plan_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    device_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    device_code: Mapped[str | None] = mapped_column(String(64))
    device_name: Mapped[str | None] = mapped_column(String(128))
    #: PREVENTIVE 预防性保养 / PREDICTIVE 预测性 / CALIBRATION 校验
    kind: Mapped[str] = mapped_column(String(20), default="PREVENTIVE")
    cycle_days: Mapped[int] = mapped_column(Integer, default=30)
    plan_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    done_date: Mapped[dt.date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    # PENDING 待保养 / DONE 已完成 / OVERDUE 已逾期 / SKIPPED 已跳过
    executor_id: Mapped[int | None] = mapped_column(BigInteger)
    executor_name: Mapped[str | None] = mapped_column(String(50))
    items: Mapped[list | None] = mapped_column(JSON)  # [{"name":"润滑","result":"OK"}]
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    note: Mapped[str | None] = mapped_column(Text)


class DeviceSpotCheck(SimpleModel):
    __tablename__ = "device_spot_check"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    device_code: Mapped[str | None] = mapped_column(String(64))
    device_name: Mapped[str | None] = mapped_column(String(128))
    check_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    shift: Mapped[str] = mapped_column(String(16), default="DAY")  # DAY/NIGHT
    result: Mapped[str] = mapped_column(String(16), default="OK", index=True)  # OK/NG
    items: Mapped[list | None] = mapped_column(JSON)  # [{"name":"油位","result":"OK","note":""}]
    abnormal_desc: Mapped[str | None] = mapped_column(Text)
    #: 异常是否已上报维修（BR-EQ-020）
    reported: Mapped[int] = mapped_column(SmallInteger, default=0)
    checker_id: Mapped[int | None] = mapped_column(BigInteger)
    checker_name: Mapped[str | None] = mapped_column(String(50))
    photo_urls: Mapped[list | None] = mapped_column(JSON)


class DeviceDailyReport(SimpleModel):
    """设备日报：手工稼动率口径的数据来源。"""

    __tablename__ = "device_daily_report"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    device_code: Mapped[str | None] = mapped_column(String(64))
    device_name: Mapped[str | None] = mapped_column(String(128))
    report_date: Mapped[dt.date] = mapped_column(Date, index=True, nullable=False)
    run_minutes: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    down_minutes: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    available_minutes: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("480"))
    output_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    down_reason: Mapped[str | None] = mapped_column(String(255))
    reporter_id: Mapped[int | None] = mapped_column(BigInteger)
    reporter_name: Mapped[str | None] = mapped_column(String(50))
    note: Mapped[str | None] = mapped_column(Text)
    reported_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
