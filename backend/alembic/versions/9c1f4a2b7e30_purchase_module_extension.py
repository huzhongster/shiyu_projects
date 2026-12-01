"""采购域扩列：行级关闭 / 不良处置 / 退货来源收货单

* ``purchase_order_line.closed_qty``：行级关闭数量（剩余不再收货，不计入在途）
* ``purchase_receipt_line.defect_item_id`` / ``disposal``：不良品项与不良处置方式
  （RETURN 退货 / CONCESSION 让步接收 / REWORK 返工），满足 BR-PUR-011
* ``purchase_return.receipt_id`` / ``receipt_no`` / ``po_id`` / ``po_no`` /
  ``audited_by``：退货来源收货单与采购单，满足 BR-PUR-014「退货必须可追溯到原始收货单」
* ``purchase_return_line.receipt_line_id``：来源收货单行，用于回溯来料批次

Revision ID: 9c1f4a2b7e30
Revises: 58ab31c2d4e7
Create Date: 2026-11-03 09:20:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '9c1f4a2b7e30'
down_revision = '58ab31c2d4e7'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'purchase_order_line',
        sa.Column('closed_qty', sa.Numeric(18, 4), nullable=False, server_default='0'),
    )
    op.add_column(
        'purchase_receipt_line',
        sa.Column('defect_item_id', sa.BigInteger(), nullable=True),
    )
    op.add_column(
        'purchase_receipt_line',
        sa.Column('disposal', sa.String(length=16), nullable=True),
    )
    op.add_column('purchase_return', sa.Column('audited_by', sa.BigInteger(), nullable=True))
    op.add_column('purchase_return', sa.Column('receipt_id', sa.BigInteger(), nullable=True))
    op.add_column(
        'purchase_return', sa.Column('receipt_no', sa.String(length=64), nullable=True)
    )
    op.add_column('purchase_return', sa.Column('po_id', sa.BigInteger(), nullable=True))
    op.add_column('purchase_return', sa.Column('po_no', sa.String(length=64), nullable=True))
    op.add_column(
        'purchase_return_line',
        sa.Column('receipt_line_id', sa.BigInteger(), nullable=True),
    )
    op.create_index(
        'ix_purchase_return_receipt_id', 'purchase_return', ['receipt_id'], unique=False
    )


def downgrade() -> None:
    op.drop_index('ix_purchase_return_receipt_id', table_name='purchase_return')
    with op.batch_alter_table('purchase_return_line') as batch:
        batch.drop_column('receipt_line_id')
    with op.batch_alter_table('purchase_return') as batch:
        batch.drop_column('po_no')
        batch.drop_column('po_id')
        batch.drop_column('receipt_no')
        batch.drop_column('receipt_id')
        batch.drop_column('audited_by')
    with op.batch_alter_table('purchase_receipt_line') as batch:
        batch.drop_column('disposal')
        batch.drop_column('defect_item_id')
    with op.batch_alter_table('purchase_order_line') as batch:
        batch.drop_column('closed_qty')
