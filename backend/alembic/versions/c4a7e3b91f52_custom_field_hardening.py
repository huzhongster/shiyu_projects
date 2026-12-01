"""custom field hardening: 唯一键、复合索引、cf_ext 投影列

对应 F-PLT-009 / BR-PLT-097 的一期落地，解决三件事：

1. **数据完整性**：``custom_field`` 补 ``uk_cf_key(tenant_id, entity, field_key)``，
   ``custom_field_value`` 补 ``uk_cfv(tenant_id, entity, biz_id, field_key)``，
   ``field_storage_meta`` 补 ``uk_fsm``。加键之前先对历史重复行去重（保留最新一条）。
2. **查询性能**：``ix_cfv_lookup(tenant_id, entity, biz_id)`` 让「一条主记录的自定义值」
   一次索引扫描取完，替代原来的三张单列索引交叉过滤。
3. **投影列**：给 10 张允许挂自定义字段的主表加 ``cf_ext`` JSON 列，
   作为 ``custom_field_value``（EAV 真相源）的加速投影，支持筛选/排序/报表。

Revision ID: c4a7e3b91f52
Revises: b8f2c6a19d47
Create Date: 2026-11-02 10:30:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text


revision = 'c4a7e3b91f52'
down_revision = 'b8f2c6a19d47'
branch_labels = None
depends_on = None

#: 与 app/services/cf_registry.py 的 ENTITY_MODELS 保持一致
CF_TABLES = (
    "work_order",
    "work_order_task",
    "work_report",
    "product",
    "customer",
    "supplier",
    "stock_order",
    "purchase_order",
    "sales_order",
    "sys_user",
)


def _tables() -> list[str]:
    return inspect(op.get_bind()).get_table_names()


def _columns(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in inspect(op.get_bind()).get_indexes(table)}


def _uniques(table: str) -> set[str]:
    return {
        constraint["name"]
        for constraint in inspect(op.get_bind()).get_unique_constraints(table)
        if constraint.get("name")
    }


def _dedupe(table: str, keys: str, order: str = "id") -> None:
    """删除 (``keys``) 重复的历史行，保留 ``order`` 最大的一条。

    用裸 SQL 而不是 ORM：迁移阶段不能依赖应用模型（模型会随代码演进变化）。
    """
    if table not in _tables():
        return
    bind = op.get_bind()
    stmt = (
        f"DELETE FROM {table} WHERE {order} NOT IN "
        f"(SELECT keep_id FROM (SELECT MAX({order}) AS keep_id FROM {table} GROUP BY {keys}) t)"
    )
    bind.execute(text(stmt))


def upgrade() -> None:
    existing = set(_tables())

    # ---------------------------------------------------------------- 去重
    _dedupe("custom_field", "tenant_id, entity, field_key")
    _dedupe("custom_field_value", "tenant_id, entity, biz_id, field_key")
    _dedupe("field_storage_meta", "tenant_id, entity, field_key")

    # ---------------------------------------------------------------- 唯一键
    if "custom_field" in existing and "uk_cf_key" not in _uniques("custom_field"):
        with op.batch_alter_table("custom_field") as batch:
            batch.create_unique_constraint(
                "uk_cf_key", ["tenant_id", "entity", "field_key"]
            )

    if "field_storage_meta" in existing and "uk_fsm" not in _uniques("field_storage_meta"):
        with op.batch_alter_table("field_storage_meta") as batch:
            batch.create_unique_constraint(
                "uk_fsm", ["tenant_id", "entity", "field_key"]
            )

    if "custom_field_value" in existing:
        if "uk_cfv" not in _uniques("custom_field_value"):
            with op.batch_alter_table("custom_field_value") as batch:
                batch.create_unique_constraint(
                    "uk_cfv", ["tenant_id", "entity", "biz_id", "field_key"]
                )
        if "ix_cfv_lookup" not in _indexes("custom_field_value"):
            op.create_index(
                "ix_cfv_lookup", "custom_field_value", ["tenant_id", "entity", "biz_id"]
            )

    # ---------------------------------------------------------------- cf_ext
    for table in CF_TABLES:
        if table not in existing:
            continue
        if "cf_ext" in _columns(table):
            continue
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("cf_ext", sa.JSON(), nullable=True))


def downgrade() -> None:
    existing = set(_tables())
    for table in CF_TABLES:
        if table in existing and "cf_ext" in _columns(table):
            with op.batch_alter_table(table) as batch:
                batch.drop_column("cf_ext")

    if "custom_field_value" in existing:
        if "ix_cfv_lookup" in _indexes("custom_field_value"):
            op.drop_index("ix_cfv_lookup", table_name="custom_field_value")
        if "uk_cfv" in _uniques("custom_field_value"):
            with op.batch_alter_table("custom_field_value") as batch:
                batch.drop_constraint("uk_cfv", type_="unique")

    if "field_storage_meta" in existing and "uk_fsm" in _uniques("field_storage_meta"):
        with op.batch_alter_table("field_storage_meta") as batch:
            batch.drop_constraint("uk_fsm", type_="unique")

    if "custom_field" in existing and "uk_cf_key" in _uniques("custom_field"):
        with op.batch_alter_table("custom_field") as batch:
            batch.drop_constraint("uk_cf_key", type_="unique")
