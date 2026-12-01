"""notification delivery log

告警通知通路打通所需的唯一结构变更：新增 ``notification_delivery``。

原有的 ``notification_rule``（事件 × 通道 × 收件人）、``notification_channel``
（通道接入配置）、``notification_setting``（免打扰）已经够用，缺的只是
「外部通道每一次投递的结果」。没有这张表，界面上只能看到站内信，无法回答
「企业微信到底发出去了没有 / 为什么没发」。

Revision ID: b1c9f2d7a341
Revises: b7c2f4a91e05
Create Date: 2026-11-07 18:00:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = 'b1c9f2d7a341'
down_revision = 'b7c2f4a91e05'
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    return table in inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _has_table('notification_delivery'):
        return
    op.create_table(
        'notification_delivery',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('channel', sa.String(length=16), nullable=False),
        sa.Column('event', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('rule_id', sa.BigInteger(), nullable=True),
        sa.Column('title', sa.String(length=128), nullable=False, server_default=''),
        sa.Column('target', sa.String(length=255), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='PENDING'),
        sa.Column('http_status', sa.Integer(), nullable=True),
        sa.Column('error', sa.String(length=500), nullable=True),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('biz_type', sa.String(length=32), nullable=True),
        sa.Column('biz_id', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_notification_delivery_tenant_id', 'notification_delivery',
                    ['tenant_id'])
    op.create_index('ix_notification_delivery_channel', 'notification_delivery', ['channel'])
    op.create_index('ix_notification_delivery_event', 'notification_delivery', ['event'])
    op.create_index('ix_notification_delivery_status', 'notification_delivery', ['status'])


def downgrade() -> None:
    if not _has_table('notification_delivery'):
        return
    op.drop_table('notification_delivery')
