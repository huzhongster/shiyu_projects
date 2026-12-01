"""报价链（SM-005~014 / AI-023~028）。

设计要点：
- 报价单是**销售侧的机会单据**，未成交前不占用库存、不产生应收，因此不复用
  ``SalesOrder``；转单成功后通过 ``SalesOrder.source_quote_id`` 建立单向追溯。
- 版本不做完整 Chain，只用 ``version_group`` + ``is_final``：同组内仅一张终版，
  其余为历史版本（与 SOP 的 ``version_group`` 思路一致，但不带有效期区间）。
- 成本测算明细独立成表 ``QuotationCostLine``，因为同一报价可能被反复重算，
  且每条成本需要保留「来源」与「是否人工覆盖」以便复现（SM-014 解释依据）。
- 历史价引用 ``QuotationPriceRef`` 是**快照**：报价当时的参照价后续不会随订单一
  起变化，避免"事后改单导致历史报价依据被篡改"。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, SimpleModel
from app.models.ext import CustomFieldMixin


class Quotation(CustomFieldMixin, AuditModel):
    """报价单（SM-005 / SM-009 / SM-010 / SM-013）。"""

    __tablename__ = "quotation"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    quote_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: 客户询价单号（SM-005：询价不单独建单，作为报价单字段承载）
    inquiry_no: Mapped[str | None] = mapped_column(String(64), index=True)
    customer_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    customer_name: Mapped[str | None] = mapped_column(String(128))
    #: DRAFT / PENDING_AUDIT / AUDITED / REJECTED / PARTIALLY_EXECUTED / CLOSED /
    #: CANCELLED / EXPIRED（前 7 个复用 biz_doc 状态机）
    status: Mapped[str] = mapped_column(String(24), default="DRAFT", index=True)
    #: 版本链：同组内仅一张 is_final=1
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    version_group: Mapped[str | None] = mapped_column(String(64), index=True)
    is_final: Mapped[int] = mapped_column(Integer, default=1)
    valid_from: Mapped[dt.date | None] = mapped_column(Date)
    valid_until: Mapped[dt.date | None] = mapped_column(Date, index=True)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("0"))
    total_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    cost_total: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: 毛利率恒按售价口径：(price - cost) / price（BR-39）
    gross_margin: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("0"))
    min_margin_rate: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("0"))
    #: 价格来源摘要：PRICE_LIST / MANUAL / MIXED
    price_source: Mapped[str | None] = mapped_column(String(16))
    applicant_id: Mapped[int | None] = mapped_column(BigInteger)
    applicant_name: Mapped[str | None] = mapped_column(String(50))
    audited_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    audited_by: Mapped[int | None] = mapped_column(BigInteger)
    rejected_reason: Mapped[str | None] = mapped_column(String(500))
    #: 转单结果（SM-010）
    converted_order_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    converted_order_no: Mapped[str | None] = mapped_column(String(64))
    converted_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 已生成正式订单后锁定，禁止再改（SM-013）
    locked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: AI 解释的依据快照（SM-014 / AI-023~028），含降级标记
    ai_basis: Mapped[dict | None] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(Text)


class QuotationLine(SimpleModel):
    __tablename__ = "quotation_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    quote_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    #: 允许为空：新品报价时产品尚未建档（SM-008 临时产品行）
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    spec: Mapped[str | None] = mapped_column(String(255))
    is_temp_product: Mapped[int] = mapped_column(Integer, default=0)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    unit_name: Mapped[str | None] = mapped_column(String(32))
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    cost_unit: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    cost_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    gross_margin: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("0"))
    #: 交期承诺（SM-011：按 BOM 最长采购周期 + 工序工时推算）
    lead_days: Mapped[int | None] = mapped_column(Integer)
    delivery_date: Mapped[dt.date | None] = mapped_column(Date)
    #: 表面处理/包装/运费等报价选项快照
    process_options: Mapped[dict | None] = mapped_column(JSON)
    #: 命中的价目表行（可追溯 SM-006 的取价依据）
    price_list_id: Mapped[int | None] = mapped_column(BigInteger)
    price_list_line_id: Mapped[int | None] = mapped_column(BigInteger)
    remark: Mapped[str | None] = mapped_column(String(255))


class QuotationCostLine(SimpleModel):
    """成本构成明细（SM-006 / SM-007 / SM-014）。"""

    __tablename__ = "quotation_cost_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    quote_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    #: 为空表示整单公共成本（如运费、整单包装）
    line_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    category: Mapped[str] = mapped_column(String(16), default="MATERIAL", index=True)
    item_name: Mapped[str | None] = mapped_column(String(128))
    item_code: Mapped[str | None] = mapped_column(String(64))
    spec: Mapped[str | None] = mapped_column(String(255))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    unit: Mapped[str | None] = mapped_column(String(32))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: 单价来源：PURCHASE / STOCK_AVG / STD_COST / PRICE_CONFIG / DEFAULT_RATE /
    #: OUTSOURCE_HIS / MANUAL
    source: Mapped[str | None] = mapped_column(String(24))
    #: 人工覆盖后重算不再覆盖该行
    is_manual: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str | None] = mapped_column(String(255))


class QuotationPriceRef(SimpleModel):
    """历史价快照（SM-007：报价时的参照价，事后不随源单据变化）。"""

    __tablename__ = "quotation_price_ref"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    quote_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    line_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    #: SALES_ORDER / QUOTATION
    ref_type: Mapped[str] = mapped_column(String(16), nullable=False)
    ref_id: Mapped[int | None] = mapped_column(BigInteger)
    ref_no: Mapped[str | None] = mapped_column(String(64))
    ref_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    ref_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    ref_date: Mapped[dt.date | None] = mapped_column(Date)
    customer_name: Mapped[str | None] = mapped_column(String(128))
    #: 0~1，1 表示同客户同产品
    similarity: Mapped[Decimal] = mapped_column(Numeric(5, 4), default=Decimal("0"))
