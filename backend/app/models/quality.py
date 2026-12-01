"""质量追溯：不良记录、返工单、检验单、检验模板。

状态约定（对齐 ``prd/08_PRD_质量追溯与设备.md``）：

* 不良记录 ``status``：``OPEN`` 待处理 / ``HANDLING`` 处理中 / ``CLOSED`` 已关闭 / ``VOID`` 已作废
* 返工单 ``status``：``PENDING`` / ``IN_PROGRESS`` / ``COMPLETED`` / ``SCRAPPED``
* 检验单 ``status``：``DRAFT`` 草稿 / ``ARCHIVED`` 已归档 / ``VOID`` 已作废

作废一律不物理删除（BR-QC-004），保留 ``voided_at`` / ``void_reason`` / ``voided_by`` 审计痕迹。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, SimpleModel


class DefectRecord(AuditModel):
    __tablename__ = "defect_record"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    wo_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    wo_no: Mapped[str | None] = mapped_column(String(64))
    task_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    report_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    process_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    process_name: Mapped[str | None] = mapped_column(String(128))
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_name: Mapped[str | None] = mapped_column(String(128))
    defect_item_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    defect_item_name: Mapped[str | None] = mapped_column(String(128))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    responsibility: Mapped[str | None] = mapped_column(String(32))
    handler_employee_id: Mapped[int | None] = mapped_column(BigInteger)
    handler_name: Mapped[str | None] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(16), default="OPEN", index=True)
    handling: Mapped[str | None] = mapped_column(String(32))  # REWORK/SCRAP/CONCESSION/RETURN
    handled_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)

    # ---- 来源与发现（BR-QC-001 / BR-QC-002）
    source: Mapped[str] = mapped_column(String(16), default="REPORT", index=True)  # REPORT/MANUAL/REWORK
    finder_id: Mapped[int | None] = mapped_column(BigInteger)  # employee.id
    finder_name: Mapped[str | None] = mapped_column(String(50))
    occurred_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    photo_urls: Mapped[list | None] = mapped_column(JSON)

    # ---- 作废留痕（BR-QC-004）
    voided_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    void_reason: Mapped[str | None] = mapped_column(String(255))
    voided_by: Mapped[int | None] = mapped_column(BigInteger)


class ReworkProcess(SimpleModel):
    """返工多工序拆分（BR-QC-011）：一张返工单可拆成多道返工工序。"""

    __tablename__ = "rework_process"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    rework_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    process_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    process_name: Mapped[str | None] = mapped_column(String(128))
    plan_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    done_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    operator_name: Mapped[str | None] = mapped_column(String(50))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(String(255))


class ReworkOrder(AuditModel):
    __tablename__ = "rework_order"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    rw_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    defect_record_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    wo_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    wo_no: Mapped[str | None] = mapped_column(String(64))
    task_id: Mapped[int | None] = mapped_column(BigInteger)
    process_id: Mapped[int | None] = mapped_column(BigInteger)
    process_name: Mapped[str | None] = mapped_column(String(128))
    product_id: Mapped[int | None] = mapped_column(BigInteger)
    product_name: Mapped[str | None] = mapped_column(String(128))
    defect_item_name: Mapped[str | None] = mapped_column(String(128))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    done_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    assignee_employee_id: Mapped[int | None] = mapped_column(BigInteger)
    assignee_name: Mapped[str | None] = mapped_column(String(50))
    reason: Mapped[str | None] = mapped_column(String(255))
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    scrap_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    scrap_reason: Mapped[str | None] = mapped_column(String(255))

    # ---- 计划与成本（BR-QC-012）
    plan_finish_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    owner_process_id: Mapped[int | None] = mapped_column(BigInteger)  # 返工责任工序
    hours: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))

    # ---- 返工回填（BR-QC-010）：完成后是否已回填为一条 source=REWORK 的报工单
    backfilled: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    backfilled_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    backfill_report_id: Mapped[int | None] = mapped_column(BigInteger)


class InspectionTemplate(AuditModel):
    """检验模板：定义一套常用检验项组合，减少重复录入。"""

    __tablename__ = "inspection_template"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    type: Mapped[str] = mapped_column(String(20), default="IPQC", index=True)  # IQC/IPQC/FQC/OQC
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_name: Mapped[str | None] = mapped_column(String(128))
    process_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    process_name: Mapped[str | None] = mapped_column(String(128))
    sample_rule: Mapped[str | None] = mapped_column(String(64))  # 抽样规则，如 "GB2828 一般II"
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    note: Mapped[str | None] = mapped_column(Text)


class InspectionTemplateItem(SimpleModel):
    __tablename__ = "inspection_template_item"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    template_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    item_name: Mapped[str] = mapped_column(String(128), nullable=False)
    method: Mapped[str | None] = mapped_column(String(64))  # 目测/卡尺/千分尺
    standard: Mapped[str | None] = mapped_column(String(128))
    min_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    max_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    is_key: Mapped[int] = mapped_column(SmallInteger, default=0)


class Inspection(AuditModel):
    __tablename__ = "inspection"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ins_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(20), default="PROCESS")  # IQC/IPQC/FQC/OQC
    status: Mapped[str] = mapped_column(String(16), default="ARCHIVED", index=True)  # DRAFT/ARCHIVED/VOID
    wo_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    wo_no: Mapped[str | None] = mapped_column(String(64))
    task_id: Mapped[int | None] = mapped_column(BigInteger)
    process_id: Mapped[int | None] = mapped_column(BigInteger)
    process_name: Mapped[str | None] = mapped_column(String(128))
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_name: Mapped[str | None] = mapped_column(String(128))
    batch_no: Mapped[str | None] = mapped_column(String(64))
    sample_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    defect_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    qualified_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    result: Mapped[str] = mapped_column(String(16), default="PASS", index=True)
    disposal: Mapped[str | None] = mapped_column(String(32))  # ACCEPT/REJECT/SORT/SCRAP
    disposition_note: Mapped[str | None] = mapped_column(Text)
    inspector_id: Mapped[int | None] = mapped_column(BigInteger)
    inspector_name: Mapped[str | None] = mapped_column(String(50))
    inspected_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    items: Mapped[list | None] = mapped_column(JSON)
    attachment_urls: Mapped[list | None] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(Text)

    # ---- 模板与来源单据（BR-QC-020 / BR-QC-021）
    template_id: Mapped[int | None] = mapped_column(BigInteger)
    receipt_id: Mapped[int | None] = mapped_column(BigInteger)  # IQC 关联采购收货单
    receipt_no: Mapped[str | None] = mapped_column(String(64))
    shipment_id: Mapped[int | None] = mapped_column(BigInteger, index=True)  # OQC 关联发货单
    shipment_no: Mapped[str | None] = mapped_column(String(64))
    voided_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    void_reason: Mapped[str | None] = mapped_column(String(255))
    voided_by: Mapped[int | None] = mapped_column(BigInteger)

    # ---- AQL 抽样与卡点（QM-003 / QM-008 / QM-010 / QM-011）
    #: 批量（本次送检总数），与 sample_qty 区分：lot_size 是判定基数
    lot_size: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    sampling_plan_id: Mapped[int | None] = mapped_column(BigInteger)
    sampling_level: Mapped[str | None] = mapped_column(String(16))  # I/II/III/AQL/FULL
    aql: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    sample_size: Mapped[int | None] = mapped_column(Integer)
    ac: Mapped[int | None] = mapped_column(Integer)
    re: Mapped[int | None] = mapped_column(Integer)
    #: AUTO（抽样自动判定）/ MANUAL（人工判定）/ CONCESSION（让步接收）
    judgement_source: Mapped[str] = mapped_column(String(16), default="MANUAL")
    #: 卡点环节：NONE/IQC/FQC/OQC/FIRST
    gate_scope: Mapped[str | None] = mapped_column(String(16), index=True)
    #: 卡点被强制放行时的理由（BR-QC-030）
    gate_override_reason: Mapped[str | None] = mapped_column(String(255))
    gate_override_by: Mapped[int | None] = mapped_column(BigInteger)
    #: 让步接收单
    concession_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    #: 关键项（CTQ）不合格即判 FAIL，不参与计数判定
    key_failed: Mapped[int] = mapped_column(SmallInteger, default=0)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class SamplingPlan(AuditModel):
    """抽样方案（QM-003）：GB/T 2828.1 一般检验水平 + AQL 的常用组合。

    ``level`` 为 ``I`` / ``II`` / ``III`` 时按一般检验水平查表；为 ``AQL``
    时按 AQL 优先；为 ``FULL`` 表示全检；``FIXED`` 表示固定抽样数（用
    ``fixed_sample_size``）。
    """

    __tablename__ = "sampling_plan"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    #: IQC/IPQC/FQC/OQC/GENERAL
    scope: Mapped[str] = mapped_column(String(16), default="GENERAL", index=True)
    level: Mapped[str] = mapped_column(String(16), default="II")
    aql: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("1.0"))
    #: 致命缺陷 AQL（关键项），为空则用 aql
    aql_critical: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    fixed_sample_size: Mapped[int | None] = mapped_column(Integer)
    #: 破坏性检验：抽样数受此上限约束
    max_sample_size: Mapped[int | None] = mapped_column(Integer)
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_category: Mapped[str | None] = mapped_column(String(16))  # FG/SFG/RM
    is_default: Mapped[int] = mapped_column(SmallInteger, default=0)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", index=True)
    note: Mapped[str | None] = mapped_column(Text)


class ConcessionOrder(AuditModel):
    """让步接收单（QM-021）：不合格品在技术+客户两段确认后放行。"""

    __tablename__ = "concession_order"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    concession_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: 来源：IQC/FQC/OQC/REWORK/CUSTOMER
    source: Mapped[str] = mapped_column(String(16), default="IQC", index=True)
    inspection_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    ins_no: Mapped[str | None] = mapped_column(String(64))
    receipt_id: Mapped[int | None] = mapped_column(BigInteger)
    wo_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    wo_no: Mapped[str | None] = mapped_column(String(64))
    shipment_id: Mapped[int | None] = mapped_column(BigInteger)
    shipment_no: Mapped[str | None] = mapped_column(String(64))
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    batch_no: Mapped[str | None] = mapped_column(String(64))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    defect_desc: Mapped[str | None] = mapped_column(Text)
    #: 偏离程度：MINOR / MAJOR / CRITICAL
    severity: Mapped[str] = mapped_column(String(16), default="MINOR")
    #: 让价/扣款金额（客户接受让步时的补偿）
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    #: 三段式审批：TECH（技术评估）→ CUSTOMER（客户确认，内部变更可为 SKIPPED）→ ARCHIVE
    #: 状态：DRAFT/PENDING_TECH/TECH_REJECTED/PENDING_CUSTOMER/CUSTOMER_REJECTED/
    #:       APPROVED/REJECTED/CLOSED/CANCELLED
    status: Mapped[str] = mapped_column(String(24), default="DRAFT", index=True)
    tech_user_id: Mapped[int | None] = mapped_column(BigInteger)
    tech_user_name: Mapped[str | None] = mapped_column(String(50))
    tech_comment: Mapped[str | None] = mapped_column(String(500))
    tech_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    customer_contact: Mapped[str | None] = mapped_column(String(128))
    customer_comment: Mapped[str | None] = mapped_column(String(500))
    customer_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 客户确认凭证（邮件/书面回传附件）
    customer_evidence: Mapped[list | None] = mapped_column(JSON)
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    approved_by: Mapped[int | None] = mapped_column(BigInteger)
    valid_until: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 实际放行数量与批次解锁结果
    released_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    released_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)


class TraceLink(SimpleModel):
    """追溯链：报工/入库/出库之间的关联（简化实现，按需扩展）。"""

    __tablename__ = "trace_link"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    batch_no: Mapped[str | None] = mapped_column(String(64), index=True)
    src_type: Mapped[str] = mapped_column(String(32))
    src_id: Mapped[int] = mapped_column(BigInteger)
    dst_type: Mapped[str] = mapped_column(String(32))
    dst_id: Mapped[int] = mapped_column(BigInteger)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    level: Mapped[int] = mapped_column(Integer, default=1)
    is_reverse: Mapped[int] = mapped_column(SmallInteger, default=0)


class ScrapOrder(AuditModel):
    """独立报废单（MF-032 / QM-020）。

    与「不良记录直接改库存」不同，报废单是**可审计的单据**：
    草稿 → 待审批 → 已批准 → 已出库，驳回后可再提交。
    金额 ``amount = qty × unit_cost``，是质量成本（报废损失）的取数口径。
    """

    __tablename__ = "scrap_order"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scrap_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    wo_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    wo_no: Mapped[str | None] = mapped_column(String(64))
    task_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    process_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    process_name: Mapped[str | None] = mapped_column(String(128))
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_code: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(128))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    unit_name: Mapped[str | None] = mapped_column(String(32))
    batch_no: Mapped[str | None] = mapped_column(String(64), index=True)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    warehouse_name: Mapped[str | None] = mapped_column(String(128))
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    defect_item_id: Mapped[int | None] = mapped_column(BigInteger)
    defect_item_name: Mapped[str | None] = mapped_column(String(128))
    defect_record_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    reason: Mapped[str | None] = mapped_column(String(255))
    responsibility: Mapped[str | None] = mapped_column(String(32))  # SELF/SUPPLIER/CUSTOMER
    status: Mapped[str] = mapped_column(String(20), default="DRAFT", index=True)
    apply_user_id: Mapped[int | None] = mapped_column(BigInteger)
    apply_name: Mapped[str | None] = mapped_column(String(50))
    approved_by: Mapped[int | None] = mapped_column(BigInteger)
    approved_name: Mapped[str | None] = mapped_column(String(50))
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    reject_reason: Mapped[str | None] = mapped_column(String(255))
    executed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    stock_order_id: Mapped[int | None] = mapped_column(BigInteger)
    stock_order_no: Mapped[str | None] = mapped_column(String(64))
    cancel_reason: Mapped[str | None] = mapped_column(String(255))
