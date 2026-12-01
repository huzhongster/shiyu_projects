"""库存：出入库单、库存流水、结存、盘点、批次/序列号、预留、预警。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    AuditModel,
    Base,
    LogModel,
    RemarkMixin,
    SimpleModel,
    TimestampMixin,
    UnitConversionMixin,
)
from app.models.ext import CustomFieldMixin


class StockOrder(CustomFieldMixin, AuditModel):
    __tablename__ = "stock_order"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    order_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # IN/OUT/TRANSFER/ADJUST
    biz_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    warehouse_name: Mapped[str | None] = mapped_column(String(64))
    to_warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    to_warehouse_name: Mapped[str | None] = mapped_column(String(64))
    partner_id: Mapped[int | None] = mapped_column(BigInteger)
    partner_name: Mapped[str | None] = mapped_column(String(128))
    src_doc_type: Mapped[str | None] = mapped_column(String(32))
    src_doc_id: Mapped[int | None] = mapped_column(BigInteger)
    src_doc_no: Mapped[str | None] = mapped_column(String(64))
    wo_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    total_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    confirmed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger)
    voided_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    void_reason: Mapped[str | None] = mapped_column(String(255))
    #: 已过保质期仍要出库时的书面原因（F-PLT-003，留痕审计）
    expiry_override_reason: Mapped[str | None] = mapped_column(String(255))
    #: 智能选批策略（WM-019）：本单覆盖产品的 pick_policy；NONE 表示按产品配置
    pick_policy: Mapped[str | None] = mapped_column(String(16))
    #: 选批结果摘要（为每个明细行推荐的批次列表快照）
    pick_result: Mapped[dict | None] = mapped_column(JSON)


class StockOrderLine(UnitConversionMixin, SimpleModel):
    __tablename__ = "stock_order_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    unit_name: Mapped[str | None] = mapped_column(String(32))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    to_warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    location_id: Mapped[int | None] = mapped_column(BigInteger)
    to_location_id: Mapped[int | None] = mapped_column(BigInteger)
    batch_no: Mapped[str | None] = mapped_column(String(64), index=True)
    serial_nos: Mapped[list | None] = mapped_column(JSON)
    src_line_id: Mapped[int | None] = mapped_column(BigInteger)
    #: 到期日（F-PLT-003）：显式传入优先，否则按产品保质期推算
    expire_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class StockTxn(UnitConversionMixin, LogModel):
    """库存流水（只增不改，无 version / is_deleted）。"""

    __tablename__ = "stock_txn"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    txn_no: Mapped[str | None] = mapped_column(String(64), index=True)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    warehouse_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    location_id: Mapped[int | None] = mapped_column(BigInteger)
    batch_no: Mapped[str | None] = mapped_column(String(64), index=True)
    direction: Mapped[int] = mapped_column(SmallInteger, nullable=False)  # +1 入 / -1 出
    #: 恒为主单位数量（BR-PLT-020）；辅单位原值见 input_qty / input_unit_id
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)  # 恒为正，方向由 direction 表示
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    unit_name: Mapped[str | None] = mapped_column(String(32))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    biz_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    biz_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    biz_no: Mapped[str | None] = mapped_column(String(64))
    biz_line_id: Mapped[int | None] = mapped_column(BigInteger)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    occurred_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.now, index=True)
    remark: Mapped[str | None] = mapped_column(String(255))


class StockBalance(Base, TimestampMixin):
    __tablename__ = "stock_balance"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    location_id: Mapped[int | None] = mapped_column(BigInteger, default=0)
    batch_no: Mapped[str | None] = mapped_column(String(64), default="")
    #: 结存数量一律为主单位（BR-PLT-020）；本列是产品主单位的快照，便于审计比对
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    locked_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    avg_cost: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("0"))
    version: Mapped[int] = mapped_column(Integer, default=1)


class Batch(Base, TimestampMixin):
    __tablename__ = "batch"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    batch_no: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    wo_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    produced_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    expire_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: ACTIVE / LOCKED（QC 未放行）/ EXHAUSTED
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    #: 质检结论（QM-010 / QM-022）：PENDING 待检 / QUALIFIED 合格 / UNQUALIFIED 不合格 /
    #: CONCESSION 让步接收 / NA 免检
    qc_status: Mapped[str] = mapped_column(String(16), default="QUALIFIED", index=True)
    #: 效期分级锁定（WM-022）：锁定后不可出库，必须解除或让步
    lock_reason: Mapped[str | None] = mapped_column(String(255))
    locked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    locked_by: Mapped[int | None] = mapped_column(BigInteger)
    lock_source: Mapped[str | None] = mapped_column(String(16))  # EXPIRY/QC/CONCESSION/MANUAL


class SerialNo(Base, TimestampMixin):
    __tablename__ = "serial_no"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    serial_no: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    batch_no: Mapped[str | None] = mapped_column(String(64))
    wo_id: Mapped[int | None] = mapped_column(BigInteger)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="IN_STOCK")


class StockAllocation(SimpleModel):
    """库存预留（销售订单占用等）。"""

    __tablename__ = "stock_allocation"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    biz_type: Mapped[str] = mapped_column(String(32), default="SALES_OUT")
    biz_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")  # ACTIVE/RELEASED/CONSUMED


class StocktakeOrder(AuditModel):
    __tablename__ = "stocktake_order"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    st_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)  # DRAFT/COUNTING/DONE/VOID
    count_mode: Mapped[str] = mapped_column(String(16), default="FULL")  # FULL/PARTIAL/BY_PRODUCT
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    line_count: Mapped[int] = mapped_column(Integer, default=0)
    diff_count: Mapped[int] = mapped_column(Integer, default=0)
    profit_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    loss_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))


class StocktakeLine(SimpleModel):
    __tablename__ = "stocktake_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    stocktake_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    warehouse_id: Mapped[int] = mapped_column(BigInteger, index=True)
    location_id: Mapped[int | None] = mapped_column(BigInteger)
    batch_no: Mapped[str | None] = mapped_column(String(64))
    book_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    count_qty: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    diff_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    avg_cost: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("0"))
    counted_by: Mapped[int | None] = mapped_column(BigInteger)
    counted_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class InventoryAlert(Base, TimestampMixin):
    __tablename__ = "inventory_alert"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    alert_type: Mapped[str] = mapped_column(String(20), default="BELOW_SAFETY", index=True)
    threshold: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    current_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    level: Mapped[str] = mapped_column(String(16), default="WARN")
    status: Mapped[str] = mapped_column(String(16), default="OPEN", index=True)
    handled_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)


__all__ = [
    "StockOrder",
    "StockOrderLine",
    "StockTxn",
    "StockBalance",
    "Batch",
    "SerialNo",
    "StockAllocation",
    "StocktakeOrder",
    "StocktakeLine",
    "InventoryAlert",
    "RemarkMixin",
]
