"""平台化资产：行业矩阵、功能开关留痕、术语别名、Pack 与租户健康度。

对应 PRD-15 阶段 B/C/D：
- ``IndustryMatrix`` / ``FeatureActivationLog``：能力开关与行业默认组合（F-PLT-003）。
- ``TermAlias`` / ``TermAliasLog``：术语别名只改展示层（F-PLT-005 / BR-PLT-050..054）。
- ``Pack`` / ``PackVersion`` / ``TenantPack`` / ``ConfigOverride`` / ``PackImportJob``：
  配置资产打包与三方值分离（F-PLT-006 / BR-PLT-060..064）。
- ``TenantHealthDaily`` / ``ImplEffortLog``：定制健康度（F-PLT-007 / BR-PLT-070..071）。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, RemarkMixin, SimpleModel, TimestampMixin


# --------------------------------------------------------------------------- 能力开关
class IndustryMatrix(Base, TimestampMixin):
    """行业 × 能力默认组合。``tenant`` 级以 ``TenantFeature`` 为准，本表只给默认。"""

    __tablename__ = "industry_matrix"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    industry_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    industry_name: Mapped[str] = mapped_column(String(64), nullable=False)
    feature_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    default_enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    required: Mapped[int] = mapped_column(SmallInteger, default=0)  # 1=该行业不可关闭
    sort_no: Mapped[int] = mapped_column(Integer, default=0)
    remark: Mapped[str | None] = mapped_column(String(500))


class FeatureActivationLog(Base, TimestampMixin):
    """开关变更留痕：关闭必须带审批工单号（BR-PLT-103）。"""

    __tablename__ = "feature_activation_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    feature_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(16), default="ENABLE")  # ENABLE/DISABLE/REQUEST
    before_enabled: Mapped[int | None] = mapped_column(SmallInteger)
    after_enabled: Mapped[int | None] = mapped_column(SmallInteger)
    reason: Mapped[str | None] = mapped_column(String(500))
    ticket_no: Mapped[str | None] = mapped_column(String(64))
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="APPLIED")  # APPLIED/PENDING/REJECTED


# --------------------------------------------------------------------------- 术语别名
class TermAlias(SimpleModel):
    """术语别名：只影响展示文案，不改库表字段（BR-PLT-050）。"""

    __tablename__ = "term_alias"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entity: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    field_key: Mapped[str] = mapped_column(String(64), nullable=False)
    alias: Mapped[str] = mapped_column(String(64), nullable=False)
    default_label: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    sort_no: Mapped[int] = mapped_column(Integer, default=0)


class TermAliasLog(Base, TimestampMixin):
    __tablename__ = "term_alias_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    entity: Mapped[str] = mapped_column(String(64), nullable=False)
    field_key: Mapped[str] = mapped_column(String(64), nullable=False)
    old_alias: Mapped[str | None] = mapped_column(String(64))
    new_alias: Mapped[str | None] = mapped_column(String(64))
    operator_id: Mapped[int | None] = mapped_column(BigInteger)


# --------------------------------------------------------------------------- Pack
class Pack(Base, TimestampMixin, RemarkMixin):
    """可复制的配置包。``status`` DRAFT/PUBLISHED/RETIRED。"""

    __tablename__ = "pack"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    industry_code: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="DRAFT")
    latest_version: Mapped[str] = mapped_column(String(32), default="1.0.0")
    source_tenant_id: Mapped[int | None] = mapped_column(BigInteger)
    platform_version: Mapped[str] = mapped_column(String(32), default="1.0.0")
    created_by: Mapped[int | None] = mapped_column(BigInteger)


class PackVersion(Base, TimestampMixin):
    """一次导出的快照：manifest + 各模块 JSON。"""

    __tablename__ = "pack_version"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    pack_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    manifest: Mapped[dict | None] = mapped_column(JSON)
    payload: Mapped[dict | None] = mapped_column(JSON)
    file_key: Mapped[str | None] = mapped_column(String(255))
    checksum: Mapped[str | None] = mapped_column(String(64))
    health_score: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(500))


class TenantPack(Base, TimestampMixin):
    """租户已安装的包。"""

    __tablename__ = "tenant_pack"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    pack_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    installed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    installed_by: Mapped[int | None] = mapped_column(BigInteger)
    mode: Mapped[str] = mapped_column(String(16), default="SKIP_EXISTING")  # SKIP_EXISTING/OVERWRITE/MERGE
    status: Mapped[str] = mapped_column(String(20), default="INSTALLED")


class ConfigOverride(Base, TimestampMixin):
    """三方值分离：``pack_default`` / ``tenant_override`` / 有效值由此推导。"""

    __tablename__ = "config_override"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    module: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    biz_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    field_key: Mapped[str] = mapped_column(String(64), nullable=False)
    pack_default: Mapped[str | None] = mapped_column(String(500))
    tenant_override: Mapped[str | None] = mapped_column(String(500))
    source_pack_id: Mapped[int | None] = mapped_column(BigInteger)
    source_version: Mapped[str | None] = mapped_column(String(32))


class PackImportJob(Base, TimestampMixin):
    __tablename__ = "pack_import_job"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    job_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    pack_id: Mapped[int | None] = mapped_column(BigInteger)
    version: Mapped[str | None] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(16), default="SKIP_EXISTING")
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    keep_existing: Mapped[int] = mapped_column(SmallInteger, default=1)  # BR-PLT-062 不删客户数据
    summary: Mapped[dict | None] = mapped_column(JSON)
    conflicts: Mapped[list | None] = mapped_column(JSON)
    message: Mapped[str | None] = mapped_column(String(500))


# --------------------------------------------------------------------------- 健康度
class TenantHealthDaily(Base, TimestampMixin):
    """每日定制健康度快照；``score`` > 60 禁止导出为包（BR-PLT-071）。"""

    __tablename__ = "tenant_health_daily"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    stat_date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    score: Mapped[int] = mapped_column(Integer, default=0)
    tier: Mapped[str] = mapped_column(String(20), default="STANDARD")  # STANDARD/PROJECT/CUSTOM/WARNING/OUT_OF_SCOPE
    breakdown: Mapped[dict | None] = mapped_column(JSON)


class ImplEffortLog(Base, TimestampMixin, RemarkMixin):
    """实施工时登记（自定义事件/手工 SQL 等非常规改动的成本留痕）。"""

    __tablename__ = "impl_effort_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)  # CUSTOM_FIELD/VALIDATE_RULE/...
    weight: Mapped[int] = mapped_column(Integer, default=0)
    hours: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0"))
    detail: Mapped[str | None] = mapped_column(Text)
    operator_id: Mapped[int | None] = mapped_column(BigInteger)


__all__ = [
    "ConfigOverride",
    "FeatureActivationLog",
    "ImplEffortLog",
    "IndustryMatrix",
    "Pack",
    "PackImportJob",
    "PackVersion",
    "TenantHealthDaily",
    "TenantPack",
    "TermAlias",
    "TermAliasLog",
]
