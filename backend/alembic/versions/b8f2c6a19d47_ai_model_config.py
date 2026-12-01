"""ai model config

大模型接入配置（F-SYS-012）：租户级单条记录，保存即生效。

* ``ai_model_config``：服务商 / Base URL / 模型名 / 加密后的 API Key / 采样参数 /
  最近一次连通性测试结果；
* ``api_key_cipher`` 存 ``enc:v1:`` 前缀的 Fernet 密文，根密钥来自 ``APP_SECRET_KEY``。

Revision ID: b8f2c6a19d47
Revises: 7c4d9e2a1f83
Create Date: 2026-11-01 09:20:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = 'b8f2c6a19d47'
down_revision = '7c4d9e2a1f83'
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    return table in inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _has_table('ai_model_config'):
        return
    op.create_table(
        'ai_model_config',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('provider', sa.String(length=32), nullable=False),
        sa.Column('base_url', sa.String(length=255), nullable=False),
        sa.Column('model', sa.String(length=128), nullable=False),
        sa.Column('api_key_cipher', sa.Text(), nullable=True),
        sa.Column('api_key_hint', sa.String(length=16), nullable=True),
        sa.Column('enabled', sa.SmallInteger(), nullable=False),
        sa.Column('temperature', sa.Float(), nullable=False),
        sa.Column('max_tokens', sa.Integer(), nullable=False),
        sa.Column('timeout_sec', sa.Integer(), nullable=False),
        sa.Column('last_test_at', sa.DateTime(), nullable=True),
        sa.Column('last_test_ok', sa.SmallInteger(), nullable=True),
        sa.Column('last_test_stage', sa.String(length=16), nullable=True),
        sa.Column('last_test_message', sa.String(length=255), nullable=True),
        sa.Column('last_test_latency_ms', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_model_config')),
    )
    op.create_index(
        op.f('ix_ai_model_config_tenant_id'), 'ai_model_config', ['tenant_id'], unique=True
    )


def downgrade() -> None:
    if _has_table('ai_model_config'):
        op.drop_table('ai_model_config')
