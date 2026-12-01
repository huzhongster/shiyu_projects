"""销售：销售订单、发货单、销售退货单。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import BigInteger, Date, DateTime, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, SimpleModel, UnitConversionMixin
from app.models.ext import CustomFieldMixin


class SalesOrder(CustomFieldMixin, AuditModel):
    __tablename__ = "sales_order"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    so_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    customer_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    customer_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    order_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    delivery_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    total_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    shipped_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    salesman_id: Mapped[int | None] = mapped_column(BigInteger)
    audited_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    audited_by: Mapped[int | None] = mapped_column(BigInteger)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    address: Mapped[str | None] = mapped_column(String(255))
    #: 报价转单来源（SM-010）：非空表示本单由报价单转来，可追溯成交价依据
    source_quote_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    source_quote_no: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)


class SalesOrderLine(UnitConversionMixin, SimpleModel):
    __tablename__ = "sales_order_line"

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
    shipped_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(24), default="OPEN")
    delivery_date: Mapped[dt.date | None] = mapped_column(Date)
    is_make_to_order: Mapped[int] = mapped_column(Integer, default=0)


class Shipment(AuditModel):
    __tablename__ = "shipment"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    shipment_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    so_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    so_no: Mapped[str | None] = mapped_column(String(64))
    customer_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    customer_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    shipment_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    total_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    stock_order_id: Mapped[int | None] = mapped_column(BigInteger)
    logistics_no: Mapped[str | None] = mapped_column(String(64))
    carrier: Mapped[str | None] = mapped_column(String(32))
    contact_name: Mapped[str | None] = mapped_column(String(50))
    contact_phone: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(String(255))
    audited_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    audited_by: Mapped[int | None] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(Text)


class ShipmentLine(UnitConversionMixin, SimpleModel):
    __tablename__ = "shipment_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    shipment_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    so_line_id: Mapped[int | None] = mapped_column(BigInteger)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    batch_no: Mapped[str | None] = mapped_column(String(64))
    location_id: Mapped[int | None] = mapped_column(BigInteger)


class SalesReturn(AuditModel):
    __tablename__ = "sales_return"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    return_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    customer_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    customer_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    return_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    reason: Mapped[str | None] = mapped_column(String(255))
    total_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    stock_order_id: Mapped[int | None] = mapped_column(BigInteger)
    source_shipment_id: Mapped[int | None] = mapped_column(BigInteger)
    source_shipment_no: Mapped[str | None] = mapped_column(String(64))
    is_rework: Mapped[int] = mapped_column(Integer, default=0)
    audited_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    audited_by: Mapped[int | None] = mapped_column(BigInteger)


class SalesReturnLine(UnitConversionMixin, SimpleModel):
    __tablename__ = "sales_return_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    return_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    batch_no: Mapped[str | None] = mapped_column(String(64))
    location_id: Mapped[int | None] = mapped_column(BigInteger)
