"""财务：应收/应付账款、收付款单、核销明细、对账单（FN-007~015）。

设计要点
--------
* **一张表两种方向**：应收与应付共用 ``finance_invoice``，用 ``direction``
  区分 ``AR``/``AP``。二者字段完全对称（对手方 + 来源单据 + 金额 + 已核销 +
  到期日），拆两张表会让核销/账龄/对账单三套逻辑各写两遍。
* **来源单据即凭证来源**：销售出库（``SHIPMENT``）→ 应收；采购入库
  （``PURCHASE_RECEIPT``）→ 应付；退货单生成 **负数** 凭证冲减，不删原凭证，
  保证账龄与对账单口径可追溯（BR-82）。
* ``settled_amount`` 是核销累计额，``amount - settled_amount`` 即余额；
  ``status`` 由核销动作派生（OPEN/PARTIAL/SETTLED），坏账另走审批流
  （``bad_debt_status``）。
* ``finance_doc`` 是收款/付款单，``allocated_amount < amount`` 的部分即
  **预收/预付余额**（FN-014），可后续再核销。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, SimpleModel
from app.models.ext import CustomFieldMixin


class FinanceInvoice(CustomFieldMixin, AuditModel):
    """应收/应付账款凭证（一条 = 一张来源单据的分录）。"""

    __tablename__ = "finance_invoice"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    doc_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: AR=应收 / AP=应付
    direction: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    #: CUSTOMER / SUPPLIER
    partner_type: Mapped[str] = mapped_column(String(16), default="CUSTOMER", index=True)
    partner_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    partner_name: Mapped[str | None] = mapped_column(String(128))

    #: SHIPMENT / SALES_RETURN / PURCHASE_RECEIPT / PURCHASE_RETURN / MANUAL
    source_type: Mapped[str] = mapped_column(String(32), default="MANUAL", index=True)
    source_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    source_no: Mapped[str | None] = mapped_column(String(64))
    #: SO / PO / None —— 归集维度（FN-007 按客户+订单归集）
    order_type: Mapped[str | None] = mapped_column(String(8))
    order_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    order_no: Mapped[str | None] = mapped_column(String(64))

    doc_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    due_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    credit_days: Mapped[int] = mapped_column(Integer, default=0)

    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    settled_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: OPEN / PARTIAL / SETTLED / BAD_DEBT / CANCELLED
    status: Mapped[str] = mapped_column(String(20), default="OPEN", index=True)

    # ---- 坏账（FN-015：需审批）
    #: NONE / PENDING / APPROVED / REJECTED
    bad_debt_status: Mapped[str] = mapped_column(String(16), default="NONE", index=True)
    bad_debt_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    bad_debt_reason: Mapped[str | None] = mapped_column(String(255))
    bad_debt_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    bad_debt_by: Mapped[int | None] = mapped_column(BigInteger)

    #: 手工调整留痕：``[{"at": "...", "by": 1, "from": "100", "to": "90", "reason": "..."}]``
    adjust_log: Mapped[list | None] = mapped_column(JSON)
    is_auto: Mapped[int] = mapped_column(SmallInteger, default=1, index=True)


class FinanceDoc(CustomFieldMixin, AuditModel):
    """收款单 / 付款单（FN-009/FN-010）；未核销部分为预收/预付（FN-014）。"""

    __tablename__ = "finance_doc"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    doc_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: RECEIPT=收款 / PAYMENT=付款
    direction: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    partner_type: Mapped[str] = mapped_column(String(16), default="CUSTOMER", index=True)
    partner_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    partner_name: Mapped[str | None] = mapped_column(String(128))

    doc_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: 已核销金额；``amount - allocated_amount`` 为可用预收/预付余额
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: CASH/BANK/ALIPAY/WECHAT/BILL/OTHER
    method: Mapped[str] = mapped_column(String(16), default="BANK")
    bank_ref: Mapped[str | None] = mapped_column(String(64), index=True)
    #: DRAFT / CONFIRMED / CANCELLED
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    confirmed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger)
    #: 预收/预付标记（未指定核销对象时自动置 1）
    is_prepay: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)


class FinanceAllocation(SimpleModel):
    """核销明细：一笔收付款可核销多张应收/应付（FN-009）。"""

    __tablename__ = "finance_allocation"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    doc_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    doc_no: Mapped[str | None] = mapped_column(String(64))
    invoice_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    invoice_no: Mapped[str | None] = mapped_column(String(64))
    direction: Mapped[str] = mapped_column(String(8), default="AR", index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    allocated_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class StatementDoc(AuditModel):
    """对账单（FN-013）：按客户/供应商 + 期间生成，支持在线确认。"""

    __tablename__ = "statement_doc"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    statement_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: AR / AP
    direction: Mapped[str] = mapped_column(String(8), default="AR", index=True)
    partner_type: Mapped[str] = mapped_column(String(16), default="CUSTOMER")
    partner_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    partner_name: Mapped[str | None] = mapped_column(String(128))

    period_start: Mapped[dt.date | None] = mapped_column(Date, index=True)
    period_end: Mapped[dt.date | None] = mapped_column(Date, index=True)
    #: 期初应收（期末之前未结清的余额）
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: 本期新增 / 本期核销 / 期末余额
    period_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    period_settled: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    closing_balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    invoice_count: Mapped[int] = mapped_column(Integer, default=0)

    #: DRAFT / SENT / CONFIRMED / DISPUTED / CANCELLED
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    confirmed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger)
    confirm_note: Mapped[str | None] = mapped_column(String(255))
    #: 生成时的行快照，保证对账单内容不随后续核销变化（对账留痕）
    snapshot: Mapped[list | None] = mapped_column(JSON)


class StatementLine(SimpleModel):
    """对账单明细行。"""

    __tablename__ = "statement_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    statement_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    invoice_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    invoice_no: Mapped[str | None] = mapped_column(String(64))
    source_type: Mapped[str | None] = mapped_column(String(32))
    source_no: Mapped[str | None] = mapped_column(String(64))
    doc_date: Mapped[dt.date | None] = mapped_column(Date)
    due_date: Mapped[dt.date | None] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    settled_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    remark: Mapped[str | None] = mapped_column(Text)
