"""第四批（续）：图纸 / 排产甘特 / 安灯 / 售后建表 + 存量表补建

上一迁移 ``b6f1c8d47a20`` 只覆盖开放平台、标签与语音；本迁移补齐第四批业务域，
并顺带补建一批"此前仅由运行时 ``create_all`` 建过、迁移链里缺失"的存量表，
使 ``alembic upgrade head`` 在**空库**上也能得到与 ``create_all`` 一致的完整表集。

分组：

* 图纸管理：``drawing`` / ``drawing_version`` / ``drawing_link`` /
  ``drawing_access_log`` / ``drawing_snapshot``（版本受控、访问水印留痕、
  派工快照固化受控版本）
* 排产甘特：``capacity_calendar`` / ``capacity_exception`` / ``schedule_run``
  （产能日历与例外、拖拽与自动排产的运行留痕）
* 安灯异常：``andon_sla_rule`` / ``andon_call`` / ``andon_action``
  （SLA 时限规则、安灯单状态机、处置动作流水）
* 售后整域：``complaint`` / ``complaint_action`` / ``complaint_improvement`` /
  ``complaint_knowledge`` / ``after_sales_order`` / ``after_sales_cost``
* 存量补建：``material_plan`` / ``mrp_run`` / ``mrp_suggestion`` /
  ``cost_collect`` / ``cost_overhead_rule`` / ``cost_snapshot`` /
  ``finance_doc`` / ``finance_invoice`` / ``finance_allocation`` /
  ``statement_doc`` / ``statement_line``

本迁移同样**幂等**：所有建表先探测 ``_tables()``，重复执行不会报错。

Revision ID: c7a2e95f1b63
Revises: b6f1c8d47a20
Create Date: 2026-11-20 10:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "c7a2e95f1b63"
down_revision = "b6f1c8d47a20"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {i['name'] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    # ---- 存量表补列：开放平台调用方 / 事件名（IF-21 调用审计与投递统计）----
    if 'app_id' not in _columns('api_log'):
        op.add_column('api_log', sa.Column('app_id', sa.BigInteger(), nullable=True))
    if 'ix_api_log_app_id' not in _indexes('api_log'):
        op.create_index('ix_api_log_app_id', 'api_log', ['app_id'], unique=False)
    if 'event' not in _columns('api_log'):
        op.add_column('api_log', sa.Column('event', sa.String(length=64), nullable=True))
    if 'ix_api_log_event' not in _indexes('api_log'):
        op.create_index('ix_api_log_event', 'api_log', ['event'], unique=False)

    # 这些表之间无外键约束（租户隔离靠 tenant_id 逻辑约束），建表顺序不影响执行

    # ---- 图纸管理（RD-001~009）：图纸 / 版本 / 关联 / 访问留痕 / 派工快照 ----
    if 'drawing' not in _tables():
        op.create_table('drawing',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('drawing_no', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('category', sa.String(length=16), nullable=False),
        sa.Column('product_id', sa.BigInteger(), nullable=True),
        sa.Column('product_code', sa.String(length=64), nullable=True),
        sa.Column('product_name', sa.String(length=128), nullable=True),
        sa.Column('current_version_id', sa.BigInteger(), nullable=True),
        sa.Column('current_version', sa.String(length=32), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('owner_id', sa.BigInteger(), nullable=True),
        sa.Column('owner_name', sa.String(length=50), nullable=True),
        sa.Column('dept_id', sa.BigInteger(), nullable=True),
        sa.Column('allow_download', sa.SmallInteger(), nullable=False),
        sa.Column('allow_print', sa.SmallInteger(), nullable=False),
        sa.Column('notify_user_ids', sa.JSON(), nullable=True),
        sa.Column('last_changed_at', sa.DateTime(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('cf_ext', sa.JSON(none_as_null=True), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_drawing'))
        )
        op.create_index(op.f('ix_drawing_category'), 'drawing', ['category'], unique=False)
        op.create_index(op.f('ix_drawing_dept_id'), 'drawing', ['dept_id'], unique=False)
        op.create_index(op.f('ix_drawing_drawing_no'), 'drawing', ['drawing_no'], unique=False)
        op.create_index(op.f('ix_drawing_is_deleted'), 'drawing', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_drawing_product_id'), 'drawing', ['product_id'], unique=False)
        op.create_index(op.f('ix_drawing_status'), 'drawing', ['status'], unique=False)
        op.create_index(op.f('ix_drawing_tenant_id'), 'drawing', ['tenant_id'], unique=False)

    if 'drawing_version' not in _tables():
        op.create_table('drawing_version',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('drawing_id', sa.BigInteger(), nullable=False),
        sa.Column('version', sa.String(length=32), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('file_key', sa.String(length=255), nullable=False),
        sa.Column('origin_name', sa.String(length=255), nullable=True),
        sa.Column('file_size', sa.BigInteger(), nullable=True),
        sa.Column('content_type', sa.String(length=128), nullable=True),
        sa.Column('preview_kind', sa.String(length=16), nullable=False),
        sa.Column('checksum', sa.String(length=64), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('is_controlled', sa.SmallInteger(), nullable=False),
        sa.Column('change_note', sa.Text(), nullable=True),
        sa.Column('uploaded_by', sa.BigInteger(), nullable=True),
        sa.Column('uploaded_by_name', sa.String(length=50), nullable=True),
        sa.Column('submitted_at', sa.DateTime(), nullable=True),
        sa.Column('approved_by', sa.BigInteger(), nullable=True),
        sa.Column('approved_by_name', sa.String(length=50), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.Column('rejected_reason', sa.String(length=500), nullable=True),
        sa.Column('obsolete_at', sa.DateTime(), nullable=True),
        sa.Column('allow_download', sa.SmallInteger(), nullable=True),
        sa.Column('allow_print', sa.SmallInteger(), nullable=True),
        sa.Column('ocr_text', sa.Text(), nullable=True),
        sa.Column('ocr_status', sa.String(length=16), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_drawing_version'))
        )
        op.create_index(op.f('ix_drawing_version_drawing_id'), 'drawing_version', ['drawing_id'], unique=False)
        op.create_index(op.f('ix_drawing_version_is_controlled'), 'drawing_version', ['is_controlled'], unique=False)
        op.create_index(op.f('ix_drawing_version_is_deleted'), 'drawing_version', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_drawing_version_status'), 'drawing_version', ['status'], unique=False)
        op.create_index(op.f('ix_drawing_version_tenant_id'), 'drawing_version', ['tenant_id'], unique=False)

    if 'drawing_link' not in _tables():
        op.create_table('drawing_link',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('drawing_id', sa.BigInteger(), nullable=False),
        sa.Column('version_id', sa.BigInteger(), nullable=True),
        sa.Column('link_type', sa.String(length=16), nullable=False),
        sa.Column('link_id', sa.BigInteger(), nullable=False),
        sa.Column('link_code', sa.String(length=64), nullable=True),
        sa.Column('link_name', sa.String(length=128), nullable=True),
        sa.Column('route_id', sa.BigInteger(), nullable=True),
        sa.Column('note', sa.String(length=255), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_drawing_link'))
        )
        op.create_index(op.f('ix_drawing_link_drawing_id'), 'drawing_link', ['drawing_id'], unique=False)
        op.create_index(op.f('ix_drawing_link_is_deleted'), 'drawing_link', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_drawing_link_link_id'), 'drawing_link', ['link_id'], unique=False)
        op.create_index(op.f('ix_drawing_link_link_type'), 'drawing_link', ['link_type'], unique=False)
        op.create_index(op.f('ix_drawing_link_tenant_id'), 'drawing_link', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_drawing_link_version_id'), 'drawing_link', ['version_id'], unique=False)

    if 'drawing_access_log' not in _tables():
        op.create_table('drawing_access_log',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('drawing_id', sa.BigInteger(), nullable=False),
        sa.Column('version_id', sa.BigInteger(), nullable=True),
        sa.Column('action', sa.String(length=16), nullable=False),
        sa.Column('user_id', sa.BigInteger(), nullable=True),
        sa.Column('user_name', sa.String(length=50), nullable=True),
        sa.Column('device', sa.String(length=32), nullable=True),
        sa.Column('ip', sa.String(length=64), nullable=True),
        sa.Column('watermark_text', sa.String(length=255), nullable=True),
        sa.Column('denied', sa.SmallInteger(), nullable=False),
        sa.Column('reason', sa.String(length=255), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_drawing_access_log'))
        )
        op.create_index(op.f('ix_drawing_access_log_action'), 'drawing_access_log', ['action'], unique=False)
        op.create_index(op.f('ix_drawing_access_log_drawing_id'), 'drawing_access_log', ['drawing_id'], unique=False)
        op.create_index(op.f('ix_drawing_access_log_tenant_id'), 'drawing_access_log', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_drawing_access_log_user_id'), 'drawing_access_log', ['user_id'], unique=False)
        op.create_index(op.f('ix_drawing_access_log_version_id'), 'drawing_access_log', ['version_id'], unique=False)

    if 'drawing_snapshot' not in _tables():
        op.create_table('drawing_snapshot',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('wo_id', sa.BigInteger(), nullable=False),
        sa.Column('task_id', sa.BigInteger(), nullable=True),
        sa.Column('drawing_id', sa.BigInteger(), nullable=False),
        sa.Column('version_id', sa.BigInteger(), nullable=True),
        sa.Column('version', sa.String(length=32), nullable=True),
        sa.Column('file_key', sa.String(length=255), nullable=True),
        sa.Column('origin_name', sa.String(length=255), nullable=True),
        sa.Column('preview_kind', sa.String(length=16), nullable=True),
        sa.Column('captured_at', sa.DateTime(), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_drawing_snapshot'))
        )
        op.create_index(op.f('ix_drawing_snapshot_drawing_id'), 'drawing_snapshot', ['drawing_id'], unique=False)
        op.create_index(op.f('ix_drawing_snapshot_is_deleted'), 'drawing_snapshot', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_drawing_snapshot_task_id'), 'drawing_snapshot', ['task_id'], unique=False)
        op.create_index(op.f('ix_drawing_snapshot_tenant_id'), 'drawing_snapshot', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_drawing_snapshot_wo_id'), 'drawing_snapshot', ['wo_id'], unique=False)


    # ---- 排产甘特（MF-011~016）：产能日历 / 例外 / 排产运行留痕 ----
    if 'capacity_calendar' not in _tables():
        op.create_table('capacity_calendar',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('code', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('scope_type', sa.String(length=16), nullable=False),
        sa.Column('scope_id', sa.BigInteger(), nullable=True),
        sa.Column('scope_name', sa.String(length=128), nullable=True),
        sa.Column('workdays', sa.JSON(), nullable=True),
        sa.Column('shifts', sa.JSON(), nullable=True),
        sa.Column('daily_hours', sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column('is_default', sa.SmallInteger(), nullable=False),
        sa.Column('enabled', sa.SmallInteger(), nullable=False),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_capacity_calendar'))
        )
        op.create_index(op.f('ix_capacity_calendar_code'), 'capacity_calendar', ['code'], unique=False)
        op.create_index(op.f('ix_capacity_calendar_is_default'), 'capacity_calendar', ['is_default'], unique=False)
        op.create_index(op.f('ix_capacity_calendar_is_deleted'), 'capacity_calendar', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_capacity_calendar_scope_id'), 'capacity_calendar', ['scope_id'], unique=False)
        op.create_index(op.f('ix_capacity_calendar_scope_type'), 'capacity_calendar', ['scope_type'], unique=False)
        op.create_index(op.f('ix_capacity_calendar_tenant_id'), 'capacity_calendar', ['tenant_id'], unique=False)

    if 'capacity_exception' not in _tables():
        op.create_table('capacity_exception',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('calendar_id', sa.BigInteger(), nullable=True),
        sa.Column('scope_type', sa.String(length=16), nullable=False),
        sa.Column('scope_id', sa.BigInteger(), nullable=True),
        sa.Column('start_date', sa.Date(), nullable=False),
        sa.Column('end_date', sa.Date(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('hours', sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column('device_id', sa.BigInteger(), nullable=True),
        sa.Column('reason', sa.String(length=255), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_capacity_exception'))
        )
        op.create_index(op.f('ix_capacity_exception_calendar_id'), 'capacity_exception', ['calendar_id'], unique=False)
        op.create_index(op.f('ix_capacity_exception_device_id'), 'capacity_exception', ['device_id'], unique=False)
        op.create_index(op.f('ix_capacity_exception_end_date'), 'capacity_exception', ['end_date'], unique=False)
        op.create_index(op.f('ix_capacity_exception_is_deleted'), 'capacity_exception', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_capacity_exception_kind'), 'capacity_exception', ['kind'], unique=False)
        op.create_index(op.f('ix_capacity_exception_scope_id'), 'capacity_exception', ['scope_id'], unique=False)
        op.create_index(op.f('ix_capacity_exception_scope_type'), 'capacity_exception', ['scope_type'], unique=False)
        op.create_index(op.f('ix_capacity_exception_start_date'), 'capacity_exception', ['start_date'], unique=False)
        op.create_index(op.f('ix_capacity_exception_tenant_id'), 'capacity_exception', ['tenant_id'], unique=False)

    if 'schedule_run' not in _tables():
        op.create_table('schedule_run',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('run_no', sa.String(length=64), nullable=True),
        sa.Column('mode', sa.String(length=16), nullable=False),
        sa.Column('rule', sa.String(length=32), nullable=True),
        sa.Column('apply', sa.SmallInteger(), nullable=False),
        sa.Column('affected_count', sa.Integer(), nullable=False),
        sa.Column('overload_count', sa.Integer(), nullable=False),
        sa.Column('before', sa.JSON(), nullable=True),
        sa.Column('after', sa.JSON(), nullable=True),
        sa.Column('suggestions', sa.JSON(), nullable=True),
        sa.Column('operator_id', sa.BigInteger(), nullable=True),
        sa.Column('operator_name', sa.String(length=50), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_schedule_run'))
        )
        op.create_index(op.f('ix_schedule_run_mode'), 'schedule_run', ['mode'], unique=False)
        op.create_index(op.f('ix_schedule_run_run_no'), 'schedule_run', ['run_no'], unique=False)
        op.create_index(op.f('ix_schedule_run_tenant_id'), 'schedule_run', ['tenant_id'], unique=False)


    # ---- 安灯异常（MF-055~059）：SLA 规则 / 安灯单 / 处置动作 ----
    if 'andon_sla_rule' not in _tables():
        op.create_table('andon_sla_rule',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('type', sa.String(length=16), nullable=False),
        sa.Column('level', sa.String(length=8), nullable=False),
        sa.Column('response_minutes', sa.Integer(), nullable=False),
        sa.Column('resolve_minutes', sa.Integer(), nullable=False),
        sa.Column('escalate_role', sa.String(length=16), nullable=True),
        sa.Column('enabled', sa.SmallInteger(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_andon_sla_rule'))
        )
        op.create_index(op.f('ix_andon_sla_rule_is_deleted'), 'andon_sla_rule', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_andon_sla_rule_level'), 'andon_sla_rule', ['level'], unique=False)
        op.create_index(op.f('ix_andon_sla_rule_tenant_id'), 'andon_sla_rule', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_andon_sla_rule_type'), 'andon_sla_rule', ['type'], unique=False)

    if 'andon_call' not in _tables():
        op.create_table('andon_call',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('andon_no', sa.String(length=64), nullable=False),
        sa.Column('type', sa.String(length=16), nullable=False),
        sa.Column('title', sa.String(length=255), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('level', sa.String(length=8), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('wo_id', sa.BigInteger(), nullable=True),
        sa.Column('wo_no', sa.String(length=64), nullable=True),
        sa.Column('task_id', sa.BigInteger(), nullable=True),
        sa.Column('process_id', sa.BigInteger(), nullable=True),
        sa.Column('process_name', sa.String(length=128), nullable=True),
        sa.Column('device_id', sa.BigInteger(), nullable=True),
        sa.Column('device_name', sa.String(length=128), nullable=True),
        sa.Column('team_id', sa.BigInteger(), nullable=True),
        sa.Column('team_name', sa.String(length=100), nullable=True),
        sa.Column('dept_id', sa.BigInteger(), nullable=True),
        sa.Column('dept_name', sa.String(length=100), nullable=True),
        sa.Column('reporter_id', sa.BigInteger(), nullable=True),
        sa.Column('reporter_name', sa.String(length=50), nullable=True),
        sa.Column('reported_at', sa.DateTime(), nullable=False),
        sa.Column('response_due_at', sa.DateTime(), nullable=True),
        sa.Column('resolve_due_at', sa.DateTime(), nullable=True),
        sa.Column('acked_at', sa.DateTime(), nullable=True),
        sa.Column('handled_at', sa.DateTime(), nullable=True),
        sa.Column('resolved_at', sa.DateTime(), nullable=True),
        sa.Column('closed_at', sa.DateTime(), nullable=True),
        sa.Column('handler_id', sa.BigInteger(), nullable=True),
        sa.Column('handler_name', sa.String(length=50), nullable=True),
        sa.Column('escalated', sa.SmallInteger(), nullable=False),
        sa.Column('escalated_at', sa.DateTime(), nullable=True),
        sa.Column('escalate_to', sa.String(length=64), nullable=True),
        sa.Column('is_line_stop', sa.SmallInteger(), nullable=False),
        sa.Column('line_stop_at', sa.DateTime(), nullable=True),
        sa.Column('line_resume_at', sa.DateTime(), nullable=True),
        sa.Column('root_cause', sa.Text(), nullable=True),
        sa.Column('solution', sa.Text(), nullable=True),
        sa.Column('downtime_minutes', sa.Integer(), nullable=False),
        sa.Column('affect_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('photos', sa.JSON(), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_andon_call'))
        )
        op.create_index(op.f('ix_andon_call_andon_no'), 'andon_call', ['andon_no'], unique=False)
        op.create_index(op.f('ix_andon_call_dept_id'), 'andon_call', ['dept_id'], unique=False)
        op.create_index(op.f('ix_andon_call_device_id'), 'andon_call', ['device_id'], unique=False)
        op.create_index(op.f('ix_andon_call_escalated'), 'andon_call', ['escalated'], unique=False)
        op.create_index(op.f('ix_andon_call_is_deleted'), 'andon_call', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_andon_call_is_line_stop'), 'andon_call', ['is_line_stop'], unique=False)
        op.create_index(op.f('ix_andon_call_level'), 'andon_call', ['level'], unique=False)
        op.create_index(op.f('ix_andon_call_reported_at'), 'andon_call', ['reported_at'], unique=False)
        op.create_index(op.f('ix_andon_call_reporter_id'), 'andon_call', ['reporter_id'], unique=False)
        op.create_index(op.f('ix_andon_call_resolve_due_at'), 'andon_call', ['resolve_due_at'], unique=False)
        op.create_index(op.f('ix_andon_call_response_due_at'), 'andon_call', ['response_due_at'], unique=False)
        op.create_index(op.f('ix_andon_call_status'), 'andon_call', ['status'], unique=False)
        op.create_index(op.f('ix_andon_call_task_id'), 'andon_call', ['task_id'], unique=False)
        op.create_index(op.f('ix_andon_call_team_id'), 'andon_call', ['team_id'], unique=False)
        op.create_index(op.f('ix_andon_call_tenant_id'), 'andon_call', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_andon_call_type'), 'andon_call', ['type'], unique=False)
        op.create_index(op.f('ix_andon_call_wo_id'), 'andon_call', ['wo_id'], unique=False)

    if 'andon_action' not in _tables():
        op.create_table('andon_action',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('andon_id', sa.BigInteger(), nullable=False),
        sa.Column('action', sa.String(length=16), nullable=False),
        sa.Column('from_status', sa.String(length=20), nullable=True),
        sa.Column('to_status', sa.String(length=20), nullable=True),
        sa.Column('user_id', sa.BigInteger(), nullable=True),
        sa.Column('user_name', sa.String(length=50), nullable=True),
        sa.Column('note', sa.String(length=500), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_andon_action'))
        )
        op.create_index(op.f('ix_andon_action_andon_id'), 'andon_action', ['andon_id'], unique=False)
        op.create_index(op.f('ix_andon_action_tenant_id'), 'andon_action', ['tenant_id'], unique=False)


    # ---- 售后整域（AS-001~023）：客诉 / 处置 / 改进 / 知识库 / 售后工单 / 费用 ----
    if 'complaint' not in _tables():
        op.create_table('complaint',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('complaint_no', sa.String(length=64), nullable=False),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.Column('customer_id', sa.BigInteger(), nullable=True),
        sa.Column('customer_name', sa.String(length=128), nullable=True),
        sa.Column('contact', sa.String(length=64), nullable=True),
        sa.Column('contact_phone', sa.String(length=32), nullable=True),
        sa.Column('sales_order_id', sa.BigInteger(), nullable=True),
        sa.Column('sales_order_no', sa.String(length=64), nullable=True),
        sa.Column('shipment_id', sa.BigInteger(), nullable=True),
        sa.Column('product_id', sa.BigInteger(), nullable=True),
        sa.Column('product_code', sa.String(length=64), nullable=True),
        sa.Column('product_name', sa.String(length=128), nullable=True),
        sa.Column('batch_no', sa.String(length=64), nullable=True),
        sa.Column('serial_no', sa.String(length=64), nullable=True),
        sa.Column('qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('unit_name', sa.String(length=32), nullable=True),
        sa.Column('category', sa.String(length=16), nullable=False),
        sa.Column('severity', sa.String(length=8), nullable=False),
        sa.Column('priority', sa.String(length=16), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('expectation', sa.Text(), nullable=True),
        sa.Column('photos', sa.JSON(), nullable=True),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('reported_at', sa.DateTime(), nullable=False),
        sa.Column('accepted_at', sa.DateTime(), nullable=True),
        sa.Column('analyzed_at', sa.DateTime(), nullable=True),
        sa.Column('processed_at', sa.DateTime(), nullable=True),
        sa.Column('responded_at', sa.DateTime(), nullable=True),
        sa.Column('closed_at', sa.DateTime(), nullable=True),
        sa.Column('close_note', sa.Text(), nullable=True),
        sa.Column('response_due_at', sa.DateTime(), nullable=True),
        sa.Column('responded_flag', sa.SmallInteger(), nullable=False),
        sa.Column('responsibility', sa.String(length=16), nullable=True),
        sa.Column('responsibility_note', sa.Text(), nullable=True),
        sa.Column('responsible_process_id', sa.BigInteger(), nullable=True),
        sa.Column('responsible_process_name', sa.String(length=128), nullable=True),
        sa.Column('supplier_id', sa.BigInteger(), nullable=True),
        sa.Column('supplier_name', sa.String(length=128), nullable=True),
        sa.Column('cost_total', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('visit_due_at', sa.DateTime(), nullable=True),
        sa.Column('visited_at', sa.DateTime(), nullable=True),
        sa.Column('visit_note', sa.Text(), nullable=True),
        sa.Column('satisfaction', sa.Integer(), nullable=True),
        sa.Column('repeat_flag', sa.SmallInteger(), nullable=False),
        sa.Column('repeat_of_id', sa.BigInteger(), nullable=True),
        sa.Column('merged_into_id', sa.BigInteger(), nullable=True),
        sa.Column('escalated', sa.SmallInteger(), nullable=False),
        sa.Column('escalated_at', sa.DateTime(), nullable=True),
        sa.Column('handler_id', sa.BigInteger(), nullable=True),
        sa.Column('handler_name', sa.String(length=50), nullable=True),
        sa.Column('dept_id', sa.BigInteger(), nullable=True),
        sa.Column('ai_suggestion', sa.JSON(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('cf_ext', sa.JSON(none_as_null=True), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_complaint'))
        )
        op.create_index(op.f('ix_complaint_batch_no'), 'complaint', ['batch_no'], unique=False)
        op.create_index(op.f('ix_complaint_category'), 'complaint', ['category'], unique=False)
        op.create_index(op.f('ix_complaint_complaint_no'), 'complaint', ['complaint_no'], unique=False)
        op.create_index(op.f('ix_complaint_customer_id'), 'complaint', ['customer_id'], unique=False)
        op.create_index(op.f('ix_complaint_dept_id'), 'complaint', ['dept_id'], unique=False)
        op.create_index(op.f('ix_complaint_escalated'), 'complaint', ['escalated'], unique=False)
        op.create_index(op.f('ix_complaint_is_deleted'), 'complaint', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_complaint_priority'), 'complaint', ['priority'], unique=False)
        op.create_index(op.f('ix_complaint_product_id'), 'complaint', ['product_id'], unique=False)
        op.create_index(op.f('ix_complaint_repeat_flag'), 'complaint', ['repeat_flag'], unique=False)
        op.create_index(op.f('ix_complaint_reported_at'), 'complaint', ['reported_at'], unique=False)
        op.create_index(op.f('ix_complaint_responded_flag'), 'complaint', ['responded_flag'], unique=False)
        op.create_index(op.f('ix_complaint_response_due_at'), 'complaint', ['response_due_at'], unique=False)
        op.create_index(op.f('ix_complaint_responsibility'), 'complaint', ['responsibility'], unique=False)
        op.create_index(op.f('ix_complaint_sales_order_id'), 'complaint', ['sales_order_id'], unique=False)
        op.create_index(op.f('ix_complaint_severity'), 'complaint', ['severity'], unique=False)
        op.create_index(op.f('ix_complaint_source'), 'complaint', ['source'], unique=False)
        op.create_index(op.f('ix_complaint_status'), 'complaint', ['status'], unique=False)
        op.create_index(op.f('ix_complaint_supplier_id'), 'complaint', ['supplier_id'], unique=False)
        op.create_index(op.f('ix_complaint_tenant_id'), 'complaint', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_complaint_visit_due_at'), 'complaint', ['visit_due_at'], unique=False)

    if 'complaint_action' not in _tables():
        op.create_table('complaint_action',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('complaint_id', sa.BigInteger(), nullable=False),
        sa.Column('action', sa.String(length=16), nullable=False),
        sa.Column('from_status', sa.String(length=24), nullable=True),
        sa.Column('to_status', sa.String(length=24), nullable=True),
        sa.Column('user_id', sa.BigInteger(), nullable=True),
        sa.Column('user_name', sa.String(length=50), nullable=True),
        sa.Column('note', sa.String(length=500), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_complaint_action'))
        )
        op.create_index(op.f('ix_complaint_action_complaint_id'), 'complaint_action', ['complaint_id'], unique=False)
        op.create_index(op.f('ix_complaint_action_tenant_id'), 'complaint_action', ['tenant_id'], unique=False)

    if 'complaint_improvement' not in _tables():
        op.create_table('complaint_improvement',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('complaint_id', sa.BigInteger(), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('dept_id', sa.BigInteger(), nullable=True),
        sa.Column('dept_name', sa.String(length=100), nullable=True),
        sa.Column('owner_id', sa.BigInteger(), nullable=True),
        sa.Column('owner_name', sa.String(length=50), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('done_at', sa.DateTime(), nullable=True),
        sa.Column('verified_at', sa.DateTime(), nullable=True),
        sa.Column('verified_by', sa.BigInteger(), nullable=True),
        sa.Column('verify_note', sa.String(length=500), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_complaint_improvement'))
        )
        op.create_index(op.f('ix_complaint_improvement_complaint_id'), 'complaint_improvement', ['complaint_id'], unique=False)
        op.create_index(op.f('ix_complaint_improvement_due_date'), 'complaint_improvement', ['due_date'], unique=False)
        op.create_index(op.f('ix_complaint_improvement_is_deleted'), 'complaint_improvement', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_complaint_improvement_status'), 'complaint_improvement', ['status'], unique=False)
        op.create_index(op.f('ix_complaint_improvement_tenant_id'), 'complaint_improvement', ['tenant_id'], unique=False)

    if 'complaint_knowledge' not in _tables():
        op.create_table('complaint_knowledge',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('category', sa.String(length=16), nullable=True),
        sa.Column('symptom', sa.Text(), nullable=True),
        sa.Column('cause', sa.Text(), nullable=True),
        sa.Column('solution', sa.Text(), nullable=True),
        sa.Column('keywords', sa.String(length=255), nullable=True),
        sa.Column('hit_count', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_complaint_knowledge'))
        )
        op.create_index(op.f('ix_complaint_knowledge_category'), 'complaint_knowledge', ['category'], unique=False)
        op.create_index(op.f('ix_complaint_knowledge_is_deleted'), 'complaint_knowledge', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_complaint_knowledge_keywords'), 'complaint_knowledge', ['keywords'], unique=False)
        op.create_index(op.f('ix_complaint_knowledge_tenant_id'), 'complaint_knowledge', ['tenant_id'], unique=False)

    if 'after_sales_order' not in _tables():
        op.create_table('after_sales_order',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('aso_no', sa.String(length=64), nullable=False),
        sa.Column('complaint_id', sa.BigInteger(), nullable=True),
        sa.Column('complaint_no', sa.String(length=64), nullable=True),
        sa.Column('type', sa.String(length=16), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('customer_id', sa.BigInteger(), nullable=True),
        sa.Column('customer_name', sa.String(length=128), nullable=True),
        sa.Column('product_id', sa.BigInteger(), nullable=True),
        sa.Column('product_name', sa.String(length=128), nullable=True),
        sa.Column('batch_no', sa.String(length=64), nullable=True),
        sa.Column('qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('unit_name', sa.String(length=32), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('link_type', sa.String(length=16), nullable=True),
        sa.Column('link_id', sa.BigInteger(), nullable=True),
        sa.Column('link_no', sa.String(length=64), nullable=True),
        sa.Column('service_content', sa.Text(), nullable=True),
        sa.Column('spare_parts', sa.JSON(), nullable=True),
        sa.Column('service_date', sa.Date(), nullable=True),
        sa.Column('service_engineer', sa.String(length=50), nullable=True),
        sa.Column('cost_amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('expect_finish_at', sa.DateTime(), nullable=True),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.Column('closed_at', sa.DateTime(), nullable=True),
        sa.Column('applicant_id', sa.BigInteger(), nullable=True),
        sa.Column('applicant_name', sa.String(length=50), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_after_sales_order'))
        )
        op.create_index(op.f('ix_after_sales_order_aso_no'), 'after_sales_order', ['aso_no'], unique=False)
        op.create_index(op.f('ix_after_sales_order_complaint_id'), 'after_sales_order', ['complaint_id'], unique=False)
        op.create_index(op.f('ix_after_sales_order_customer_id'), 'after_sales_order', ['customer_id'], unique=False)
        op.create_index(op.f('ix_after_sales_order_is_deleted'), 'after_sales_order', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_after_sales_order_status'), 'after_sales_order', ['status'], unique=False)
        op.create_index(op.f('ix_after_sales_order_tenant_id'), 'after_sales_order', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_after_sales_order_type'), 'after_sales_order', ['type'], unique=False)

    if 'after_sales_cost' not in _tables():
        op.create_table('after_sales_cost',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('aso_id', sa.BigInteger(), nullable=True),
        sa.Column('complaint_id', sa.BigInteger(), nullable=True),
        sa.Column('cost_type', sa.String(length=16), nullable=False),
        sa.Column('bearer', sa.String(length=16), nullable=False),
        sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('cost_target', sa.String(length=16), nullable=False),
        sa.Column('occurred_on', sa.Date(), nullable=True),
        sa.Column('note', sa.String(length=255), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_after_sales_cost'))
        )
        op.create_index(op.f('ix_after_sales_cost_aso_id'), 'after_sales_cost', ['aso_id'], unique=False)
        op.create_index(op.f('ix_after_sales_cost_bearer'), 'after_sales_cost', ['bearer'], unique=False)
        op.create_index(op.f('ix_after_sales_cost_complaint_id'), 'after_sales_cost', ['complaint_id'], unique=False)
        op.create_index(op.f('ix_after_sales_cost_cost_type'), 'after_sales_cost', ['cost_type'], unique=False)
        op.create_index(op.f('ix_after_sales_cost_is_deleted'), 'after_sales_cost', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_after_sales_cost_tenant_id'), 'after_sales_cost', ['tenant_id'], unique=False)


    # ---- 存量补建：此前仅由运行时 create_all 建过、迁移链未覆盖的表 ----
    if 'material_plan' not in _tables():
        op.create_table('material_plan',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('product_id', sa.BigInteger(), nullable=False),
        sa.Column('product_code', sa.String(length=64), nullable=True),
        sa.Column('product_name', sa.String(length=128), nullable=True),
        sa.Column('warehouse_id', sa.BigInteger(), nullable=True),
        sa.Column('warehouse_name', sa.String(length=64), nullable=True),
        sa.Column('lot_rule', sa.String(length=16), nullable=False),
        sa.Column('lot_size', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('min_order_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('cover_days', sa.Integer(), nullable=False),
        sa.Column('lead_time_days', sa.Integer(), nullable=False),
        sa.Column('inspection_days', sa.Integer(), nullable=False),
        sa.Column('safety_stock', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('supplier_id', sa.BigInteger(), nullable=True),
        sa.Column('supplier_name', sa.String(length=128), nullable=True),
        sa.Column('ref_price', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_material_plan'))
        )
        op.create_index(op.f('ix_material_plan_is_deleted'), 'material_plan', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_material_plan_lot_rule'), 'material_plan', ['lot_rule'], unique=False)
        op.create_index(op.f('ix_material_plan_product_id'), 'material_plan', ['product_id'], unique=False)
        op.create_index(op.f('ix_material_plan_status'), 'material_plan', ['status'], unique=False)
        op.create_index(op.f('ix_material_plan_supplier_id'), 'material_plan', ['supplier_id'], unique=False)
        op.create_index(op.f('ix_material_plan_tenant_id'), 'material_plan', ['tenant_id'], unique=False)

    if 'mrp_run' not in _tables():
        op.create_table('mrp_run',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('run_no', sa.String(length=64), nullable=False),
        sa.Column('scope', sa.String(length=24), nullable=False),
        sa.Column('source_ids', sa.JSON(), nullable=True),
        sa.Column('started_at', sa.DateTime(), nullable=True),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=False),
        sa.Column('order_count', sa.Integer(), nullable=False),
        sa.Column('material_count', sa.Integer(), nullable=False),
        sa.Column('suggestion_count', sa.Integer(), nullable=False),
        sa.Column('overdue_count', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('trace', sa.JSON(), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('is_simulation', sa.SmallInteger(), nullable=False),
        sa.Column('operator_name', sa.String(length=50), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_mrp_run'))
        )
        op.create_index(op.f('ix_mrp_run_is_deleted'), 'mrp_run', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_mrp_run_is_simulation'), 'mrp_run', ['is_simulation'], unique=False)
        op.create_index(op.f('ix_mrp_run_run_no'), 'mrp_run', ['run_no'], unique=False)
        op.create_index(op.f('ix_mrp_run_scope'), 'mrp_run', ['scope'], unique=False)
        op.create_index(op.f('ix_mrp_run_status'), 'mrp_run', ['status'], unique=False)
        op.create_index(op.f('ix_mrp_run_tenant_id'), 'mrp_run', ['tenant_id'], unique=False)

    if 'mrp_suggestion' not in _tables():
        op.create_table('mrp_suggestion',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('run_id', sa.BigInteger(), nullable=False),
        sa.Column('level', sa.Integer(), nullable=False),
        sa.Column('product_id', sa.BigInteger(), nullable=False),
        sa.Column('product_code', sa.String(length=64), nullable=True),
        sa.Column('product_name', sa.String(length=128), nullable=True),
        sa.Column('unit_id', sa.BigInteger(), nullable=True),
        sa.Column('unit_name', sa.String(length=32), nullable=True),
        sa.Column('gross_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('on_hand_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('in_transit_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('wip_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('allocated_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('safety_stock', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('net_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('suggest_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('lot_rule', sa.String(length=16), nullable=False),
        sa.Column('need_date', sa.Date(), nullable=True),
        sa.Column('suggest_date', sa.Date(), nullable=True),
        sa.Column('is_overdue', sa.SmallInteger(), nullable=False),
        sa.Column('lead_time_days', sa.Integer(), nullable=False),
        sa.Column('supplier_id', sa.BigInteger(), nullable=True),
        sa.Column('supplier_name', sa.String(length=128), nullable=True),
        sa.Column('ref_price', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('po_id', sa.BigInteger(), nullable=True),
        sa.Column('po_no', sa.String(length=64), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_mrp_suggestion'))
        )
        op.create_index(op.f('ix_mrp_suggestion_is_deleted'), 'mrp_suggestion', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_mrp_suggestion_is_overdue'), 'mrp_suggestion', ['is_overdue'], unique=False)
        op.create_index(op.f('ix_mrp_suggestion_level'), 'mrp_suggestion', ['level'], unique=False)
        op.create_index(op.f('ix_mrp_suggestion_need_date'), 'mrp_suggestion', ['need_date'], unique=False)
        op.create_index(op.f('ix_mrp_suggestion_po_id'), 'mrp_suggestion', ['po_id'], unique=False)
        op.create_index(op.f('ix_mrp_suggestion_product_id'), 'mrp_suggestion', ['product_id'], unique=False)
        op.create_index(op.f('ix_mrp_suggestion_run_id'), 'mrp_suggestion', ['run_id'], unique=False)
        op.create_index(op.f('ix_mrp_suggestion_status'), 'mrp_suggestion', ['status'], unique=False)
        op.create_index(op.f('ix_mrp_suggestion_suggest_date'), 'mrp_suggestion', ['suggest_date'], unique=False)
        op.create_index(op.f('ix_mrp_suggestion_supplier_id'), 'mrp_suggestion', ['supplier_id'], unique=False)
        op.create_index(op.f('ix_mrp_suggestion_tenant_id'), 'mrp_suggestion', ['tenant_id'], unique=False)

    if 'cost_collect' not in _tables():
        op.create_table('cost_collect',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('wo_id', sa.BigInteger(), nullable=True),
        sa.Column('wo_no', sa.String(length=64), nullable=True),
        sa.Column('so_id', sa.BigInteger(), nullable=True),
        sa.Column('so_no', sa.String(length=64), nullable=True),
        sa.Column('product_id', sa.BigInteger(), nullable=True),
        sa.Column('product_code', sa.String(length=64), nullable=True),
        sa.Column('product_name', sa.String(length=128), nullable=True),
        sa.Column('cost_type', sa.String(length=16), nullable=False),
        sa.Column('ref_type', sa.String(length=32), nullable=True),
        sa.Column('ref_id', sa.BigInteger(), nullable=True),
        sa.Column('ref_no', sa.String(length=64), nullable=True),
        sa.Column('occur_date', sa.Date(), nullable=True),
        sa.Column('qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('unit_cost', sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('price_source', sa.String(length=24), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_cost_collect'))
        )
        op.create_index(op.f('ix_cost_collect_cost_type'), 'cost_collect', ['cost_type'], unique=False)
        op.create_index(op.f('ix_cost_collect_is_deleted'), 'cost_collect', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_cost_collect_occur_date'), 'cost_collect', ['occur_date'], unique=False)
        op.create_index(op.f('ix_cost_collect_product_id'), 'cost_collect', ['product_id'], unique=False)
        op.create_index(op.f('ix_cost_collect_ref_id'), 'cost_collect', ['ref_id'], unique=False)
        op.create_index(op.f('ix_cost_collect_ref_type'), 'cost_collect', ['ref_type'], unique=False)
        op.create_index(op.f('ix_cost_collect_so_id'), 'cost_collect', ['so_id'], unique=False)
        op.create_index(op.f('ix_cost_collect_tenant_id'), 'cost_collect', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_cost_collect_wo_id'), 'cost_collect', ['wo_id'], unique=False)

    if 'cost_overhead_rule' not in _tables():
        op.create_table('cost_overhead_rule',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('rule_no', sa.String(length=64), nullable=True),
        sa.Column('rule_name', sa.String(length=64), nullable=False),
        sa.Column('basis', sa.String(length=24), nullable=False),
        sa.Column('rate', sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column('period', sa.String(length=16), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_cost_overhead_rule'))
        )
        op.create_index(op.f('ix_cost_overhead_rule_basis'), 'cost_overhead_rule', ['basis'], unique=False)
        op.create_index(op.f('ix_cost_overhead_rule_is_deleted'), 'cost_overhead_rule', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_cost_overhead_rule_period'), 'cost_overhead_rule', ['period'], unique=False)
        op.create_index(op.f('ix_cost_overhead_rule_rule_no'), 'cost_overhead_rule', ['rule_no'], unique=False)
        op.create_index(op.f('ix_cost_overhead_rule_status'), 'cost_overhead_rule', ['status'], unique=False)
        op.create_index(op.f('ix_cost_overhead_rule_tenant_id'), 'cost_overhead_rule', ['tenant_id'], unique=False)

    if 'cost_snapshot' not in _tables():
        op.create_table('cost_snapshot',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('snapshot_no', sa.String(length=64), nullable=True),
        sa.Column('so_id', sa.BigInteger(), nullable=True),
        sa.Column('so_no', sa.String(length=64), nullable=True),
        sa.Column('customer_id', sa.BigInteger(), nullable=True),
        sa.Column('customer_name', sa.String(length=128), nullable=True),
        sa.Column('revenue', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('material_cost', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('labor_cost', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('outsource_cost', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('overhead_cost', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('scrap_cost', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('total_cost', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('gross_profit', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('gross_margin', sa.Numeric(precision=9, scale=2), nullable=False),
        sa.Column('is_loss', sa.SmallInteger(), nullable=False),
        sa.Column('margin_threshold', sa.Numeric(precision=9, scale=2), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('frozen_at', sa.DateTime(), nullable=True),
        sa.Column('detail', sa.JSON(), nullable=True),
        sa.Column('work_order_count', sa.Integer(), nullable=False),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_cost_snapshot'))
        )
        op.create_index(op.f('ix_cost_snapshot_customer_id'), 'cost_snapshot', ['customer_id'], unique=False)
        op.create_index(op.f('ix_cost_snapshot_is_deleted'), 'cost_snapshot', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_cost_snapshot_is_loss'), 'cost_snapshot', ['is_loss'], unique=False)
        op.create_index(op.f('ix_cost_snapshot_snapshot_no'), 'cost_snapshot', ['snapshot_no'], unique=False)
        op.create_index(op.f('ix_cost_snapshot_so_id'), 'cost_snapshot', ['so_id'], unique=False)
        op.create_index(op.f('ix_cost_snapshot_status'), 'cost_snapshot', ['status'], unique=False)
        op.create_index(op.f('ix_cost_snapshot_tenant_id'), 'cost_snapshot', ['tenant_id'], unique=False)

    if 'finance_doc' not in _tables():
        op.create_table('finance_doc',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('doc_no', sa.String(length=64), nullable=False),
        sa.Column('direction', sa.String(length=8), nullable=False),
        sa.Column('partner_type', sa.String(length=16), nullable=False),
        sa.Column('partner_id', sa.BigInteger(), nullable=True),
        sa.Column('partner_name', sa.String(length=128), nullable=True),
        sa.Column('doc_date', sa.Date(), nullable=True),
        sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('allocated_amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('method', sa.String(length=16), nullable=False),
        sa.Column('bank_ref', sa.String(length=64), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('confirmed_at', sa.DateTime(), nullable=True),
        sa.Column('confirmed_by', sa.BigInteger(), nullable=True),
        sa.Column('is_prepay', sa.SmallInteger(), nullable=False),
        sa.Column('cf_ext', sa.JSON(none_as_null=True), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_finance_doc'))
        )
        op.create_index(op.f('ix_finance_doc_bank_ref'), 'finance_doc', ['bank_ref'], unique=False)
        op.create_index(op.f('ix_finance_doc_direction'), 'finance_doc', ['direction'], unique=False)
        op.create_index(op.f('ix_finance_doc_doc_date'), 'finance_doc', ['doc_date'], unique=False)
        op.create_index(op.f('ix_finance_doc_doc_no'), 'finance_doc', ['doc_no'], unique=False)
        op.create_index(op.f('ix_finance_doc_is_deleted'), 'finance_doc', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_finance_doc_is_prepay'), 'finance_doc', ['is_prepay'], unique=False)
        op.create_index(op.f('ix_finance_doc_partner_id'), 'finance_doc', ['partner_id'], unique=False)
        op.create_index(op.f('ix_finance_doc_partner_type'), 'finance_doc', ['partner_type'], unique=False)
        op.create_index(op.f('ix_finance_doc_status'), 'finance_doc', ['status'], unique=False)
        op.create_index(op.f('ix_finance_doc_tenant_id'), 'finance_doc', ['tenant_id'], unique=False)

    if 'finance_invoice' not in _tables():
        op.create_table('finance_invoice',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('doc_no', sa.String(length=64), nullable=False),
        sa.Column('direction', sa.String(length=8), nullable=False),
        sa.Column('partner_type', sa.String(length=16), nullable=False),
        sa.Column('partner_id', sa.BigInteger(), nullable=True),
        sa.Column('partner_name', sa.String(length=128), nullable=True),
        sa.Column('source_type', sa.String(length=32), nullable=False),
        sa.Column('source_id', sa.BigInteger(), nullable=True),
        sa.Column('source_no', sa.String(length=64), nullable=True),
        sa.Column('order_type', sa.String(length=8), nullable=True),
        sa.Column('order_id', sa.BigInteger(), nullable=True),
        sa.Column('order_no', sa.String(length=64), nullable=True),
        sa.Column('doc_date', sa.Date(), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('credit_days', sa.Integer(), nullable=False),
        sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('settled_amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('bad_debt_status', sa.String(length=16), nullable=False),
        sa.Column('bad_debt_amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('bad_debt_reason', sa.String(length=255), nullable=True),
        sa.Column('bad_debt_at', sa.DateTime(), nullable=True),
        sa.Column('bad_debt_by', sa.BigInteger(), nullable=True),
        sa.Column('adjust_log', sa.JSON(), nullable=True),
        sa.Column('is_auto', sa.SmallInteger(), nullable=False),
        sa.Column('cf_ext', sa.JSON(none_as_null=True), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_finance_invoice'))
        )
        op.create_index(op.f('ix_finance_invoice_bad_debt_status'), 'finance_invoice', ['bad_debt_status'], unique=False)
        op.create_index(op.f('ix_finance_invoice_direction'), 'finance_invoice', ['direction'], unique=False)
        op.create_index(op.f('ix_finance_invoice_doc_date'), 'finance_invoice', ['doc_date'], unique=False)
        op.create_index(op.f('ix_finance_invoice_doc_no'), 'finance_invoice', ['doc_no'], unique=False)
        op.create_index(op.f('ix_finance_invoice_due_date'), 'finance_invoice', ['due_date'], unique=False)
        op.create_index(op.f('ix_finance_invoice_is_auto'), 'finance_invoice', ['is_auto'], unique=False)
        op.create_index(op.f('ix_finance_invoice_is_deleted'), 'finance_invoice', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_finance_invoice_order_id'), 'finance_invoice', ['order_id'], unique=False)
        op.create_index(op.f('ix_finance_invoice_partner_id'), 'finance_invoice', ['partner_id'], unique=False)
        op.create_index(op.f('ix_finance_invoice_partner_type'), 'finance_invoice', ['partner_type'], unique=False)
        op.create_index(op.f('ix_finance_invoice_source_id'), 'finance_invoice', ['source_id'], unique=False)
        op.create_index(op.f('ix_finance_invoice_source_type'), 'finance_invoice', ['source_type'], unique=False)
        op.create_index(op.f('ix_finance_invoice_status'), 'finance_invoice', ['status'], unique=False)
        op.create_index(op.f('ix_finance_invoice_tenant_id'), 'finance_invoice', ['tenant_id'], unique=False)

    if 'finance_allocation' not in _tables():
        op.create_table('finance_allocation',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('doc_id', sa.BigInteger(), nullable=False),
        sa.Column('doc_no', sa.String(length=64), nullable=True),
        sa.Column('invoice_id', sa.BigInteger(), nullable=False),
        sa.Column('invoice_no', sa.String(length=64), nullable=True),
        sa.Column('direction', sa.String(length=8), nullable=False),
        sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('allocated_at', sa.DateTime(), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_finance_allocation'))
        )
        op.create_index(op.f('ix_finance_allocation_direction'), 'finance_allocation', ['direction'], unique=False)
        op.create_index(op.f('ix_finance_allocation_doc_id'), 'finance_allocation', ['doc_id'], unique=False)
        op.create_index(op.f('ix_finance_allocation_invoice_id'), 'finance_allocation', ['invoice_id'], unique=False)
        op.create_index(op.f('ix_finance_allocation_is_deleted'), 'finance_allocation', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_finance_allocation_tenant_id'), 'finance_allocation', ['tenant_id'], unique=False)

    if 'statement_doc' not in _tables():
        op.create_table('statement_doc',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('statement_no', sa.String(length=64), nullable=False),
        sa.Column('direction', sa.String(length=8), nullable=False),
        sa.Column('partner_type', sa.String(length=16), nullable=False),
        sa.Column('partner_id', sa.BigInteger(), nullable=True),
        sa.Column('partner_name', sa.String(length=128), nullable=True),
        sa.Column('period_start', sa.Date(), nullable=True),
        sa.Column('period_end', sa.Date(), nullable=True),
        sa.Column('opening_balance', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('period_amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('period_settled', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('closing_balance', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('invoice_count', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('sent_at', sa.DateTime(), nullable=True),
        sa.Column('confirmed_at', sa.DateTime(), nullable=True),
        sa.Column('confirmed_by', sa.BigInteger(), nullable=True),
        sa.Column('confirm_note', sa.String(length=255), nullable=True),
        sa.Column('snapshot', sa.JSON(), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_statement_doc'))
        )
        op.create_index(op.f('ix_statement_doc_direction'), 'statement_doc', ['direction'], unique=False)
        op.create_index(op.f('ix_statement_doc_is_deleted'), 'statement_doc', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_statement_doc_partner_id'), 'statement_doc', ['partner_id'], unique=False)
        op.create_index(op.f('ix_statement_doc_period_end'), 'statement_doc', ['period_end'], unique=False)
        op.create_index(op.f('ix_statement_doc_period_start'), 'statement_doc', ['period_start'], unique=False)
        op.create_index(op.f('ix_statement_doc_statement_no'), 'statement_doc', ['statement_no'], unique=False)
        op.create_index(op.f('ix_statement_doc_status'), 'statement_doc', ['status'], unique=False)
        op.create_index(op.f('ix_statement_doc_tenant_id'), 'statement_doc', ['tenant_id'], unique=False)

    if 'statement_line' not in _tables():
        op.create_table('statement_line',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('statement_id', sa.BigInteger(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('invoice_id', sa.BigInteger(), nullable=True),
        sa.Column('invoice_no', sa.String(length=64), nullable=True),
        sa.Column('source_type', sa.String(length=32), nullable=True),
        sa.Column('source_no', sa.String(length=64), nullable=True),
        sa.Column('doc_date', sa.Date(), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('settled_amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('balance', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('remark', sa.Text(), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_statement_line'))
        )
        op.create_index(op.f('ix_statement_line_invoice_id'), 'statement_line', ['invoice_id'], unique=False)
        op.create_index(op.f('ix_statement_line_is_deleted'), 'statement_line', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_statement_line_statement_id'), 'statement_line', ['statement_id'], unique=False)
        op.create_index(op.f('ix_statement_line_tenant_id'), 'statement_line', ['tenant_id'], unique=False)


def downgrade() -> None:
    # 只逆序删除第四批新建的 17 张表。「存量补建」那 11 张在旧库里可能早已存在
    # （由 create_all 建），降级时删掉会连带丢数据，故保留不动。
    for name in (
        "after_sales_cost",
        "after_sales_order",
        "complaint_knowledge",
        "complaint_improvement",
        "complaint_action",
        "complaint",
        "andon_action",
        "andon_call",
        "andon_sla_rule",
        "schedule_run",
        "capacity_exception",
        "capacity_calendar",
        "drawing_snapshot",
        "drawing_access_log",
        "drawing_link",
        "drawing_version",
        "drawing",
    ):
        if name in _tables():
            op.drop_table(name)
