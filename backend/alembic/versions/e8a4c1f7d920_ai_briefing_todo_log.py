"""ai briefing & todo action log

AI 原生重构 P0 的两张新表：

* ``ai_briefing``：AI 生产简报快照。一租户一天一条，``fact_hash`` 相同则直接复用，
  保证看板 / 大屏 / 晨会打印三处看到的是**同一份结论**；
* ``todo_action_log``：待办处置台账。待办本身是实时算出来的（没有持久行），
  所以用 ``todo_key`` + 可选 ``todo_ref`` 记录「谁在什么时候对哪条待办做了什么」。

Revision ID: e8a4c1f7d920
Revises: a3c9e14d7b52
Create Date: 2026-11-06 10:00:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = 'e8a4c1f7d920'
down_revision = 'a3c9e14d7b52'
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    return table in inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if not _has_table('ai_briefing'):
        op.create_table(
            'ai_briefing',
            sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column('tenant_id', sa.BigInteger(), nullable=False),
            sa.Column('brief_date', sa.Date(), nullable=False),
            sa.Column('fact_hash', sa.String(length=64), nullable=False),
            sa.Column('payload', sa.JSON(), nullable=True),
            sa.Column('model', sa.String(length=128), nullable=True),
            sa.Column('token_in', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('token_out', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('elapsed_ms', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('degraded', sa.SmallInteger(), nullable=False, server_default='0'),
            sa.Column('degrade_reason', sa.String(length=255), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_briefing')),
        )
        with op.batch_alter_table('ai_briefing', schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f('ix_ai_briefing_tenant_id'), ['tenant_id'], unique=False
            )
            batch_op.create_index(
                'uq_ai_briefing_tenant_date', ['tenant_id', 'brief_date'], unique=True
            )

    if not _has_table('todo_action_log'):
        op.create_table(
            'todo_action_log',
            sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column('tenant_id', sa.BigInteger(), nullable=False),
            sa.Column('todo_key', sa.String(length=64), nullable=False),
            sa.Column('todo_ref', sa.String(length=64), nullable=True),
            sa.Column('action', sa.String(length=16), nullable=False, server_default='ACK'),
            sa.Column('operator_id', sa.BigInteger(), nullable=True),
            sa.Column('operator_name', sa.String(length=64), nullable=True),
            sa.Column('note', sa.String(length=255), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_todo_action_log')),
        )
        with op.batch_alter_table('todo_action_log', schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f('ix_todo_action_log_tenant_id'), ['tenant_id'], unique=False
            )
            batch_op.create_index(
                'ix_todo_action_log_lookup', ['tenant_id', 'todo_key', 'created_at'], unique=False
            )


def downgrade() -> None:
    if _has_table('todo_action_log'):
        op.drop_table('todo_action_log')
    if _has_table('ai_briefing'):
        op.drop_table('ai_briefing')
