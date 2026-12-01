"""工程变更（RD-017~023）。

不引入完整的 BOM 版本链（那是跨模块的结构性改动），而是"变更单驱动"：
- 变更前快照落在 ``EcnLine``（逐行 old/new），审批与执行都以这份快照为准；
- 执行时克隆出一个新的 ``Bom``（+ 整套 ``BomLine``）并切换 ``is_default``，
  历史工单因为 ``WorkOrder.bom_id`` 已钉住具体 BOM 行而天然保持原版本；
- 影响分析结果快照在 ``EcnImpact``，执行后 7 天核对时重新计算并逐条比对。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, SimpleModel
from app.models.ext import CustomFieldMixin


class EcnDoc(CustomFieldMixin, AuditModel):
    __tablename__ = "ecn_doc"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ecn_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    #: BOM / ROUTE / DRAWING / MATERIAL
    change_type: Mapped[str] = mapped_column(String(16), default="BOM", index=True)
    #: CUSTOMER / INTERNAL / QUALITY / COST
    source: Mapped[str | None] = mapped_column(String(16))
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_name: Mapped[str | None] = mapped_column(String(128))
    bom_id: Mapped[int | None] = mapped_column(BigInteger)
    route_id: Mapped[int | None] = mapped_column(BigInteger)
    reason: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    #: LOW / MID / HIGH
    risk_level: Mapped[str] = mapped_column(String(16), default="MID")
    #: 生效方式：IMMEDIATE / DATE / USE_UP
    effect_mode: Mapped[str] = mapped_column(String(16), default="IMMEDIATE")
    effect_date: Mapped[dt.date | None] = mapped_column(Date)
    #: USE_UP 模式下旧料耗尽阈值（切换时写回实际可用量）
    switch_when_qty: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    status: Mapped[str] = mapped_column(String(24), default="DRAFT", index=True)
    urgent: Mapped[int] = mapped_column(Integer, default=0)
    applicant_id: Mapped[int | None] = mapped_column(BigInteger)
    applicant_name: Mapped[str | None] = mapped_column(String(50))
    submitted_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    rejected_reason: Mapped[str | None] = mapped_column(String(500))
    executed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: RD-022：执行后 N 天核对截止
    verify_due_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    #: PENDING / DONE / OVERDUE
    verify_result: Mapped[str | None] = mapped_column(String(16))
    verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 执行产物：新 BOM / 新路线
    new_bom_id: Mapped[int | None] = mapped_column(BigInteger)
    new_bom_version: Mapped[str | None] = mapped_column(String(32))
    new_route_id: Mapped[int | None] = mapped_column(BigInteger)
    #: 执行备注（含"旧料可用量/预计切换日"等决策依据）
    execute_note: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)


class EcnLine(SimpleModel):
    """变更明细：BOM 行的增改删，或工艺步骤替换。"""

    __tablename__ = "ecn_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ecn_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    #: ADD / UPDATE / DELETE
    action: Mapped[str] = mapped_column(String(12), default="UPDATE")
    material_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    material_code: Mapped[str | None] = mapped_column(String(64))
    material_name: Mapped[str | None] = mapped_column(String(128))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    unit_name: Mapped[str | None] = mapped_column(String(32))
    old_qty: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    new_qty: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    old_loss_rate: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    new_loss_rate: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    #: 换料：新料 id（旧料留在 material_id）
    new_material_id: Mapped[int | None] = mapped_column(BigInteger)
    new_material_code: Mapped[str | None] = mapped_column(String(64))
    new_material_name: Mapped[str | None] = mapped_column(String(128))
    #: 工艺变更：旧/新工序
    old_process_id: Mapped[int | None] = mapped_column(BigInteger)
    old_process_name: Mapped[str | None] = mapped_column(String(128))
    new_process_id: Mapped[int | None] = mapped_column(BigInteger)
    new_process_name: Mapped[str | None] = mapped_column(String(128))
    remark: Mapped[str | None] = mapped_column(String(255))


class EcnApproval(SimpleModel):
    """审批节点（RD-019）。节点顺序由配置决定，逐节点串行。"""

    __tablename__ = "ecn_approval"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ecn_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    #: PROCESS / PRODUCTION / BOSS
    node: Mapped[str] = mapped_column(String(16), nullable=False)
    node_name: Mapped[str | None] = mapped_column(String(32))
    #: PENDING / APPROVED / REJECTED / SKIPPED
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    approver_user_id: Mapped[int | None] = mapped_column(BigInteger)
    approver_name: Mapped[str | None] = mapped_column(String(50))
    comment: Mapped[str | None] = mapped_column(String(500))
    acted_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class EcnImpact(SimpleModel):
    """影响分析快照（RD-018）。执行后核对时重算并与本表逐条比对。"""

    __tablename__ = "ecn_impact"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ecn_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    #: WORK_ORDER / PURCHASE / STOCK / SHIPMENT
    object_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    object_id: Mapped[int | None] = mapped_column(BigInteger)
    object_no: Mapped[str | None] = mapped_column(String(64))
    product_id: Mapped[int | None] = mapped_column(BigInteger)
    product_name: Mapped[str | None] = mapped_column(String(128))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    status: Mapped[str | None] = mapped_column(String(24))
    #: 细分：NOT_ISSUED / ISSUED（工单）、REMAINING（库存）等
    stage: Mapped[str | None] = mapped_column(String(24))
    detail: Mapped[dict | None] = mapped_column(JSON)
    handled: Mapped[int] = mapped_column(Integer, default=0)
    handled_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(String(255))
