"""工单补列：销售明细行外键（sales_line_id）

背景：销售订单允许「同一产品多行」（不同交期 / 不同价格的报价场景）。
「安排生产」的重复投产保护原先按 ``sales_order_id + product_id`` 归集已安排数量，
同产品多行时第二行会被判定为「已全部安排」而漏投产。改为按销售明细行归集后，
工单需要记录它来自哪一行。

本迁移幂等：先探测 ``_tables()`` / ``_columns()`` / ``_indexes()``。

Revision ID: f2d5b18ae641
Revises: c7a2e95f1b63
Create Date: 2026-12-02 09:10:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "f2d5b18ae641"
down_revision = "c7a2e95f1b63"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    if "work_order" not in _tables():
        return
    if "sales_line_id" not in _columns("work_order"):
        with op.batch_alter_table("work_order") as batch:
            batch.add_column(sa.Column("sales_line_id", sa.BigInteger(), nullable=True))
    if "ix_work_order_sales_line_id" not in _indexes("work_order"):
        op.create_index("ix_work_order_sales_line_id", "work_order",
                        ["sales_line_id"], unique=False)


def downgrade() -> None:
    if "work_order" not in _tables():
        return
    if "ix_work_order_sales_line_id" in _indexes("work_order"):
        op.drop_index("ix_work_order_sales_line_id", table_name="work_order")
    if "sales_line_id" in _columns("work_order"):
        with op.batch_alter_table("work_order") as batch:
            batch.drop_column("sales_line_id")
