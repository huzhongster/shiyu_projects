"""订单成本与毛利（FN-016~023）。

归集口径（BR-82）：**工单是成本归集单元**，销售订单毛利 = 该订单下所有工单的
成本汇总 + 外协 + 分摊费用，收入取该订单的实际发货金额。

数据分三层：

* ``cost_collect``：明细层，一行 = 一张领料单/一笔报工/一张外协单/一笔分摊，
  由 ``CostService.collect`` 按来源单据**重算覆盖**（幂等），是下钻的数据源；
* ``cost_snapshot``：快照层，订单完工时冻结（FN-021），后续采购价/工时费率
  变动不再影响历史毛利；
* ``cost_overhead_rule``：规则层，制造费用按工时/产量/材料成本三种基准分摊
  （FN-019）。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, SimpleModel


class CostCollect(SimpleModel):
    """成本归集明细（明细层，可下钻到来源单据）。"""

    __tablename__ = "cost_collect"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    wo_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    wo_no: Mapped[str | None] = mapped_column(String(64))
    so_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    so_no: Mapped[str | None] = mapped_column(String(64))
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))

    #: MATERIAL 材料 / LABOR 加工 / OUTSOURCE 外协 / OVERHEAD 制造费用 / SCRAP 报废损失
    cost_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    #: STOCK_ORDER / WORK_REPORT / OUTSOURCE_ORDER / ALLOCATION / SCRAP_ORDER
    ref_type: Mapped[str | None] = mapped_column(String(32), index=True)
    ref_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    ref_no: Mapped[str | None] = mapped_column(String(64))
    occur_date: Mapped[dt.date | None] = mapped_column(Date, index=True)

    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: 单价来源：AVG_COST 移动加权 / PIECE_RATE 计件 / HOURLY_RATE 工时费率 /
    #: OUTSOURCE_PRICE 外协单价 / ALLOCATED 分摊
    price_source: Mapped[str | None] = mapped_column(String(24))


class CostSnapshot(AuditModel):
    """订单成本快照（FN-021）：完工即冻结，历史毛利不受后续价格变动影响。"""

    __tablename__ = "cost_snapshot"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    snapshot_no: Mapped[str | None] = mapped_column(String(64), index=True)
    so_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    so_no: Mapped[str | None] = mapped_column(String(64))
    customer_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    customer_name: Mapped[str | None] = mapped_column(String(128))

    revenue: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    material_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    labor_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    outsource_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    overhead_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    scrap_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    total_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    gross_profit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: 毛利率百分比（保留 2 位，如 32.15 表示 32.15%）
    gross_margin: Mapped[Decimal] = mapped_column(Numeric(9, 2), default=Decimal("0"))
    #: 亏损标记（FN-022）：毛利率 < 阈值
    is_loss: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    margin_threshold: Mapped[Decimal] = mapped_column(Numeric(9, 2), default=Decimal("0"))

    #: DRAFT 预计 / FROZEN 已冻结
    status: Mapped[str] = mapped_column(String(16), default="DRAFT", index=True)
    frozen_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 冻结时的明细快照，供历史下钻（FN-023）
    detail: Mapped[list | None] = mapped_column(JSON)
    work_order_count: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str | None] = mapped_column(Text)


class CostOverheadRule(AuditModel):
    """制造费用分摊规则（FN-019）：基准 + 费率，按工单计算分摊额。"""

    __tablename__ = "cost_overhead_rule"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    rule_no: Mapped[str | None] = mapped_column(String(64), index=True)
    rule_name: Mapped[str] = mapped_column(String(64), nullable=False)
    #: LABOR_HOURS 按工时 / OUTPUT_QTY 按产量 / MATERIAL_COST 按材料成本
    basis: Mapped[str] = mapped_column(String(24), default="LABOR_HOURS", index=True)
    #: 费率：按工时=元/小时，按产量=元/件，按材料成本=百分比
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("0"))
    #: 期间（yyyy-MM），为空表示长期有效
    period: Mapped[str | None] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", index=True)
