"""基础资料：计量单位、产品、BOM、工序、工艺路线、仓库库位、客户、供应商、员工、计价方案。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, RemarkMixin, SimpleModel, TimestampMixin
from app.models.ext import CustomFieldMixin


# --------------------------------------------------------------------------- 计量单位
class Unit(AuditModel):
    __tablename__ = "unit"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    dimension: Mapped[str] = mapped_column(String(16), default="COUNT")  # COUNT/WEIGHT/LENGTH/AREA/TIME
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("1"))  # 相对基准单位换算率
    base_unit_id: Mapped[int | None] = mapped_column(BigInteger)
    decimal_places: Mapped[int] = mapped_column(Integer, default=0)
    is_base: Mapped[int] = mapped_column(SmallInteger, default=0)
    #: FIXED 固定换算 / FLOAT 浮动换算（如「卷」按实际米数录入，BR-PLT-022 只拒跨类别）
    convert_type: Mapped[str] = mapped_column(String(16), default="FIXED")
    #: 是否允许在单据/报工的「录入单位」下拉中出现
    allow_entry: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


# --------------------------------------------------------------------------- 产品
class Product(CustomFieldMixin, AuditModel):
    __tablename__ = "product"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    spec: Mapped[str | None] = mapped_column(String(128))
    category: Mapped[str] = mapped_column(String(16), default="FG", index=True)  # FG/SFG/RM/VIRTUAL
    unit_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    unit_name: Mapped[str | None] = mapped_column(String(32))
    product_type: Mapped[str | None] = mapped_column(String(32))
    trace_mode: Mapped[str] = mapped_column(String(16), default="NONE")  # NONE/BATCH/SERIAL
    #: SINGLE 只用一个单位（历史默认）/ MULTI 启用主辅单位换算（F-PLT-002 / BR-PLT-025）
    unit_mode: Mapped[str] = mapped_column(String(16), default="SINGLE")
    safety_stock: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    #: 保质期（天）。>0 时入库无到期日则按「生产/入库日 + 保质期」推算（F-PLT-003）
    shelf_life_days: Mapped[int | None] = mapped_column(Integer)
    #: 临期预警提前天数（默认 30）
    expiry_warning_days: Mapped[int | None] = mapped_column(Integer)
    standard_cost: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    #: 智能选批策略（WM-019）：NONE 不启用 / FEFO 先到期先出 / FIFO 先进先出
    pick_policy: Mapped[str] = mapped_column(String(16), default="NONE")
    #: 质检卡点开关（QM-010）：1 = 未检验通过不得入库/入库/出货；默认 0 不拦截
    require_iqc: Mapped[int] = mapped_column(SmallInteger, default=0)
    require_fqc: Mapped[int] = mapped_column(SmallInteger, default=0)
    require_oqc: Mapped[int] = mapped_column(SmallInteger, default=0)
    default_warehouse_id: Mapped[int | None] = mapped_column(BigInteger)
    default_route_id: Mapped[int | None] = mapped_column(BigInteger)
    image_url: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)


class ProductUnit(AuditModel):
    """产品-单位换算表（F-PLT-002）：单位换算的唯一真相源。

    ``Product.unit_id`` 指向主单位（base）。本表为每个产品补充辅助单位与换算率：
    ``1 <unit> = rate <主单位>``，即 ``qty_主单位 = input_qty × rate``。
    ``Product.unit_mode='SINGLE'`` 或无本表行时，换算率恒为 1（BR-PLT-025 向后兼容）。
    """

    __tablename__ = "product_unit"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    unit_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    unit_name: Mapped[str | None] = mapped_column(String(32))
    unit_code: Mapped[str | None] = mapped_column(String(32))
    #: 1 本单位 = rate 个主单位
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("1"))
    #: 是否该产品的主单位（每个产品有且仅有一行 is_base=1）
    is_base: Mapped[int] = mapped_column(SmallInteger, default=0)
    #: 是否作为默认录入单位
    is_default_input: Mapped[int] = mapped_column(SmallInteger, default=0)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class UnitChangeLog(Base, TimestampMixin):
    """换率变更留痕（BR-PLT-021）：只影响之后的单据，历史按 ``unit_rate_snapshot``。"""

    __tablename__ = "unit_change_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    unit_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    old_rate: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("1"))
    new_rate: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("1"))
    reason: Mapped[str | None] = mapped_column(String(255))
    operator_id: Mapped[int | None] = mapped_column(BigInteger)


# --------------------------------------------------------------------------- BOM
class Bom(AuditModel):
    __tablename__ = "bom"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    version_no: Mapped[str] = mapped_column(String(32), default="V1")
    base_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("1"))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    is_default: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class BomLine(SimpleModel):
    __tablename__ = "bom_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    bom_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    material_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("1"))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    loss_rate: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("0"))
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger)


# --------------------------------------------------------------------------- 工序
class Process(AuditModel):
    __tablename__ = "process"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str | None] = mapped_column(String(32))
    default_unit_id: Mapped[int | None] = mapped_column(BigInteger)
    pricing_type: Mapped[str] = mapped_column(String(16), default="PIECE")
    standard_minutes: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    require_approve: Mapped[int] = mapped_column(SmallInteger, default=0)
    require_sop: Mapped[int] = mapped_column(SmallInteger, default=0)
    allow_over_report: Mapped[int] = mapped_column(SmallInteger, default=0)
    #: 首检卡点（QM-008）：1 = 该工序首件未检验通过，不得继续报工
    require_first_inspection: Mapped[int] = mapped_column(SmallInteger, default=0)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)


class ProcessReportAuth(Base, TimestampMixin):
    """工序报工授权：谁可以对哪些工序报工/审批。"""

    __tablename__ = "process_report_auth"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    process_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    target_type: Mapped[str] = mapped_column(String(16), default="ROLE")  # ROLE/USER/EMPLOYEE/TEAM
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    can_report: Mapped[int] = mapped_column(SmallInteger, default=1)
    can_approve: Mapped[int] = mapped_column(SmallInteger, default=0)


# --------------------------------------------------------------------------- 工艺路线
class Route(AuditModel):
    __tablename__ = "route"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    version_no: Mapped[str] = mapped_column(String(32), default="V1")
    is_default: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    # 多末道时指定主末道（BR-PLT-042）；为空表示取唯一出度为 0 的工序
    main_last_step_id: Mapped[int | None] = mapped_column(BigInteger)


class RouteStep(SimpleModel):
    __tablename__ = "route_step"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    route_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    process_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    process_name: Mapped[str | None] = mapped_column(String(128))
    plan_factor: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("1"))
    standard_minutes: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    is_key: Mapped[int] = mapped_column(SmallInteger, default=0)
    is_last: Mapped[int] = mapped_column(SmallInteger, default=0)
    # 工序图（F-PLT-003）：step_key 用作边端点，缺省回退为 seq
    step_key: Mapped[str | None] = mapped_column(String(32))
    rel_type: Mapped[str] = mapped_column(String(16), default="NORMAL")  # NORMAL/REWORK/BRANCH
    pre_keys: Mapped[list | None] = mapped_column(JSON)
    branch_expr: Mapped[str | None] = mapped_column(String(255))
    rework_to: Mapped[str | None] = mapped_column(String(32))
    allow_over_report: Mapped[int] = mapped_column(SmallInteger, default=0)
    remark: Mapped[str | None] = mapped_column(String(255))


class RouteEdge(SimpleModel):
    """工序关系边：``REWORK`` 边允许成环，其余边必须构成 DAG（BR-PLT-041）。"""

    __tablename__ = "route_edge"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    route_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    from_step_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    to_step_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    edge_type: Mapped[str] = mapped_column(String(16), default="NORMAL")  # NORMAL/REWORK/BRANCH
    branch_expr: Mapped[str | None] = mapped_column(String(255))
    seq: Mapped[int] = mapped_column(Integer, default=0)


# --------------------------------------------------------------------------- 不良项
class DefectItem(AuditModel):
    __tablename__ = "defect_item"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str | None] = mapped_column(String(32))
    responsibility: Mapped[str | None] = mapped_column(String(32))  # 责任归属
    deduct: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


# --------------------------------------------------------------------------- 仓库
class Warehouse(AuditModel):
    __tablename__ = "warehouse"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    type: Mapped[str] = mapped_column(String(20), default="NORMAL")  # NORMAL/RM/FG/WIP/DEFECT
    dept_id: Mapped[int | None] = mapped_column(BigInteger)
    address: Mapped[str | None] = mapped_column(String(255))
    manager_employee_id: Mapped[int | None] = mapped_column(BigInteger)
    is_default: Mapped[int] = mapped_column(SmallInteger, default=0)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class Location(AuditModel):
    __tablename__ = "location"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


# --------------------------------------------------------------------------- 往来单位
class Customer(CustomFieldMixin, AuditModel):
    __tablename__ = "customer"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    contact: Mapped[str | None] = mapped_column(String(50))
    phone: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(String(255))
    credit_limit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class Supplier(CustomFieldMixin, AuditModel):
    __tablename__ = "supplier"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    contact: Mapped[str | None] = mapped_column(String(50))
    phone: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


# --------------------------------------------------------------------------- 员工
class Employee(AuditModel):
    __tablename__ = "employee"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    employee_no: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(20))
    user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    dept_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    team_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    position: Mapped[str | None] = mapped_column(String(50))
    pay_type: Mapped[str] = mapped_column(String(16), default="PIECE")  # PIECE/TIME/MIXED
    pay_scheme_id: Mapped[int | None] = mapped_column(BigInteger)
    hourly_rate: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    entry_date: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)


# --------------------------------------------------------------------------- 计价方案
class PayScheme(AuditModel):
    __tablename__ = "pay_scheme"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    template: Mapped[str] = mapped_column(String(16), default="PIECE")  # PIECE/TIME/POINT/CUSTOM/MIXED...
    #: 计量维度（F-PLT-001）：QTY/WEIGHT/LENGTH/AREA/TIME/CYCLE/POINT/BATCH；
    #: 兼容旧值 ``good_qty``（等价 QTY）
    metric: Mapped[str] = mapped_column(String(32), default="good_qty")
    #: metric 不是 QTY/TIME 时必填（BR-PLT-007）
    metric_unit_id: Mapped[int | None] = mapped_column(BigInteger)
    #: 不良品计价比例（F-PLT-001 defect_rate），与 defect_pricing=HALF 时的 0.5 互为补充
    defect_rate: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("0"))
    #: 阶梯累计口径（BR-PLT-004）：NONE/DAY/MONTH/ORDER/BATCH
    tier_scope: Mapped[str] = mapped_column(String(16), default="NONE")
    #: 阶梯计价方式：FLAT 命中段单价×总量（历史行为）/ PROGRESSIVE 分段累加（AC-PLT-001）
    tier_mode: Mapped[str] = mapped_column(String(16), default="FLAT")
    expression: Mapped[str | None] = mapped_column(Text)  # 计薪表达式
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    min_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    max_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    defect_pricing: Mapped[str] = mapped_column(String(16), default="ZERO")  # ZERO/HALF/FULL
    rework_pricing: Mapped[str] = mapped_column(String(16), default="ZERO")
    allocation_method: Mapped[str] = mapped_column(String(16), default="EVEN")  # EVEN/BY_QTY/BY_TIME
    round_mode: Mapped[str] = mapped_column(String(16), default="ROUND_HALF_UP")
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    process_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    employee_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class PayTier(Base, TimestampMixin):
    """阶梯计价：达到 min_qty 后按 price 计。"""

    __tablename__ = "pay_tier"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    scheme_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    min_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    max_qty: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))


class PaySplit(Base, TimestampMixin):
    """多人分配比例。"""

    __tablename__ = "pay_split"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    scheme_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    employee_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    ratio: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("1"))


class PriceConfig(AuditModel):
    """产品/工序维度的单价配置。"""

    __tablename__ = "price_config"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    process_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    employee_id: Mapped[int | None] = mapped_column(BigInteger)
    pricing_type: Mapped[str] = mapped_column(String(16), default="PIECE")
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    scheme_id: Mapped[int | None] = mapped_column(BigInteger)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    effective_from: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class PriceList(AuditModel):
    """价目表：关联客户/供应商的协议价。"""

    __tablename__ = "price_list"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    type: Mapped[str] = mapped_column(String(16), default="SALES")  # SALES/PURCHASE
    partner_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    effective_from: Mapped[str | None] = mapped_column(String(10))
    effective_to: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class PriceListLine(SimpleModel):
    __tablename__ = "price_list_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    price_list_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    product_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    min_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    discount: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("0"))


# --------------------------------------------------------------------------- SOP / 设备
class SopDoc(AuditModel):
    """E-SOP 电子作业指导书。

    版本链约定（BR-QC-030）：同一个 ``version_group`` 下 ``is_current=1`` 的记录为生效版本，
    新版本通过 ``prev_version_id`` 串成链表，历史版本只读留存，不物理删除。
    """

    __tablename__ = "sop_doc"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    process_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    process_name: Mapped[str | None] = mapped_column(String(128))
    product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    product_name: Mapped[str | None] = mapped_column(String(128))
    version_no: Mapped[str] = mapped_column(String(32), default="V1")
    content: Mapped[str | None] = mapped_column(Text)
    file_url: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")

    # ---- 适用范围与生效控制（BR-QC-030 / BR-QC-031）
    target_type: Mapped[str] = mapped_column(String(16), default="PROCESS", index=True)  # PROCESS/PRODUCT/DEVICE
    doc_type: Mapped[str] = mapped_column(String(16), default="SOP")  # SOP/WI/CHECKLIST/SAFETY
    effective_date: Mapped[dt.date | None] = mapped_column(Date)
    expire_date: Mapped[dt.date | None] = mapped_column(Date)
    required_before_report: Mapped[int] = mapped_column(SmallInteger, default=0)
    #: 同一份文档的版本组标识（默认取首次创建的 code）
    version_group: Mapped[str | None] = mapped_column(String(64), index=True)
    is_current: Mapped[int] = mapped_column(SmallInteger, default=1, index=True)
    prev_version_id: Mapped[int | None] = mapped_column(BigInteger)
    author_id: Mapped[int | None] = mapped_column(BigInteger)
    approver_id: Mapped[int | None] = mapped_column(BigInteger)


class Device(AuditModel):
    """设备台账。

    ``status`` 取值：``RUNNING`` 运行 / ``IDLE`` 待机 / ``REPAIR`` 维修 / ``DISABLED`` 停用。
    为兼容历史数据（旧值 ``ACTIVE``），读取侧统一做归一化处理。
    """

    __tablename__ = "device"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    type: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(64))
    dept_id: Mapped[int | None] = mapped_column(BigInteger)
    dept_name: Mapped[str | None] = mapped_column(String(64))
    process_id: Mapped[int | None] = mapped_column(BigInteger)
    process_name: Mapped[str | None] = mapped_column(String(128))
    owner_id: Mapped[int | None] = mapped_column(BigInteger)  # employee.id 设备责任人
    owner_name: Mapped[str | None] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    remark_extra: Mapped[dict | None] = mapped_column(JSON)

    # ---- 保养与稼动（BR-EQ-001 / BR-EQ-010）
    purchase_date: Mapped[dt.date | None] = mapped_column(Date)
    maintenance_cycle_days: Mapped[int] = mapped_column(Integer, default=0)
    next_maintenance_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    last_maintain_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 稼动率口径：REPORT_DERIVED 由报工工时反推 / MANUAL 由设备日报维护
    utilization_mode: Mapped[str] = mapped_column(String(20), default="REPORT_DERIVED")
    #: 每日可用工时（分钟），作为稼动率分母
    available_hours: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("480"))


class FileObject(Base, TimestampMixin, RemarkMixin):
    """附件/导入导出文件登记。"""

    __tablename__ = "file_object"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    biz_type: Mapped[str | None] = mapped_column(String(32), index=True)
    biz_id: Mapped[int | None] = mapped_column(BigInteger)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_key: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size: Mapped[int | None] = mapped_column(BigInteger)
    content_type: Mapped[str | None] = mapped_column(String(128))
    created_by: Mapped[int | None] = mapped_column(BigInteger)
