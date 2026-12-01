"""第四批：图纸 / 排产甘特与安灯 / 售后与语音报工 / 开放平台与标签打印

新增表（P2 与生态，第四批）：

* ``open_app`` / ``open_nonce`` / ``open_idempotency`` / ``open_api_call_stat``
  —— 开放平台（IF-21）：应用密钥、HMAC 防重放、写接口幂等、调用日汇总
* ``webhook_endpoint`` / ``webhook_delivery`` —— Webhook 订阅与投递（IF-22，
  至少一次投递 + 指数退避 + 死信重放）
* ``label_template`` / ``label_print_job`` —— 标签模板与打印流水（WM-036~040，
  TSPL/CPCL/ZPL 指令留痕，支持重打）
* ``voice_log`` / ``voice_config`` —— 语音报工留痕与配置（AI-011~022，BR-86
  要求原始转写与解析结果必须留痕）

第四批其余功能（RD-001~009 图纸、MF-011~016 排产甘特、MF-055~059 安灯、
AS-001~023 售后）复用既有表结构，不需要新增列，故本迁移只建表。

本迁移**幂等**：项目运行时用 ``create_all`` 建表，因此存在"物理表已存在但
``alembic_version`` 落后"的库；所有 DDL 都先探测再执行，重复运行不会报错。

Revision ID: b6f1c8d47a20
Revises: d4e2a71c9f38
Create Date: 2026-11-20 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "b6f1c8d47a20"
down_revision = "d4e2a71c9f38"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    # 建表顺序无关（这些表之间没有外键约束，租户隔离靠 tenant_id 逻辑约束）
    if 'open_app' not in _tables():
        op.create_table('open_app',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('app_key', sa.String(length=64), nullable=False),
        sa.Column('app_name', sa.String(length=128), nullable=False),
        sa.Column('app_secret_cipher', sa.Text(), nullable=True),
        sa.Column('secret_hint', sa.String(length=16), nullable=True),
        sa.Column('secret_version', sa.Integer(), nullable=False),
        sa.Column('scopes', sa.String(length=500), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('rate_limit_per_hour', sa.Integer(), nullable=False),
        sa.Column('ip_whitelist', sa.String(length=500), nullable=True),
        sa.Column('contact', sa.String(length=128), nullable=True),
        sa.Column('last_used_at', sa.DateTime(), nullable=True),
        sa.Column('call_count', sa.BigInteger(), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_open_app'))
        )
        op.create_index(op.f('ix_open_app_app_key'), 'open_app', ['app_key'], unique=False)
        op.create_index(op.f('ix_open_app_is_deleted'), 'open_app', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_open_app_status'), 'open_app', ['status'], unique=False)
        op.create_index(op.f('ix_open_app_tenant_id'), 'open_app', ['tenant_id'], unique=False)

    if 'open_nonce' not in _tables():
        op.create_table('open_nonce',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('app_id', sa.BigInteger(), nullable=False),
        sa.Column('nonce', sa.String(length=64), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_open_nonce'))
        )
        op.create_index(op.f('ix_open_nonce_app_id'), 'open_nonce', ['app_id'], unique=False)
        op.create_index(op.f('ix_open_nonce_expires_at'), 'open_nonce', ['expires_at'], unique=False)
        op.create_index(op.f('ix_open_nonce_nonce'), 'open_nonce', ['nonce'], unique=False)
        op.create_index(op.f('ix_open_nonce_tenant_id'), 'open_nonce', ['tenant_id'], unique=False)

    if 'open_idempotency' not in _tables():
        op.create_table('open_idempotency',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('app_id', sa.BigInteger(), nullable=True),
        sa.Column('external_id', sa.String(length=128), nullable=False),
        sa.Column('method', sa.String(length=8), nullable=True),
        sa.Column('path', sa.String(length=255), nullable=True),
        sa.Column('status_code', sa.Integer(), nullable=False),
        sa.Column('response', sa.JSON(), nullable=True),
        sa.Column('hit_count', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_open_idempotency'))
        )
        op.create_index(op.f('ix_open_idempotency_app_id'), 'open_idempotency', ['app_id'], unique=False)
        op.create_index(op.f('ix_open_idempotency_external_id'), 'open_idempotency', ['external_id'], unique=False)
        op.create_index(op.f('ix_open_idempotency_tenant_id'), 'open_idempotency', ['tenant_id'], unique=False)

    if 'webhook_endpoint' not in _tables():
        op.create_table('webhook_endpoint',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('code', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('url', sa.String(length=500), nullable=False),
        sa.Column('secret_cipher', sa.Text(), nullable=True),
        sa.Column('secret_hint', sa.String(length=16), nullable=True),
        sa.Column('events', sa.JSON(), nullable=True),
        sa.Column('headers', sa.JSON(), nullable=True),
        sa.Column('enabled', sa.SmallInteger(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('fail_streak', sa.Integer(), nullable=False),
        sa.Column('last_success_at', sa.DateTime(), nullable=True),
        sa.Column('last_failure_at', sa.DateTime(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_webhook_endpoint'))
        )
        op.create_index(op.f('ix_webhook_endpoint_code'), 'webhook_endpoint', ['code'], unique=False)
        op.create_index(op.f('ix_webhook_endpoint_enabled'), 'webhook_endpoint', ['enabled'], unique=False)
        op.create_index(op.f('ix_webhook_endpoint_is_deleted'), 'webhook_endpoint', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_webhook_endpoint_tenant_id'), 'webhook_endpoint', ['tenant_id'], unique=False)

    if 'webhook_delivery' not in _tables():
        op.create_table('webhook_delivery',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('event_id', sa.String(length=64), nullable=False),
        sa.Column('endpoint_id', sa.BigInteger(), nullable=True),
        sa.Column('endpoint_url', sa.String(length=500), nullable=True),
        sa.Column('event_type', sa.String(length=64), nullable=False),
        sa.Column('entity', sa.String(length=64), nullable=True),
        sa.Column('entity_id', sa.BigInteger(), nullable=True),
        sa.Column('payload', sa.JSON(), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('next_retry_at', sa.DateTime(), nullable=True),
        sa.Column('last_status_code', sa.Integer(), nullable=True),
        sa.Column('last_error', sa.String(length=500), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=True),
        sa.Column('signature', sa.String(length=128), nullable=True),
        sa.Column('delivered_at', sa.DateTime(), nullable=True),
        sa.Column('replay_of_id', sa.BigInteger(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_webhook_delivery'))
        )
        op.create_index(op.f('ix_webhook_delivery_endpoint_id'), 'webhook_delivery', ['endpoint_id'], unique=False)
        op.create_index(op.f('ix_webhook_delivery_event_id'), 'webhook_delivery', ['event_id'], unique=False)
        op.create_index(op.f('ix_webhook_delivery_event_type'), 'webhook_delivery', ['event_type'], unique=False)
        op.create_index(op.f('ix_webhook_delivery_next_retry_at'), 'webhook_delivery', ['next_retry_at'], unique=False)
        op.create_index(op.f('ix_webhook_delivery_status'), 'webhook_delivery', ['status'], unique=False)
        op.create_index(op.f('ix_webhook_delivery_tenant_id'), 'webhook_delivery', ['tenant_id'], unique=False)

    if 'open_api_call_stat' not in _tables():
        op.create_table('open_api_call_stat',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('app_id', sa.BigInteger(), nullable=True),
        sa.Column('stat_date', sa.Date(), nullable=False),
        sa.Column('path', sa.String(length=255), nullable=True),
        sa.Column('total', sa.Integer(), nullable=False),
        sa.Column('success', sa.Integer(), nullable=False),
        sa.Column('failed', sa.Integer(), nullable=False),
        sa.Column('avg_ms', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_open_api_call_stat'))
        )
        op.create_index(op.f('ix_open_api_call_stat_app_id'), 'open_api_call_stat', ['app_id'], unique=False)
        op.create_index(op.f('ix_open_api_call_stat_stat_date'), 'open_api_call_stat', ['stat_date'], unique=False)
        op.create_index(op.f('ix_open_api_call_stat_tenant_id'), 'open_api_call_stat', ['tenant_id'], unique=False)

    if 'voice_log' not in _tables():
        op.create_table('voice_log',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('raw_text', sa.Text(), nullable=True),
        sa.Column('audio_key', sa.String(length=255), nullable=True),
        sa.Column('parse_result', sa.JSON(), nullable=True),
        sa.Column('normalized_text', sa.Text(), nullable=True),
        sa.Column('confidence', sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column('degraded', sa.SmallInteger(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('round_no', sa.Integer(), nullable=False),
        sa.Column('reporter_id', sa.BigInteger(), nullable=True),
        sa.Column('reporter_name', sa.String(length=50), nullable=True),
        sa.Column('proxy_flag', sa.SmallInteger(), nullable=False),
        sa.Column('matched_wo_id', sa.BigInteger(), nullable=True),
        sa.Column('matched_task_id', sa.BigInteger(), nullable=True),
        sa.Column('report_id', sa.BigInteger(), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=True),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_voice_log'))
        )
        op.create_index(op.f('ix_voice_log_degraded'), 'voice_log', ['degraded'], unique=False)
        op.create_index(op.f('ix_voice_log_is_deleted'), 'voice_log', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_voice_log_report_id'), 'voice_log', ['report_id'], unique=False)
        op.create_index(op.f('ix_voice_log_reporter_id'), 'voice_log', ['reporter_id'], unique=False)
        op.create_index(op.f('ix_voice_log_status'), 'voice_log', ['status'], unique=False)
        op.create_index(op.f('ix_voice_log_tenant_id'), 'voice_log', ['tenant_id'], unique=False)

    if 'label_template' not in _tables():
        op.create_table('label_template',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('code', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('scene', sa.String(length=16), nullable=False),
        sa.Column('width_mm', sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column('height_mm', sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column('gap_mm', sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column('protocol', sa.String(length=8), nullable=False),
        sa.Column('items', sa.JSON(), nullable=True),
        sa.Column('variables', sa.JSON(), nullable=True),
        sa.Column('barcode_type', sa.String(length=16), nullable=False),
        sa.Column('barcode_mode', sa.String(length=16), nullable=False),
        sa.Column('is_default', sa.SmallInteger(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_label_template'))
        )
        op.create_index(op.f('ix_label_template_code'), 'label_template', ['code'], unique=False)
        op.create_index(op.f('ix_label_template_is_default'), 'label_template', ['is_default'], unique=False)
        op.create_index(op.f('ix_label_template_is_deleted'), 'label_template', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_label_template_protocol'), 'label_template', ['protocol'], unique=False)
        op.create_index(op.f('ix_label_template_scene'), 'label_template', ['scene'], unique=False)
        op.create_index(op.f('ix_label_template_tenant_id'), 'label_template', ['tenant_id'], unique=False)

    if 'label_print_job' not in _tables():
        op.create_table('label_print_job',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('job_no', sa.String(length=64), nullable=True),
        sa.Column('template_id', sa.BigInteger(), nullable=True),
        sa.Column('template_code', sa.String(length=64), nullable=True),
        sa.Column('scene', sa.String(length=16), nullable=True),
        sa.Column('protocol', sa.String(length=8), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=True),
        sa.Column('content', sa.Text(), nullable=True),
        sa.Column('copies', sa.Integer(), nullable=False),
        sa.Column('printer_name', sa.String(length=128), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('biz_type', sa.String(length=32), nullable=True),
        sa.Column('biz_id', sa.BigInteger(), nullable=True),
        sa.Column('operator_id', sa.BigInteger(), nullable=True),
        sa.Column('operator_name', sa.String(length=50), nullable=True),
        sa.Column('reprint_of_id', sa.BigInteger(), nullable=True),
        sa.Column('error', sa.String(length=500), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_label_print_job'))
        )
        op.create_index(op.f('ix_label_print_job_biz_type'), 'label_print_job', ['biz_type'], unique=False)
        op.create_index(op.f('ix_label_print_job_job_no'), 'label_print_job', ['job_no'], unique=False)
        op.create_index(op.f('ix_label_print_job_scene'), 'label_print_job', ['scene'], unique=False)
        op.create_index(op.f('ix_label_print_job_status'), 'label_print_job', ['status'], unique=False)
        op.create_index(op.f('ix_label_print_job_template_id'), 'label_print_job', ['template_id'], unique=False)
        op.create_index(op.f('ix_label_print_job_tenant_id'), 'label_print_job', ['tenant_id'], unique=False)

    if 'voice_config' not in _tables():
        op.create_table('voice_config',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('enabled', sa.SmallInteger(), nullable=False),
        sa.Column('asr_provider', sa.String(length=32), nullable=True),
        sa.Column('asr_endpoint', sa.String(length=255), nullable=True),
        sa.Column('confirm_required', sa.SmallInteger(), nullable=False),
        sa.Column('max_rounds', sa.Integer(), nullable=False),
        sa.Column('degrade_after_failures', sa.Integer(), nullable=False),
        sa.Column('over_qty_ratio', sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column('aliases', sa.JSON(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_voice_config'))
        )
        op.create_index(op.f('ix_voice_config_tenant_id'), 'voice_config', ['tenant_id'], unique=True)


def downgrade() -> None:
    # 逆序删除；``create_all`` 建出的库虽然不会走到这里，但降级要保持对称
    for name in (
        "voice_config",
        "label_print_job",
        "label_template",
        "voice_log",
        "open_api_call_stat",
        "webhook_delivery",
        "webhook_endpoint",
        "open_idempotency",
        "open_nonce",
        "open_app",
    ):
        if name in _tables():
            op.drop_table(name)
