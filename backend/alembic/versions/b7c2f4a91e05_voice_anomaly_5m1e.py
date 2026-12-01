"""voice anomaly ASR & 5M1E assignment

语音报异常（AI-011~023）落地所需的结构变更：

* ``voice_log``：新增 ``mode`` / ``intent`` / ``anomaly_call_id`` / ``asr_provider`` /
  ``transcribe_ms``。语音不再只是"报工入口"，还是一个带语义结果的通道，所以
  需要区分用途、留存大模型理解结果、并回溯到它生成的安灯单。
* ``voice_config``：新增 ASR 额度/超时/异常开关/大模型开关/音频留存开关。
  **音频留存默认 0**——默认不落盘，只有显式打开才把录音写到 ``backend/var/voice``。
* ``andon_call``：新增 5M1E 分类、工位、症状关键词、命中的知识条目、来源语音记录、
  直接责任人。安灯单因此能在看板上按"人机料法测环"聚合。
* ``anomaly_assign_rule``：异常责任人分派规则（新表）。按 5M1E × 工序/设备/班组
  的优先级匹配到具体的人，匹配不到再回落到角色成员。

Revision ID: b7c2f4a91e05
Revises: e8a4c1f7d920
Create Date: 2026-11-08 10:00:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = 'b7c2f4a91e05'
down_revision = 'e8a4c1f7d920'
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    return table in inspect(op.get_bind()).get_table_names()


def _columns(table: str) -> set[str]:
    inspector = inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {column['name'] for column in inspector.get_columns(table)}


def _add(table: str, columns: list[sa.Column]) -> None:
    existing = _columns(table)
    if not existing:
        return
    with op.batch_alter_table(table, schema=None) as batch_op:
        for column in columns:
            if column.name in existing:
                continue
            batch_op.add_column(column)


def upgrade() -> None:
    # ------------------------------------------------------------ voice_log
    _add(
        'voice_log',
        [
            sa.Column('mode', sa.String(length=16), nullable=False,
                      server_default='REPORT'),
            sa.Column('intent', sa.JSON(), nullable=True),
            sa.Column('anomaly_call_id', sa.BigInteger(), nullable=True),
            sa.Column('asr_provider', sa.String(length=32), nullable=True),
            sa.Column('transcribe_ms', sa.Integer(), nullable=True),
        ],
    )
    with op.batch_alter_table('voice_log', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_voice_log_mode'), ['mode'], unique=False)
        batch_op.create_index(
            batch_op.f('ix_voice_log_anomaly_call_id'), ['anomaly_call_id'], unique=False
        )

    # --------------------------------------------------------- voice_config
    _add(
        'voice_config',
        [
            sa.Column('asr_daily_quota', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('asr_timeout_ms', sa.Integer(), nullable=False, server_default='8000'),
            sa.Column('anomaly_enabled', sa.SmallInteger(), nullable=False,
                      server_default='1'),
            sa.Column('llm_intent_enabled', sa.SmallInteger(), nullable=False,
                      server_default='1'),
            sa.Column('keep_audio', sa.SmallInteger(), nullable=False, server_default='0'),
        ],
    )

    # ---------------------------------------------------------- andon_call
    _add(
        'andon_call',
        [
            sa.Column('category_5m1e', sa.String(length=16), nullable=True),
            sa.Column('workstation', sa.String(length=64), nullable=True),
            sa.Column('knowledge_ids', sa.JSON(), nullable=True),
            sa.Column('symptom_keywords', sa.JSON(), nullable=True),
            sa.Column('voice_log_id', sa.BigInteger(), nullable=True),
            sa.Column('assignee_id', sa.BigInteger(), nullable=True),
            sa.Column('assignee_name', sa.String(length=50), nullable=True),
        ],
    )
    with op.batch_alter_table('andon_call', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_andon_call_category_5m1e'), ['category_5m1e'], unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_andon_call_voice_log_id'), ['voice_log_id'], unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_andon_call_assignee_id'), ['assignee_id'], unique=False
        )

    # ------------------------------------------------- anomaly_assign_rule
    if not _has_table('anomaly_assign_rule'):
        op.create_table(
            'anomaly_assign_rule',
            sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column('tenant_id', sa.BigInteger(), nullable=False),
            sa.Column('name', sa.String(length=64), nullable=False),
            sa.Column('category_5m1e', sa.String(length=16), nullable=False,
                      server_default='*'),
            sa.Column('process_id', sa.BigInteger(), nullable=True),
            sa.Column('device_id', sa.BigInteger(), nullable=True),
            sa.Column('team_id', sa.BigInteger(), nullable=True),
            sa.Column('assignee_source', sa.String(length=24), nullable=False,
                      server_default='ROLE'),
            sa.Column('assignee_role', sa.String(length=16), nullable=True),
            sa.Column('assignee_id', sa.BigInteger(), nullable=True),
            sa.Column('priority', sa.Integer(), nullable=False, server_default='100'),
            sa.Column('notify_channel', sa.String(length=32), nullable=False,
                      server_default='INBOX'),
            sa.Column('enabled', sa.SmallInteger(), nullable=False, server_default='1'),
            sa.Column('status', sa.String(length=20), nullable=False,
                      server_default='ACTIVE'),
            sa.Column('remark', sa.String(length=500), nullable=True),
            sa.Column('created_by', sa.BigInteger(), nullable=True),
            sa.Column('updated_by', sa.BigInteger(), nullable=True),
            sa.Column('is_deleted', sa.SmallInteger(), nullable=False, server_default='0'),
            sa.Column('deleted_at', sa.DateTime(), nullable=True),
            sa.Column('deleted_by', sa.BigInteger(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint('id', name=op.f('pk_anomaly_assign_rule')),
        )
        with op.batch_alter_table('anomaly_assign_rule', schema=None) as batch_op:
            batch_op.create_index(
                batch_op.f('ix_anomaly_assign_rule_tenant_id'), ['tenant_id'], unique=False
            )
            batch_op.create_index(
                batch_op.f('ix_anomaly_assign_rule_category_5m1e'),
                ['category_5m1e'], unique=False,
            )
            batch_op.create_index(
                batch_op.f('ix_anomaly_assign_rule_priority'), ['priority'], unique=False
            )
            batch_op.create_index(
                batch_op.f('ix_anomaly_assign_rule_enabled'), ['enabled'], unique=False
            )
            batch_op.create_index(
                batch_op.f('ix_anomaly_assign_rule_is_deleted'), ['is_deleted'],
                unique=False,
            )


def downgrade() -> None:
    if _has_table('anomaly_assign_rule'):
        with op.batch_alter_table('anomaly_assign_rule', schema=None) as batch_op:
            for name in (
                'ix_anomaly_assign_rule_is_deleted',
                'ix_anomaly_assign_rule_enabled',
                'ix_anomaly_assign_rule_priority',
                'ix_anomaly_assign_rule_category_5m1e',
                'ix_anomaly_assign_rule_tenant_id',
            ):
                batch_op.drop_index(name)
        op.drop_table('anomaly_assign_rule')

    with op.batch_alter_table('andon_call', schema=None) as batch_op:
        for name in (
            'ix_andon_call_assignee_id',
            'ix_andon_call_voice_log_id',
            'ix_andon_call_category_5m1e',
        ):
            batch_op.drop_index(name)
        for column in ('assignee_name', 'assignee_id', 'voice_log_id',
                       'symptom_keywords', 'knowledge_ids', 'workstation',
                       'category_5m1e'):
            batch_op.drop_column(column)

    with op.batch_alter_table('voice_config', schema=None) as batch_op:
        for column in ('keep_audio', 'llm_intent_enabled', 'anomaly_enabled',
                       'asr_timeout_ms', 'asr_daily_quota'):
            batch_op.drop_column(column)

    with op.batch_alter_table('voice_log', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_voice_log_anomaly_call_id'))
        batch_op.drop_index(batch_op.f('ix_voice_log_mode'))
        for column in ('transcribe_ms', 'asr_provider', 'anomaly_call_id', 'intent',
                       'mode'):
            batch_op.drop_column(column)
