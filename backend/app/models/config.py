"""自定义配置引擎：编码规则、自定义字段、布局、校验规则、打印模板、事件、视图方案。"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, RemarkMixin, SimpleModel, TimestampMixin


class NumberRule(AuditModel):
    __tablename__ = "number_rule"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    rule_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)  # work_order / stock_in ...
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    entity: Mapped[str] = mapped_column(String(64), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), default="")
    separator: Mapped[str] = mapped_column(String(4), default="")
    date_pattern: Mapped[str] = mapped_column(String(32), default="yyyyMMdd")
    digits: Mapped[int] = mapped_column(Integer, default=4)
    reset_cycle: Mapped[str] = mapped_column(String(16), default="DAY")  # NONE/DAY/MONTH/YEAR
    sample: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class NumberSerial(Base, TimestampMixin):
    __tablename__ = "number_serial"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    rule_key: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    period_key: Mapped[str] = mapped_column(String(32), default="", index=True, nullable=False)
    next_value: Mapped[int] = mapped_column(BigInteger, default=1)


class CustomField(AuditModel):
    __tablename__ = "custom_field"
    #: 同一租户同一业务对象下字段标识唯一（含已删除行，避免删了再建导致历史值错位）
    __table_args__ = (
        UniqueConstraint("tenant_id", "entity", "field_key", name="uk_cf_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entity: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    field_key: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    field_type: Mapped[str] = mapped_column(String(16), default="TEXT")  # TEXT/NUMBER/DATE/SELECT/MULTI/BOOL
    options: Mapped[list | None] = mapped_column(JSON)
    required: Mapped[int] = mapped_column(SmallInteger, default=0)
    default_value: Mapped[str | None] = mapped_column(String(255))
    sort_no: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    # 字段分层（F-PLT-004）：HOT=真实列 / WARM=JSON 列 / COLD=行存值表
    layer: Mapped[str] = mapped_column(String(8), default="WARM")
    reportable: Mapped[int] = mapped_column(SmallInteger, default=0)
    searchable: Mapped[int] = mapped_column(SmallInteger, default=0)
    hot_column: Mapped[str | None] = mapped_column(String(64))
    source_pack_id: Mapped[int | None] = mapped_column(BigInteger)
    source_version: Mapped[str | None] = mapped_column(String(32))
    pack_default: Mapped[str | None] = mapped_column(String(500))


class CustomFieldValue(SimpleModel):
    """冷/温层值存储：一行一值，避免为每个自定义字段改表结构。"""

    __tablename__ = "custom_field_value"
    #: 一条业务记录的一个字段只能有一行；写值走 upsert，并发重复写不会产生脏行
    __table_args__ = (
        UniqueConstraint("tenant_id", "entity", "biz_id", "field_key", name="uk_cfv"),
        Index("ix_cfv_lookup", "tenant_id", "entity", "biz_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entity: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    biz_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    field_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    layer: Mapped[str] = mapped_column(String(8), default="COLD")
    value_text: Mapped[str | None] = mapped_column(String(500))
    value_num: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    value_date: Mapped[dt.datetime | None] = mapped_column(DateTime)
    value_json: Mapped[dict | list | None] = mapped_column(JSON)


class FieldStorageMeta(Base, TimestampMixin):
    """字段存储元数据：热列真实 DDL 一期只落元数据，不执行在线升列。"""

    __tablename__ = "field_storage_meta"
    __table_args__ = (
        UniqueConstraint("tenant_id", "entity", "field_key", name="uk_fsm"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    entity: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    field_key: Mapped[str] = mapped_column(String(64), nullable=False)
    layer: Mapped[str] = mapped_column(String(8), default="WARM")
    hot_column: Mapped[str | None] = mapped_column(String(64))
    rows_total: Mapped[int] = mapped_column(Integer, default=0)
    ddl_applied: Mapped[int] = mapped_column(SmallInteger, default=0)
    note: Mapped[str | None] = mapped_column(String(500))


class CfMigrateJob(Base, TimestampMixin):
    """字段层级迁移任务（WARM ⇄ COLD）。"""

    __tablename__ = "cf_migrate_job"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    job_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity: Mapped[str] = mapped_column(String(64), nullable=False)
    field_key: Mapped[str] = mapped_column(String(64), nullable=False)
    from_layer: Mapped[str] = mapped_column(String(8), default="WARM")
    to_layer: Mapped[str] = mapped_column(String(8), default="COLD")
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    moved_rows: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str | None] = mapped_column(String(500))


class ReportDailyAgg(Base, TimestampMixin):
    """日粒度可累加指标预聚合（BR-PLT-095）；比率类指标现算。"""

    __tablename__ = "report_daily_agg"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    stat_date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    metric: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    dim_key: Mapped[str] = mapped_column(String(128), default="", index=True)
    value: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    cnt: Mapped[int] = mapped_column(Integer, default=0)
    refreshed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class FormLayout(Base, TimestampMixin, RemarkMixin):
    __tablename__ = "form_layout"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    entity: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scene: Mapped[str] = mapped_column(String(32), default="DEFAULT")  # DEFAULT/CREATE/EDIT/DETAIL/MOBILE
    name: Mapped[str] = mapped_column(String(64), default="默认布局")
    layout: Mapped[dict | list | None] = mapped_column(JSON)
    is_default: Mapped[int] = mapped_column(SmallInteger, default=1)


class ValidateRule(AuditModel):
    __tablename__ = "validate_rule"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entity: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), default="SAVE")  # SAVE/SUBMIT/APPROVE/TRANSIT
    expression: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(String(255))
    level: Mapped[str] = mapped_column(String(16), default="ERROR")  # ERROR/WARN
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class PrintTemplate(AuditModel):
    __tablename__ = "print_template"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    entity: Mapped[str] = mapped_column(String(64), nullable=False)  # work_order / work_report / stock_order
    paper: Mapped[str] = mapped_column(String(16), default="A4")  # A4/A5/LABEL/QR
    content: Mapped[str | None] = mapped_column(Text)
    variables: Mapped[list | None] = mapped_column(JSON)
    is_default: Mapped[int] = mapped_column(SmallInteger, default=0)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class CustomEvent(AuditModel):
    __tablename__ = "custom_event"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    event: Mapped[str] = mapped_column(String(64), nullable=False)  # work_order.finished
    action: Mapped[str] = mapped_column(String(32), default="NOTIFY")  # NOTIFY/WEBHOOK/SCRIPT
    config: Mapped[dict | None] = mapped_column(JSON)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")


class EventLog(Base, TimestampMixin):
    __tablename__ = "event_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    event: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    entity: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[int | None] = mapped_column(BigInteger)
    payload: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[str | None] = mapped_column(String(16))
    message: Mapped[str | None] = mapped_column(String(255))
    fired_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class ViewConfig(Base, TimestampMixin):
    __tablename__ = "view_config"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    entity: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), default="默认视图")
    columns: Mapped[list | None] = mapped_column(JSON)
    sort: Mapped[list | None] = mapped_column(JSON)
    filters: Mapped[dict | None] = mapped_column(JSON)
    is_default: Mapped[int] = mapped_column(SmallInteger, default=0)
    is_shared: Mapped[int] = mapped_column(SmallInteger, default=0)


class FilterScheme(Base, TimestampMixin):
    __tablename__ = "filter_scheme"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    entity: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    filters: Mapped[dict | None] = mapped_column(JSON)
    is_default: Mapped[int] = mapped_column(SmallInteger, default=0)
    is_shared: Mapped[int] = mapped_column(SmallInteger, default=0)


class MobileCardConfig(Base, TimestampMixin):
    __tablename__ = "mobile_card_config"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    entity: Mapped[str] = mapped_column(String(64), nullable=False)
    fields: Mapped[list | None] = mapped_column(JSON)
    actions: Mapped[list | None] = mapped_column(JSON)
    style: Mapped[dict | None] = mapped_column(JSON)


class QuotaUsage(Base, TimestampMixin):
    __tablename__ = "quota_usage"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    quota_key: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    used: Mapped[int] = mapped_column(Integer, default=0)
    limit_value: Mapped[int | None] = mapped_column(Integer)


class OcrTask(SimpleModel):
    __tablename__ = "ocr_task"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    biz_type: Mapped[str] = mapped_column(String(32), default="REPORT")
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    image_key: Mapped[str | None] = mapped_column(String(255))
    result: Mapped[dict | None] = mapped_column(JSON)
    message: Mapped[str | None] = mapped_column(String(255))
