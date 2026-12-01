"""采购：采购订单、收货单、退货单。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, SimpleModel, UnitConversionMixin
from app.models.ext import CustomFieldMixin


class PurchaseOrder(CustomFieldMixin, AuditModel):
    __tablename__ = "purchase_order"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    po_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    supplier_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    supplier_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    order_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    expect_date: Mapped[dt.date | None] = mapped_column(Date)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    total_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    received_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    buyer_id: Mapped[int | None] = mapped_column(BigInteger)
    audited_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    audited_by: Mapped[int | None] = mapped_column(BigInteger)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)


class PurchaseOrderLine(UnitConversionMixin, SimpleModel):
    __tablename__ = "purchase_order_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    unit_name: Mapped[str | None] = mapped_column(String(32))
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    received_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    #: 行级关闭数量（BR-PUR-030：剩余不再收货，不计入在途）
    closed_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(24), default="NOT_EXECUTED")
    expect_date: Mapped[dt.date | None] = mapped_column(Date)


class PurchaseReceipt(AuditModel):
    __tablename__ = "purchase_receipt"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    receipt_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    po_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    po_no: Mapped[str | None] = mapped_column(String(64))
    supplier_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    supplier_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    receipt_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    total_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    stock_order_id: Mapped[int | None] = mapped_column(BigInteger)
    audited_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 审核人（BR-PUR-013：入库审核需留痕）
    audited_by: Mapped[int | None] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(Text)


class PurchaseReceiptLine(UnitConversionMixin, SimpleModel):
    __tablename__ = "purchase_receipt_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    receipt_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    po_line_id: Mapped[int | None] = mapped_column(BigInteger)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    batch_no: Mapped[str | None] = mapped_column(String(64))
    location_id: Mapped[int | None] = mapped_column(BigInteger)
    qualified_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    defect_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    #: 不良品项（BR-PUR-011）与不良处置方式 RETURN/CONCESSION/REWORK
    defect_item_id: Mapped[int | None] = mapped_column(BigInteger)
    disposal: Mapped[str | None] = mapped_column(String(16))
    #: 来料到期日（F-PLT-003）；为空时按产品保质期自动推算
    expire_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class PurchaseReturn(AuditModel):
    __tablename__ = "purchase_return"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    return_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    supplier_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    supplier_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    return_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    reason: Mapped[str | None] = mapped_column(String(255))
    total_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    stock_order_id: Mapped[int | None] = mapped_column(BigInteger)
    audited_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    audited_by: Mapped[int | None] = mapped_column(BigInteger)
    #: 来源收货单（BR-PUR-014：退货必须可追溯到原始收货单与来料批次）
    receipt_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    receipt_no: Mapped[str | None] = mapped_column(String(64))
    po_id: Mapped[int | None] = mapped_column(BigInteger)
    po_no: Mapped[str | None] = mapped_column(String(64))


class PurchaseReturnLine(UnitConversionMixin, SimpleModel):
    __tablename__ = "purchase_return_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    return_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    #: 来源收货单行，用于回溯来料批次
    receipt_line_id: Mapped[int | None] = mapped_column(BigInteger)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    batch_no: Mapped[str | None] = mapped_column(String(64))
    location_id: Mapped[int | None] = mapped_column(BigInteger)
