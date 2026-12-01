"""单号自增序列（``number_serial`` 表）。

规范见 ``docs/00`` §9.3：**禁止** ``MAX(no)+1``；必须走 ``number_serial`` 原子自增。
同一事务内完成 读取 → 自增，保证并发唯一。
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings

_SELECT = text(
    "SELECT next_value FROM number_serial "
    "WHERE tenant_id = :tenant_id AND rule_key = :rule_key AND period_key = :period_key"
)
_SELECT_FOR_UPDATE = text(
    "SELECT next_value FROM number_serial "
    "WHERE tenant_id = :tenant_id AND rule_key = :rule_key AND period_key = :period_key "
    "FOR UPDATE"
)
_UPDATE = text(
    "UPDATE number_serial SET next_value = next_value + 1, updated_at = :now "
    "WHERE tenant_id = :tenant_id AND rule_key = :rule_key AND period_key = :period_key"
)
_INSERT = text(
    "INSERT INTO number_serial (tenant_id, rule_key, period_key, next_value, created_at, updated_at) "
    "VALUES (:tenant_id, :rule_key, :period_key, 2, :now, :now)"
)


async def next_serial(
    session: AsyncSession,
    *,
    tenant_id: int,
    rule_key: str,
    period_key: str = "",
) -> int:
    """返回本次可用序号（从 1 开始），并把表中值 +1。"""
    params = {"tenant_id": tenant_id, "rule_key": rule_key, "period_key": period_key}
    stmt = _SELECT if settings.is_sqlite else _SELECT_FOR_UPDATE
    row = (await session.execute(stmt, params)).first()
    now = _now()

    if row is None:
        try:
            await session.execute(_INSERT, {**params, "now": now})
        except IntegrityError:
            # 并发下他人刚插入，退化为更新
            await session.rollback()
            row = (await session.execute(stmt, params)).first()
            if row is None:  # pragma: no cover
                raise
            await session.execute(_UPDATE, {**params, "now": now})
            return int(row[0])
        return 1

    await session.execute(_UPDATE, {**params, "now": now})
    return int(row[0])


async def peek_serial(session: AsyncSession, *, tenant_id: int, rule_key: str, period_key: str = "") -> int:
    row = (
        await session.execute(_SELECT, {"tenant_id": tenant_id, "rule_key": rule_key, "period_key": period_key})
    ).first()
    return int(row[0]) if row else 1


def _now() -> str:
    import datetime as dt

    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
