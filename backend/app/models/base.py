"""ORM 基类与公共列。

约定（``docs/01`` §2）：所有业务表含 ``tenant_id`` 与审计列；
可编辑实体含 ``version``（乐观锁）与 ``is_deleted``（软删除）。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime, Integer, Numeric, String, SmallInteger, MetaData
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def now() -> dt.datetime:
    """统一使用本地时区（默认 Asia/Shanghai）的 naive 时间。"""
    return dt.datetime.now().replace(microsecond=0)


@compiles(BigInteger, "sqlite")
def _bigint_as_integer_on_sqlite(type_, compiler, **kw) -> str:  # noqa: ANN001
    """SQLite 只有 INTEGER PRIMARY KEY 才能自增，本地开发/测试降级处理。

    生产环境为 MySQL(8.0)，仍使用 BIGINT AUTO_INCREMENT。
    """
    return "INTEGER"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TenantMixin:
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False, default=1)


class TimestampMixin:
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=now, onupdate=now)


class OperatorMixin:
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class SoftDeleteMixin:
    is_deleted: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, index=True)
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class VersionMixin:
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class RemarkMixin:
    remark: Mapped[str | None] = mapped_column(String(500), nullable=True)


class UnitConversionMixin:
    """多单位留痕列（F-PLT-002 / BR-PLT-020）。

    ``qty`` **恒为主单位**数量；本 Mixin 只保存录入端的原始值与当时的换算快照，
    用于展示、追溯与「换率不重算历史」（BR-PLT-021）。首次引入单位换算的历史
    行由迁移回填为 ``input_qty = qty``、``unit_rate_snapshot = 1``。
    """

    input_qty: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    input_unit_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    input_unit_name: Mapped[str | None] = mapped_column(String(32), nullable=True)
    unit_rate_snapshot: Mapped[Decimal] = mapped_column(
        Numeric(18, 6), nullable=False, default=Decimal("1"), server_default="1"
    )



class AuditModel(Base, TenantMixin, TimestampMixin, OperatorMixin, SoftDeleteMixin, VersionMixin, RemarkMixin):
    """标准业务实体：租户 + 审计 + 软删 + 乐观锁 + 备注。"""

    __abstract__ = True


class SimpleModel(Base, TenantMixin, TimestampMixin, OperatorMixin, SoftDeleteMixin, RemarkMixin):
    """无乐观锁的实体（明细行）。"""

    __abstract__ = True


class LogModel(Base, TenantMixin, TimestampMixin, OperatorMixin):
    """流水类实体：只增不改（如库存流水）。"""

    __abstract__ = True
