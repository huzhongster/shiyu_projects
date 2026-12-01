"""agent market (7 tables)

AI 原生能力层 —— Agent 市场的持久化底座：

* ``agent_catalog``：6 个 Agent 的卡片与阈值配置（``config`` 只存**与默认值的差异**，
  默认值在 ``app/agents/registry.py`` 里，改默认值不需要写数据迁移）；
* ``agent_run``：每次运行一行，含 token 与耗时，配额按 ``trigger`` 统计；
* ``agent_message``：运行轨迹（工具调用 + 最终回答），前端「运行详情」用；
* ``agent_finding``：主动预警。``(tenant, agent, finding_key, brief_date)`` 唯一，
  保证同一天重复巡检不会刷出重复预警；
* ``agent_suggestion``：派工 / 根因 / 异常处置建议，等人「采纳 / 驳回」；
* ``agent_action_log``：Agent 触发的写操作台账（``idempotency_key`` 防重复下发）；
* ``employee_skill``：技能矩阵，派工 Agent 的技能维度数据源。

顺带把当前三个 head 合并成一个，``alembic upgrade head`` 不再报多头。

Revision ID: a7d3e5c9b2f4
Revises: 9c1f4a2b7e30, c4a7e3b91f52, b1c9f2d7a341
Create Date: 2026-11-20 10:00:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = 'a7d3e5c9b2f4'
down_revision = ('9c1f4a2b7e30', 'c4a7e3b91f52', 'b1c9f2d7a341')
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    return table in inspect(op.get_bind()).get_table_names()


def _common() -> list[sa.Column]:  # type: ignore[valid-type]
    return [
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    ]


def upgrade() -> None:
    if not _has_table('agent_catalog'):
        op.create_table(
            'agent_catalog',
            sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column('tenant_id', sa.BigInteger(), nullable=False),
            sa.Column('code', sa.String(length=32), nullable=False),
            sa.Column('name', sa.String(length=64), nullable=False, server_default=''),
            sa.Column('category', sa.String(length=32), nullable=False, server_default=''),
            sa.Column('scene', sa.String(length=255), nullable=False, server_default=''),
            sa.Column('enabled', sa.SmallInteger(), nullable=False, server_default='1'),
            sa.Column('patrol', sa.SmallInteger(), nullable=False, server_default='0'),
            sa.Column('sort_no', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('config', sa.JSON(), nullable=True),
            sa.Column('last_run_at', sa.DateTime(), nullable=True),
            sa.Column('run_count', sa.Integer(), nullable=False, server_default='0'),
            *_common(),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_catalog')),
        )
        with op.batch_alter_table('agent_catalog', schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f('ix_agent_catalog_tenant_id'), ['tenant_id'], unique=False
            )
            batch_op.create_index(
                'uq_agent_catalog_tenant_code', ['tenant_id', 'code'], unique=True
            )

    if not _has_table('agent_run'):
        op.create_table(
            'agent_run',
            sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column('tenant_id', sa.BigInteger(), nullable=False),
            sa.Column('agent_code', sa.String(length=32), nullable=False),
            sa.Column('thread_id', sa.String(length=64), nullable=False, server_default=''),
            sa.Column('trigger', sa.String(length=16), nullable=False, server_default='USER'),
            sa.Column('status', sa.String(length=16), nullable=False, server_default='RUNNING'),
            sa.Column('input', sa.JSON(), nullable=True),
            sa.Column('output', sa.JSON(), nullable=True),
            sa.Column('summary', sa.String(length=500), nullable=True),
            sa.Column('model', sa.String(length=128), nullable=True),
            sa.Column('token_in', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('token_out', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('steps', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('elapsed_ms', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('error_code', sa.Integer(), nullable=True),
            sa.Column('error_message', sa.String(length=500), nullable=True),
            sa.Column('operator_id', sa.BigInteger(), nullable=True),
            sa.Column('operator_name', sa.String(length=64), nullable=True),
            sa.Column('finished_at', sa.DateTime(), nullable=True),
            *_common(),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_run')),
        )
        with op.batch_alter_table('agent_run', schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f('ix_agent_run_tenant_id'), ['tenant_id'], unique=False
            )
            batch_op.create_index(
                'ix_agent_run_tenant_code_time',
                ['tenant_id', 'agent_code', 'created_at'], unique=False
            )
            batch_op.create_index(
                'ix_agent_run_thread', ['tenant_id', 'thread_id'], unique=False
            )

    if not _has_table('agent_message'):
        op.create_table(
            'agent_message',
            sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column('tenant_id', sa.BigInteger(), nullable=False),
            sa.Column('run_id', sa.BigInteger(), nullable=False),
            sa.Column('thread_id', sa.String(length=64), nullable=False, server_default=''),
            sa.Column('seq', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('role', sa.String(length=16), nullable=False, server_default='assistant'),
            sa.Column('content', sa.Text(), nullable=True),
            sa.Column('tool_name', sa.String(length=64), nullable=True),
            sa.Column('payload', sa.JSON(), nullable=True),
            *_common(),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_message')),
        )
        with op.batch_alter_table('agent_message', schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f('ix_agent_message_tenant_id'), ['tenant_id'], unique=False
            )
            batch_op.create_index(
                'ix_agent_message_run_seq', ['run_id', 'seq'], unique=False
            )

    if not _has_table('agent_finding'):
        op.create_table(
            'agent_finding',
            sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column('tenant_id', sa.BigInteger(), nullable=False),
            sa.Column('agent_code', sa.String(length=32), nullable=False,
                      server_default='risk_patrol'),
            sa.Column('run_id', sa.BigInteger(), nullable=True),
            sa.Column('brief_date', sa.Date(), nullable=False),
            sa.Column('finding_key', sa.String(length=128), nullable=False),
            sa.Column('level', sa.String(length=8), nullable=False, server_default='MEDIUM'),
            sa.Column('category', sa.String(length=32), nullable=False, server_default='OTHER'),
            sa.Column('title', sa.String(length=255), nullable=False, server_default=''),
            sa.Column('detail', sa.Text(), nullable=True),
            sa.Column('entity_type', sa.String(length=32), nullable=True),
            sa.Column('entity_id', sa.BigInteger(), nullable=True),
            sa.Column('entity_no', sa.String(length=64), nullable=True),
            sa.Column('metrics', sa.JSON(), nullable=True),
            sa.Column('evidence', sa.JSON(), nullable=True),
            sa.Column('status', sa.String(length=16), nullable=False, server_default='OPEN'),
            sa.Column('handled_by', sa.BigInteger(), nullable=True),
            sa.Column('handled_name', sa.String(length=64), nullable=True),
            sa.Column('handled_at', sa.DateTime(), nullable=True),
            sa.Column('handled_note', sa.String(length=255), nullable=True),
            *_common(),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_finding')),
        )
        with op.batch_alter_table('agent_finding', schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f('ix_agent_finding_tenant_id'), ['tenant_id'], unique=False
            )
            batch_op.create_index(
                'uq_agent_finding_key',
                ['tenant_id', 'agent_code', 'finding_key', 'brief_date'], unique=True
            )
            batch_op.create_index(
                'ix_agent_finding_open',
                ['tenant_id', 'status', 'level', 'created_at'], unique=False
            )

    if not _has_table('agent_suggestion'):
        op.create_table(
            'agent_suggestion',
            sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column('tenant_id', sa.BigInteger(), nullable=False),
            sa.Column('agent_code', sa.String(length=32), nullable=False),
            sa.Column('run_id', sa.BigInteger(), nullable=True),
            sa.Column('kind', sa.String(length=24), nullable=False, server_default='DISPATCH'),
            sa.Column('status', sa.String(length=16), nullable=False, server_default='PENDING'),
            sa.Column('title', sa.String(length=255), nullable=False, server_default=''),
            sa.Column('summary', sa.Text(), nullable=True),
            sa.Column('payload', sa.JSON(), nullable=True),
            sa.Column('confidence', sa.Float(), nullable=True),
            sa.Column('ref_type', sa.String(length=32), nullable=True),
            sa.Column('ref_id', sa.BigInteger(), nullable=True),
            sa.Column('ref_no', sa.String(length=64), nullable=True),
            sa.Column('decided_by', sa.BigInteger(), nullable=True),
            sa.Column('decided_name', sa.String(length=64), nullable=True),
            sa.Column('decided_at', sa.DateTime(), nullable=True),
            sa.Column('decided_note', sa.String(length=255), nullable=True),
            *_common(),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_suggestion')),
        )
        with op.batch_alter_table('agent_suggestion', schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f('ix_agent_suggestion_tenant_id'), ['tenant_id'], unique=False
            )
            batch_op.create_index(
                'ix_agent_suggestion_pending',
                ['tenant_id', 'status', 'kind', 'created_at'], unique=False
            )

    if not _has_table('agent_action_log'):
        op.create_table(
            'agent_action_log',
            sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column('tenant_id', sa.BigInteger(), nullable=False),
            sa.Column('run_id', sa.BigInteger(), nullable=True),
            sa.Column('agent_code', sa.String(length=32), nullable=False, server_default=''),
            sa.Column('action', sa.String(length=64), nullable=False),
            sa.Column('target_type', sa.String(length=32), nullable=True),
            sa.Column('target_id', sa.BigInteger(), nullable=True),
            sa.Column('payload', sa.JSON(), nullable=True),
            sa.Column('result', sa.JSON(), nullable=True),
            sa.Column('ok', sa.SmallInteger(), nullable=False, server_default='1'),
            sa.Column('idempotency_key', sa.String(length=128), nullable=True),
            sa.Column('operator_id', sa.BigInteger(), nullable=True),
            sa.Column('operator_name', sa.String(length=64), nullable=True),
            *_common(),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_action_log')),
        )
        with op.batch_alter_table('agent_action_log', schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f('ix_agent_action_log_tenant_id'), ['tenant_id'], unique=False
            )
            batch_op.create_index(
                'ix_agent_action_log_lookup',
                ['tenant_id', 'agent_code', 'created_at'], unique=False
            )

    if not _has_table('employee_skill'):
        op.create_table(
            'employee_skill',
            sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column('tenant_id', sa.BigInteger(), nullable=False),
            sa.Column('employee_id', sa.BigInteger(), nullable=False),
            sa.Column('process_id', sa.BigInteger(), nullable=False),
            sa.Column('level', sa.SmallInteger(), nullable=False, server_default='2'),
            sa.Column('efficiency', sa.Float(), nullable=False, server_default='1.0'),
            sa.Column('cert_no', sa.String(length=64), nullable=True),
            sa.Column('cert_date', sa.Date(), nullable=True),
            sa.Column('expire_date', sa.Date(), nullable=True),
            sa.Column('remark', sa.String(length=255), nullable=True),
            *_common(),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_employee_skill')),
        )
        with op.batch_alter_table('employee_skill', schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f('ix_employee_skill_tenant_id'), ['tenant_id'], unique=False
            )
            batch_op.create_index(
                'uq_employee_skill',
                ['tenant_id', 'employee_id', 'process_id'], unique=True
            )
            batch_op.create_index(
                'ix_employee_skill_process',
                ['tenant_id', 'process_id', 'level'], unique=False
            )


def downgrade() -> None:
    for table in ('employee_skill', 'agent_action_log', 'agent_suggestion',
                  'agent_finding', 'agent_message', 'agent_run', 'agent_catalog'):
        if _has_table(table):
            op.drop_table(table)
