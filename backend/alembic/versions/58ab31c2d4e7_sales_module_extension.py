"""销售域扩列：履约助手 / 送货单 / 退货来源

* ``sales_order.address``：收货地址
* ``sales_order_line.is_make_to_order``：按单生产标记（履约助手据此推荐安排生产）
* ``shipment.carrier/contact_name/contact_phone/address/audited_by``：承运商与送货单收件信息
* ``sales_return.source_shipment_id/source_shipment_no/is_rework/audited_by``：退货来源发货单、是否返工

Revision ID: 58ab31c2d4e7
Revises: 47fd47964f56
Create Date: 2026-11-02 10:12:40.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '58ab31c2d4e7'
down_revision = '47fd47964f56'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('sales_order', sa.Column('address', sa.String(length=255), nullable=True))
    op.add_column(
        'sales_order_line',
        sa.Column('is_make_to_order', sa.Integer(), nullable=False, server_default='0'),
    )
    op.add_column('shipment', sa.Column('carrier', sa.String(length=32), nullable=True))
    op.add_column('shipment', sa.Column('contact_name', sa.String(length=50), nullable=True))
    op.add_column('shipment', sa.Column('contact_phone', sa.String(length=20), nullable=True))
    op.add_column('shipment', sa.Column('address', sa.String(length=255), nullable=True))
    op.add_column('shipment', sa.Column('audited_by', sa.BigInteger(), nullable=True))
    op.add_column('sales_return', sa.Column('source_shipment_id', sa.BigInteger(), nullable=True))
    op.add_column(
        'sales_return', sa.Column('source_shipment_no', sa.String(length=64), nullable=True)
    )
    op.add_column(
        'sales_return',
        sa.Column('is_rework', sa.Integer(), nullable=False, server_default='0'),
    )
    op.add_column('sales_return', sa.Column('audited_by', sa.BigInteger(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('sales_return') as batch:
        batch.drop_column('audited_by')
        batch.drop_column('is_rework')
        batch.drop_column('source_shipment_no')
        batch.drop_column('source_shipment_id')
    with op.batch_alter_table('shipment') as batch:
        batch.drop_column('audited_by')
        batch.drop_column('address')
        batch.drop_column('contact_phone')
        batch.drop_column('contact_name')
        batch.drop_column('carrier')
    with op.batch_alter_table('sales_order_line') as batch:
        batch.drop_column('is_make_to_order')
    with op.batch_alter_table('sales_order') as batch:
        batch.drop_column('address')
