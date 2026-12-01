"""MRP 物料需求计划（PU-006~016）。

三张表：

* ``material_plan``：物料的计划参数（批量规则、提前期、检验天数、安全库存、
  默认供应商、参考单价）。没有参数的物料走产品档案默认值 + 系统默认规则，
  因此「零配置也能算出建议」。
* ``mrp_run``：一次运算的日志（范围/耗时/建议条数），满足 PU-015 可追溯。
* ``mrp_suggestion``：采购建议行，同供应商 + 同物料合并（PU-013），可一键转
  PO（PU-014）。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, SimpleModel


class MaterialPlan(AuditModel):
    """物料计划参数（MRP 输入，可按物料覆盖）。"""

    __tablename__ = "material_plan"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    warehouse_name: Mapped[str | None] = mapped_column(String(64))

    #: L4L 按需 / FIXED 固定批量 / MOQ 最小起订 / MULTIPLE 倍数取整 / COVER_DAYS 覆盖天数
    lot_rule: Mapped[str] = mapped_column(String(16), default="L4L", index=True)
    #: 固定批量（FIXED 时的批量、MOQ 时的最小量、MULTIPLE 时的倍数）
    lot_size: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    min_order_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    #: 覆盖天数（COVER_DAYS），按未来 N 天的毛需求汇总下单
    cover_days: Mapped[int] = mapped_column(Integer, default=0)
    #: 采购提前期（天）+ 来料检验天数，用于倒推建议下单日（PU-011）
    lead_time_days: Mapped[int] = mapped_column(Integer, default=0)
    inspection_days: Mapped[int] = mapped_column(Integer, default=0)
    safety_stock: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    supplier_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    supplier_name: Mapped[str | None] = mapped_column(String(128))
    ref_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", index=True)


class MrpRun(AuditModel):
    """MRP 运算日志（PU-015）。"""

    __tablename__ = "mrp_run"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: ALL_ORDERS 全部订单 / SELECTED_ORDERS 选定订单 / SELECTED_MATERIALS 选定物料
    scope: Mapped[str] = mapped_column(String(24), default="ALL_ORDERS", index=True)
    source_ids: Mapped[list | None] = mapped_column(JSON)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    order_count: Mapped[int] = mapped_column(Integer, default=0)
    material_count: Mapped[int] = mapped_column(Integer, default=0)
    suggestion_count: Mapped[int] = mapped_column(Integer, default=0)
    overdue_count: Mapped[int] = mapped_column(Integer, default=0)
    #: RUNNING / COMPLETED / FAILED
    status: Mapped[str] = mapped_column(String(16), default="RUNNING", index=True)
    #: 计算过程留痕：BOM 层级、低层码、逐层净需求
    trace: Mapped[list | None] = mapped_column(JSON)
    error_message: Mapped[str | None] = mapped_column(Text)
    is_simulation: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    operator_name: Mapped[str | None] = mapped_column(String(50))


class MrpSuggestion(SimpleModel):
    """采购建议（PU-012/013/014）。"""

    __tablename__ = "mrp_suggestion"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    #: BOM 低层码（PU-008）：1 = 成品层，2 = 一级子件…
    level: Mapped[int] = mapped_column(Integer, default=1, index=True)

    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    unit_name: Mapped[str | None] = mapped_column(String(32))

    gross_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    on_hand_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    in_transit_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    wip_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    allocated_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    safety_stock: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    net_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    suggest_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    lot_rule: Mapped[str] = mapped_column(String(16), default="L4L")

    need_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    suggest_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    is_overdue: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    lead_time_days: Mapped[int] = mapped_column(Integer, default=0)

    supplier_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    supplier_name: Mapped[str | None] = mapped_column(String(128))
    ref_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))

    #: 来源订单（PU-012 需展示来源，PU-013 支持按订单拆分）
    sources: Mapped[list | None] = mapped_column(JSON)
    #: OPEN / CONVERTED / IGNORED
    status: Mapped[str] = mapped_column(String(16), default="OPEN", index=True)
    po_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    po_no: Mapped[str | None] = mapped_column(String(64))
