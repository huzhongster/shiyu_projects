"""plt expiry management

效期管理（F-PLT-003）：

* ``product.shelf_life_days`` / ``product.expiry_warning_days``：保质期与临期预警提前天数；
* ``stock_order_line.expire_at`` / ``purchase_receipt_line.expire_at``：行级到期日；
* ``stock_order.expiry_override_reason``：过期批次出库的书面覆盖原因。

Revision ID: 7c4d9e2a1f83
Revises: 411837bcceb2
Create Date: 2026-11-02 10:12:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = '7c4d9e2a1f83'
down_revision = '411837bcceb2'
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = inspect(bind)
    if table not in inspector.get_table_names():
        return False
    return any(col["name"] == column for col in inspector.get_columns(table))


def upgrade() -> None:
    with op.batch_alter_table('product', schema=None) as batch_op:
        if not _has_column('product', 'shelf_life_days'):
            batch_op.add_column(sa.Column('shelf_life_days', sa.Integer(), nullable=True))
        if not _has_column('product', 'expiry_warning_days'):
            batch_op.add_column(sa.Column('expiry_warning_days', sa.Integer(), nullable=True))

    with op.batch_alter_table('stock_order', schema=None) as batch_op:
        if not _has_column('stock_order', 'expiry_override_reason'):
            batch_op.add_column(
                sa.Column('expiry_override_reason', sa.String(length=255), nullable=True)
            )

    with op.batch_alter_table('stock_order_line', schema=None) as batch_op:
        if not _has_column('stock_order_line', 'expire_at'):
            batch_op.add_column(sa.Column('expire_at', sa.DateTime(), nullable=True))

    with op.batch_alter_table('purchase_receipt_line', schema=None) as batch_op:
        if not _has_column('purchase_receipt_line', 'expire_at'):
            batch_op.add_column(sa.Column('expire_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('purchase_receipt_line', schema=None) as batch_op:
        if _has_column('purchase_receipt_line', 'expire_at'):
            batch_op.drop_column('expire_at')

    with op.batch_alter_table('stock_order_line', schema=None) as batch_op:
        if _has_column('stock_order_line', 'expire_at'):
            batch_op.drop_column('expire_at')

    with op.batch_alter_table('stock_order', schema=None) as batch_op:
        if _has_column('stock_order', 'expiry_override_reason'):
            batch_op.drop_column('expiry_override_reason')

    with op.batch_alter_table('product', schema=None) as batch_op:
        if _has_column('product', 'expiry_warning_days'):
            batch_op.drop_column('expiry_warning_days')
        if _has_column('product', 'shelf_life_days'):
            batch_op.drop_column('shelf_life_days')
