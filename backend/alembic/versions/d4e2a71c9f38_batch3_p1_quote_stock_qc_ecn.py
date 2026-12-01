"""第三批：报价链 / 智能选批与效期 / AQL 抽样与质检卡点 / 工程变更（ECN）

新增表：
* ``quotation`` / ``quotation_line`` / ``quotation_cost_line`` / ``quotation_price_ref``
  —— 报价链（SM-005~014、AI-023~028）
* ``ecn_doc`` / ``ecn_line`` / ``ecn_approval`` / ``ecn_impact`` —— 工程变更（RD-017~023）
* ``sampling_plan`` —— AQL 抽样方案（QM-003）
* ``concession_order`` —— 让步接收单（QM-021）

扩展列：
* ``product``：``pick_policy``（WM-019 智能选批）、``require_iqc/fqc/oqc``（QM-010 卡点开关）
* ``process``：``require_first_inspection``（QM-008 首检卡点）
* ``stock_order``：``pick_policy`` / ``pick_result``（选批策略与推荐结果快照）
* ``batch``：``qc_status`` / ``lock_*``（QM-022 质检状态、WM-022 效期锁定）
* ``sales_order``：``source_quote_id`` / ``source_quote_no``（SM-010 报价转单追溯）
* ``inspection``：AQL 抽样字段（lot_size / sample_size / ac / re…）与卡点字段

所有 ``server_default`` 都取"不改变历史行为"的值（开关为 0、批次默认合格），
因此升级后既有数据不会被新卡点拦截。

本迁移**幂等**：项目运行时用 ``create_all`` 建表，因此存在"物理表已存在但
``alembic_version`` 落后"的库；所有 DDL 都先探测再执行，重复运行不会报错。

Revision ID: d4e2a71c9f38
Revises: 3d7a5f0c8b21
Create Date: 2026-11-18 09:20:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "d4e2a71c9f38"
down_revision = "3d7a5f0c8b21"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    # ---- 1. 既有表补列（幂等）----
    if 'pick_policy' not in _columns('product'):
        op.add_column('product', sa.Column('pick_policy', sa.String(length=16), nullable=False, server_default='NONE'))
    if 'require_iqc' not in _columns('product'):
        op.add_column('product', sa.Column('require_iqc', sa.SmallInteger(), nullable=False, server_default='0'))
    if 'require_fqc' not in _columns('product'):
        op.add_column('product', sa.Column('require_fqc', sa.SmallInteger(), nullable=False, server_default='0'))
    if 'require_oqc' not in _columns('product'):
        op.add_column('product', sa.Column('require_oqc', sa.SmallInteger(), nullable=False, server_default='0'))
    if 'require_first_inspection' not in _columns('process'):
        op.add_column('process', sa.Column('require_first_inspection', sa.SmallInteger(), nullable=False, server_default='0'))
    if 'pick_policy' not in _columns('stock_order'):
        op.add_column('stock_order', sa.Column('pick_policy', sa.String(length=16), nullable=True))
    if 'pick_result' not in _columns('stock_order'):
        op.add_column('stock_order', sa.Column('pick_result', sa.JSON(), nullable=True))
    if 'qc_status' not in _columns('batch'):
        op.add_column('batch', sa.Column('qc_status', sa.String(length=16), nullable=False, server_default='QUALIFIED'))
    if 'lock_reason' not in _columns('batch'):
        op.add_column('batch', sa.Column('lock_reason', sa.String(length=255), nullable=True))
    if 'locked_at' not in _columns('batch'):
        op.add_column('batch', sa.Column('locked_at', sa.DateTime(), nullable=True))
    if 'locked_by' not in _columns('batch'):
        op.add_column('batch', sa.Column('locked_by', sa.BigInteger(), nullable=True))
    if 'lock_source' not in _columns('batch'):
        op.add_column('batch', sa.Column('lock_source', sa.String(length=16), nullable=True))
    if 'source_quote_id' not in _columns('sales_order'):
        op.add_column('sales_order', sa.Column('source_quote_id', sa.BigInteger(), nullable=True))
    if 'source_quote_no' not in _columns('sales_order'):
        op.add_column('sales_order', sa.Column('source_quote_no', sa.String(length=64), nullable=True))
    if 'lot_size' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('lot_size', sa.Numeric(precision=18, scale=4), nullable=False, server_default='0'))
    if 'sampling_plan_id' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('sampling_plan_id', sa.BigInteger(), nullable=True))
    if 'sampling_level' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('sampling_level', sa.String(length=16), nullable=True))
    if 'aql' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('aql', sa.Numeric(precision=8, scale=4), nullable=True))
    if 'sample_size' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('sample_size', sa.Integer(), nullable=True))
    if 'ac' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('ac', sa.Integer(), nullable=True))
    if 're' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('re', sa.Integer(), nullable=True))
    if 'judgement_source' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('judgement_source', sa.String(length=16), nullable=False, server_default='MANUAL'))
    if 'gate_scope' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('gate_scope', sa.String(length=16), nullable=True))
    if 'gate_override_reason' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('gate_override_reason', sa.String(length=255), nullable=True))
    if 'gate_override_by' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('gate_override_by', sa.BigInteger(), nullable=True))
    if 'concession_id' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('concession_id', sa.BigInteger(), nullable=True))
    if 'key_failed' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('key_failed', sa.SmallInteger(), nullable=False, server_default='0'))
    if 'shipment_id' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('shipment_id', sa.BigInteger(), nullable=True))
    if 'shipment_no' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('shipment_no', sa.String(length=64), nullable=True))
    if 'ix_inspection_shipment_id' not in _indexes('inspection'):
        op.create_index('ix_inspection_shipment_id', 'inspection', ['shipment_id'])
    if 'closed_at' not in _columns('inspection'):
        op.add_column('inspection', sa.Column('closed_at', sa.DateTime(), nullable=True))

    # ---- 2. 既有表补索引（幂等）----
    if 'ix_batch_qc_status' not in _indexes('batch'):
        op.create_index(op.f('ix_batch_qc_status'), 'batch', ['qc_status'], unique=False)
    if 'ix_sales_order_source_quote_id' not in _indexes('sales_order'):
        op.create_index(op.f('ix_sales_order_source_quote_id'), 'sales_order', ['source_quote_id'], unique=False)
    if 'ix_inspection_gate_scope' not in _indexes('inspection'):
        op.create_index(op.f('ix_inspection_gate_scope'), 'inspection', ['gate_scope'], unique=False)
    if 'ix_inspection_concession_id' not in _indexes('inspection'):
        op.create_index(op.f('ix_inspection_concession_id'), 'inspection', ['concession_id'], unique=False)

    # ---- 3. 新增表（由 Alembic autogenerate 渲染，幂等）----
    if 'quotation' not in _tables():
        op.create_table('quotation',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('quote_no', sa.String(length=64), nullable=False),
        sa.Column('inquiry_no', sa.String(length=64), nullable=True),
        sa.Column('customer_id', sa.BigInteger(), nullable=True),
        sa.Column('customer_name', sa.String(length=128), nullable=True),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('version_no', sa.Integer(), nullable=False),
        sa.Column('version_group', sa.String(length=64), nullable=True),
        sa.Column('is_final', sa.Integer(), nullable=False),
        sa.Column('valid_from', sa.Date(), nullable=True),
        sa.Column('valid_until', sa.Date(), nullable=True),
        sa.Column('currency', sa.String(length=8), nullable=False),
        sa.Column('tax_rate', sa.Numeric(precision=8, scale=4), nullable=False),
        sa.Column('total_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('total_amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('cost_total', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('gross_margin', sa.Numeric(precision=8, scale=4), nullable=False),
        sa.Column('min_margin_rate', sa.Numeric(precision=8, scale=4), nullable=False),
        sa.Column('price_source', sa.String(length=16), nullable=True),
        sa.Column('applicant_id', sa.BigInteger(), nullable=True),
        sa.Column('applicant_name', sa.String(length=50), nullable=True),
        sa.Column('audited_at', sa.DateTime(), nullable=True),
        sa.Column('audited_by', sa.BigInteger(), nullable=True),
        sa.Column('rejected_reason', sa.String(length=500), nullable=True),
        sa.Column('converted_order_id', sa.BigInteger(), nullable=True),
        sa.Column('converted_order_no', sa.String(length=64), nullable=True),
        sa.Column('converted_at', sa.DateTime(), nullable=True),
        sa.Column('locked_at', sa.DateTime(), nullable=True),
        sa.Column('ai_basis', sa.JSON(), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_quotation'))
        )
        op.create_index(op.f('ix_quotation_converted_order_id'), 'quotation', ['converted_order_id'], unique=False)
        op.create_index(op.f('ix_quotation_customer_id'), 'quotation', ['customer_id'], unique=False)
        op.create_index(op.f('ix_quotation_inquiry_no'), 'quotation', ['inquiry_no'], unique=False)
        op.create_index(op.f('ix_quotation_is_deleted'), 'quotation', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_quotation_quote_no'), 'quotation', ['quote_no'], unique=False)
        op.create_index(op.f('ix_quotation_status'), 'quotation', ['status'], unique=False)
        op.create_index(op.f('ix_quotation_tenant_id'), 'quotation', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_quotation_valid_until'), 'quotation', ['valid_until'], unique=False)
        op.create_index(op.f('ix_quotation_version_group'), 'quotation', ['version_group'], unique=False)
        # ### end Alembic commands ###

    if 'quotation_line' not in _tables():
        op.create_table('quotation_line',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('quote_id', sa.BigInteger(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('product_id', sa.BigInteger(), nullable=True),
        sa.Column('product_code', sa.String(length=64), nullable=True),
        sa.Column('product_name', sa.String(length=128), nullable=True),
        sa.Column('spec', sa.String(length=255), nullable=True),
        sa.Column('is_temp_product', sa.Integer(), nullable=False),
        sa.Column('qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('unit_id', sa.BigInteger(), nullable=True),
        sa.Column('unit_name', sa.String(length=32), nullable=True),
        sa.Column('price', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('cost_unit', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('cost_amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('gross_margin', sa.Numeric(precision=8, scale=4), nullable=False),
        sa.Column('lead_days', sa.Integer(), nullable=True),
        sa.Column('delivery_date', sa.Date(), nullable=True),
        sa.Column('process_options', sa.JSON(), nullable=True),
        sa.Column('price_list_id', sa.BigInteger(), nullable=True),
        sa.Column('price_list_line_id', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=255), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_quotation_line'))
        )
        op.create_index(op.f('ix_quotation_line_is_deleted'), 'quotation_line', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_quotation_line_product_id'), 'quotation_line', ['product_id'], unique=False)
        op.create_index(op.f('ix_quotation_line_quote_id'), 'quotation_line', ['quote_id'], unique=False)
        op.create_index(op.f('ix_quotation_line_tenant_id'), 'quotation_line', ['tenant_id'], unique=False)
        # ### end Alembic commands ###

    if 'quotation_cost_line' not in _tables():
        op.create_table('quotation_cost_line',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('quote_id', sa.BigInteger(), nullable=False),
        sa.Column('line_id', sa.BigInteger(), nullable=True),
        sa.Column('category', sa.String(length=16), nullable=False),
        sa.Column('item_name', sa.String(length=128), nullable=True),
        sa.Column('item_code', sa.String(length=64), nullable=True),
        sa.Column('spec', sa.String(length=255), nullable=True),
        sa.Column('qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('unit', sa.String(length=32), nullable=True),
        sa.Column('unit_cost', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('source', sa.String(length=24), nullable=True),
        sa.Column('is_manual', sa.Integer(), nullable=False),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_quotation_cost_line'))
        )
        op.create_index(op.f('ix_quotation_cost_line_category'), 'quotation_cost_line', ['category'], unique=False)
        op.create_index(op.f('ix_quotation_cost_line_is_deleted'), 'quotation_cost_line', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_quotation_cost_line_line_id'), 'quotation_cost_line', ['line_id'], unique=False)
        op.create_index(op.f('ix_quotation_cost_line_quote_id'), 'quotation_cost_line', ['quote_id'], unique=False)
        op.create_index(op.f('ix_quotation_cost_line_tenant_id'), 'quotation_cost_line', ['tenant_id'], unique=False)
        # ### end Alembic commands ###

    if 'quotation_price_ref' not in _tables():
        op.create_table('quotation_price_ref',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('quote_id', sa.BigInteger(), nullable=False),
        sa.Column('line_id', sa.BigInteger(), nullable=True),
        sa.Column('product_id', sa.BigInteger(), nullable=False),
        sa.Column('ref_type', sa.String(length=16), nullable=False),
        sa.Column('ref_id', sa.BigInteger(), nullable=True),
        sa.Column('ref_no', sa.String(length=64), nullable=True),
        sa.Column('ref_price', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('ref_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('ref_date', sa.Date(), nullable=True),
        sa.Column('customer_name', sa.String(length=128), nullable=True),
        sa.Column('similarity', sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_quotation_price_ref'))
        )
        op.create_index(op.f('ix_quotation_price_ref_is_deleted'), 'quotation_price_ref', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_quotation_price_ref_line_id'), 'quotation_price_ref', ['line_id'], unique=False)
        op.create_index(op.f('ix_quotation_price_ref_product_id'), 'quotation_price_ref', ['product_id'], unique=False)
        op.create_index(op.f('ix_quotation_price_ref_quote_id'), 'quotation_price_ref', ['quote_id'], unique=False)
        op.create_index(op.f('ix_quotation_price_ref_tenant_id'), 'quotation_price_ref', ['tenant_id'], unique=False)
        # ### end Alembic commands ###

    if 'ecn_doc' not in _tables():
        op.create_table('ecn_doc',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('ecn_no', sa.String(length=64), nullable=False),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('change_type', sa.String(length=16), nullable=False),
        sa.Column('source', sa.String(length=16), nullable=True),
        sa.Column('product_id', sa.BigInteger(), nullable=True),
        sa.Column('product_name', sa.String(length=128), nullable=True),
        sa.Column('bom_id', sa.BigInteger(), nullable=True),
        sa.Column('route_id', sa.BigInteger(), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('risk_level', sa.String(length=16), nullable=False),
        sa.Column('effect_mode', sa.String(length=16), nullable=False),
        sa.Column('effect_date', sa.Date(), nullable=True),
        sa.Column('switch_when_qty', sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('urgent', sa.Integer(), nullable=False),
        sa.Column('applicant_id', sa.BigInteger(), nullable=True),
        sa.Column('applicant_name', sa.String(length=50), nullable=True),
        sa.Column('submitted_at', sa.DateTime(), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.Column('rejected_reason', sa.String(length=500), nullable=True),
        sa.Column('executed_at', sa.DateTime(), nullable=True),
        sa.Column('closed_at', sa.DateTime(), nullable=True),
        sa.Column('verify_due_at', sa.DateTime(), nullable=True),
        sa.Column('verify_result', sa.String(length=16), nullable=True),
        sa.Column('verified_at', sa.DateTime(), nullable=True),
        sa.Column('new_bom_id', sa.BigInteger(), nullable=True),
        sa.Column('new_bom_version', sa.String(length=32), nullable=True),
        sa.Column('new_route_id', sa.BigInteger(), nullable=True),
        sa.Column('execute_note', sa.Text(), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ecn_doc'))
        )
        op.create_index(op.f('ix_ecn_doc_change_type'), 'ecn_doc', ['change_type'], unique=False)
        op.create_index(op.f('ix_ecn_doc_ecn_no'), 'ecn_doc', ['ecn_no'], unique=False)
        op.create_index(op.f('ix_ecn_doc_is_deleted'), 'ecn_doc', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_ecn_doc_product_id'), 'ecn_doc', ['product_id'], unique=False)
        op.create_index(op.f('ix_ecn_doc_status'), 'ecn_doc', ['status'], unique=False)
        op.create_index(op.f('ix_ecn_doc_tenant_id'), 'ecn_doc', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_ecn_doc_verify_due_at'), 'ecn_doc', ['verify_due_at'], unique=False)
        # ### end Alembic commands ###

    if 'ecn_line' not in _tables():
        op.create_table('ecn_line',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('ecn_id', sa.BigInteger(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('action', sa.String(length=12), nullable=False),
        sa.Column('material_id', sa.BigInteger(), nullable=True),
        sa.Column('material_code', sa.String(length=64), nullable=True),
        sa.Column('material_name', sa.String(length=128), nullable=True),
        sa.Column('unit_id', sa.BigInteger(), nullable=True),
        sa.Column('unit_name', sa.String(length=32), nullable=True),
        sa.Column('old_qty', sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column('new_qty', sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column('old_loss_rate', sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column('new_loss_rate', sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column('new_material_id', sa.BigInteger(), nullable=True),
        sa.Column('new_material_code', sa.String(length=64), nullable=True),
        sa.Column('new_material_name', sa.String(length=128), nullable=True),
        sa.Column('old_process_id', sa.BigInteger(), nullable=True),
        sa.Column('old_process_name', sa.String(length=128), nullable=True),
        sa.Column('new_process_id', sa.BigInteger(), nullable=True),
        sa.Column('new_process_name', sa.String(length=128), nullable=True),
        sa.Column('remark', sa.String(length=255), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ecn_line'))
        )
        op.create_index(op.f('ix_ecn_line_ecn_id'), 'ecn_line', ['ecn_id'], unique=False)
        op.create_index(op.f('ix_ecn_line_is_deleted'), 'ecn_line', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_ecn_line_material_id'), 'ecn_line', ['material_id'], unique=False)
        op.create_index(op.f('ix_ecn_line_tenant_id'), 'ecn_line', ['tenant_id'], unique=False)
        # ### end Alembic commands ###

    if 'ecn_approval' not in _tables():
        op.create_table('ecn_approval',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('ecn_id', sa.BigInteger(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('node', sa.String(length=16), nullable=False),
        sa.Column('node_name', sa.String(length=32), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('approver_user_id', sa.BigInteger(), nullable=True),
        sa.Column('approver_name', sa.String(length=50), nullable=True),
        sa.Column('comment', sa.String(length=500), nullable=True),
        sa.Column('acted_at', sa.DateTime(), nullable=True),
        sa.Column('tenant_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), nullable=True),
        sa.Column('updated_by', sa.BigInteger(), nullable=True),
        sa.Column('is_deleted', sa.SmallInteger(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.Column('deleted_by', sa.BigInteger(), nullable=True),
        sa.Column('remark', sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ecn_approval'))
        )
        op.create_index(op.f('ix_ecn_approval_ecn_id'), 'ecn_approval', ['ecn_id'], unique=False)
        op.create_index(op.f('ix_ecn_approval_is_deleted'), 'ecn_approval', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_ecn_approval_status'), 'ecn_approval', ['status'], unique=False)
        op.create_index(op.f('ix_ecn_approval_tenant_id'), 'ecn_approval', ['tenant_id'], unique=False)
        # ### end Alembic commands ###

    if 'ecn_impact' not in _tables():
        op.create_table('ecn_impact',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('ecn_id', sa.BigInteger(), nullable=False),
        sa.Column('object_type', sa.String(length=16), nullable=False),
        sa.Column('object_id', sa.BigInteger(), nullable=True),
        sa.Column('object_no', sa.String(length=64), nullable=True),
        sa.Column('product_id', sa.BigInteger(), nullable=True),
        sa.Column('product_name', sa.String(length=128), nullable=True),
        sa.Column('qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=True),
        sa.Column('stage', sa.String(length=24), nullable=True),
        sa.Column('detail', sa.JSON(), nullable=True),
        sa.Column('handled', sa.Integer(), nullable=False),
        sa.Column('handled_at', sa.DateTime(), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ecn_impact'))
        )
        op.create_index(op.f('ix_ecn_impact_ecn_id'), 'ecn_impact', ['ecn_id'], unique=False)
        op.create_index(op.f('ix_ecn_impact_is_deleted'), 'ecn_impact', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_ecn_impact_object_type'), 'ecn_impact', ['object_type'], unique=False)
        op.create_index(op.f('ix_ecn_impact_tenant_id'), 'ecn_impact', ['tenant_id'], unique=False)
        # ### end Alembic commands ###

    if 'sampling_plan' not in _tables():
        op.create_table('sampling_plan',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('code', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('scope', sa.String(length=16), nullable=False),
        sa.Column('level', sa.String(length=16), nullable=False),
        sa.Column('aql', sa.Numeric(precision=8, scale=4), nullable=False),
        sa.Column('aql_critical', sa.Numeric(precision=8, scale=4), nullable=True),
        sa.Column('fixed_sample_size', sa.Integer(), nullable=True),
        sa.Column('max_sample_size', sa.Integer(), nullable=True),
        sa.Column('product_id', sa.BigInteger(), nullable=True),
        sa.Column('product_category', sa.String(length=16), nullable=True),
        sa.Column('is_default', sa.SmallInteger(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_sampling_plan'))
        )
        op.create_index(op.f('ix_sampling_plan_code'), 'sampling_plan', ['code'], unique=False)
        op.create_index(op.f('ix_sampling_plan_is_deleted'), 'sampling_plan', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_sampling_plan_product_id'), 'sampling_plan', ['product_id'], unique=False)
        op.create_index(op.f('ix_sampling_plan_scope'), 'sampling_plan', ['scope'], unique=False)
        op.create_index(op.f('ix_sampling_plan_status'), 'sampling_plan', ['status'], unique=False)
        op.create_index(op.f('ix_sampling_plan_tenant_id'), 'sampling_plan', ['tenant_id'], unique=False)
        # ### end Alembic commands ###

    if 'concession_order' not in _tables():
        op.create_table('concession_order',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('concession_no', sa.String(length=64), nullable=False),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.Column('inspection_id', sa.BigInteger(), nullable=True),
        sa.Column('ins_no', sa.String(length=64), nullable=True),
        sa.Column('receipt_id', sa.BigInteger(), nullable=True),
        sa.Column('wo_id', sa.BigInteger(), nullable=True),
        sa.Column('wo_no', sa.String(length=64), nullable=True),
        sa.Column('shipment_id', sa.BigInteger(), nullable=True),
        sa.Column('shipment_no', sa.String(length=64), nullable=True),
        sa.Column('product_id', sa.BigInteger(), nullable=True),
        sa.Column('product_code', sa.String(length=64), nullable=True),
        sa.Column('product_name', sa.String(length=128), nullable=True),
        sa.Column('batch_no', sa.String(length=64), nullable=True),
        sa.Column('qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('defect_desc', sa.Text(), nullable=True),
        sa.Column('severity', sa.String(length=16), nullable=False),
        sa.Column('discount_amount', sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('tech_user_id', sa.BigInteger(), nullable=True),
        sa.Column('tech_user_name', sa.String(length=50), nullable=True),
        sa.Column('tech_comment', sa.String(length=500), nullable=True),
        sa.Column('tech_at', sa.DateTime(), nullable=True),
        sa.Column('customer_contact', sa.String(length=128), nullable=True),
        sa.Column('customer_comment', sa.String(length=500), nullable=True),
        sa.Column('customer_at', sa.DateTime(), nullable=True),
        sa.Column('customer_evidence', sa.JSON(), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.Column('approved_by', sa.BigInteger(), nullable=True),
        sa.Column('valid_until', sa.DateTime(), nullable=True),
        sa.Column('released_qty', sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column('released_at', sa.DateTime(), nullable=True),
        sa.Column('closed_at', sa.DateTime(), nullable=True),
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
        sa.PrimaryKeyConstraint('id', name=op.f('pk_concession_order'))
        )
        op.create_index(op.f('ix_concession_order_concession_no'), 'concession_order', ['concession_no'], unique=False)
        op.create_index(op.f('ix_concession_order_inspection_id'), 'concession_order', ['inspection_id'], unique=False)
        op.create_index(op.f('ix_concession_order_is_deleted'), 'concession_order', ['is_deleted'], unique=False)
        op.create_index(op.f('ix_concession_order_product_id'), 'concession_order', ['product_id'], unique=False)
        op.create_index(op.f('ix_concession_order_source'), 'concession_order', ['source'], unique=False)
        op.create_index(op.f('ix_concession_order_status'), 'concession_order', ['status'], unique=False)
        op.create_index(op.f('ix_concession_order_tenant_id'), 'concession_order', ['tenant_id'], unique=False)
        op.create_index(op.f('ix_concession_order_wo_id'), 'concession_order', ['wo_id'], unique=False)
        # ### end Alembic commands ###


    # ---- 4. 回填：历史批次默认已合格，避免新卡点拦截老数据 ----
    if 'qc_status' in _columns('batch'):
        op.execute("UPDATE batch SET qc_status = 'QUALIFIED' WHERE qc_status IS NULL")
    if 'pick_policy' in _columns('product'):
        op.execute("UPDATE product SET pick_policy = 'NONE' WHERE pick_policy IS NULL")


def downgrade() -> None:
    if 'quotation' in _tables():
        op.drop_table('quotation')
    if 'quotation_line' in _tables():
        op.drop_table('quotation_line')
    if 'quotation_cost_line' in _tables():
        op.drop_table('quotation_cost_line')
    if 'quotation_price_ref' in _tables():
        op.drop_table('quotation_price_ref')
    if 'ecn_doc' in _tables():
        op.drop_table('ecn_doc')
    if 'ecn_line' in _tables():
        op.drop_table('ecn_line')
    if 'ecn_approval' in _tables():
        op.drop_table('ecn_approval')
    if 'ecn_impact' in _tables():
        op.drop_table('ecn_impact')
    if 'sampling_plan' in _tables():
        op.drop_table('sampling_plan')
    if 'concession_order' in _tables():
        op.drop_table('concession_order')

    if 'ix_inspection_concession_id' in _indexes('inspection'):
        op.drop_index(op.f('ix_inspection_concession_id'), table_name='inspection')
    if 'ix_inspection_gate_scope' in _indexes('inspection'):
        op.drop_index(op.f('ix_inspection_gate_scope'), table_name='inspection')
    if 'ix_sales_order_source_quote_id' in _indexes('sales_order'):
        op.drop_index(op.f('ix_sales_order_source_quote_id'), table_name='sales_order')
    if 'ix_batch_qc_status' in _indexes('batch'):
        op.drop_index(op.f('ix_batch_qc_status'), table_name='batch')
    if 'closed_at' in _columns('inspection'):
        op.drop_column('inspection', 'closed_at')
    if 'key_failed' in _columns('inspection'):
        op.drop_column('inspection', 'key_failed')
    if 'concession_id' in _columns('inspection'):
        op.drop_column('inspection', 'concession_id')
    if 'gate_override_by' in _columns('inspection'):
        op.drop_column('inspection', 'gate_override_by')
    if 'gate_override_reason' in _columns('inspection'):
        op.drop_column('inspection', 'gate_override_reason')
    if 'gate_scope' in _columns('inspection'):
        op.drop_column('inspection', 'gate_scope')
    if 'judgement_source' in _columns('inspection'):
        op.drop_column('inspection', 'judgement_source')
    if 're' in _columns('inspection'):
        op.drop_column('inspection', 're')
    if 'ac' in _columns('inspection'):
        op.drop_column('inspection', 'ac')
    if 'sample_size' in _columns('inspection'):
        op.drop_column('inspection', 'sample_size')
    if 'aql' in _columns('inspection'):
        op.drop_column('inspection', 'aql')
    if 'sampling_level' in _columns('inspection'):
        op.drop_column('inspection', 'sampling_level')
    if 'sampling_plan_id' in _columns('inspection'):
        op.drop_column('inspection', 'sampling_plan_id')
    if 'lot_size' in _columns('inspection'):
        op.drop_column('inspection', 'lot_size')
    if 'source_quote_no' in _columns('sales_order'):
        op.drop_column('sales_order', 'source_quote_no')
    if 'source_quote_id' in _columns('sales_order'):
        op.drop_column('sales_order', 'source_quote_id')
    if 'lock_source' in _columns('batch'):
        op.drop_column('batch', 'lock_source')
    if 'locked_by' in _columns('batch'):
        op.drop_column('batch', 'locked_by')
    if 'locked_at' in _columns('batch'):
        op.drop_column('batch', 'locked_at')
    if 'lock_reason' in _columns('batch'):
        op.drop_column('batch', 'lock_reason')
    if 'qc_status' in _columns('batch'):
        op.drop_column('batch', 'qc_status')
    if 'pick_result' in _columns('stock_order'):
        op.drop_column('stock_order', 'pick_result')
    if 'pick_policy' in _columns('stock_order'):
        op.drop_column('stock_order', 'pick_policy')
    if 'require_first_inspection' in _columns('process'):
        op.drop_column('process', 'require_first_inspection')
    if 'require_oqc' in _columns('product'):
        op.drop_column('product', 'require_oqc')
    if 'require_fqc' in _columns('product'):
        op.drop_column('product', 'require_fqc')
    if 'require_iqc' in _columns('product'):
        op.drop_column('product', 'require_iqc')
    if 'pick_policy' in _columns('product'):
        op.drop_column('product', 'pick_policy')
