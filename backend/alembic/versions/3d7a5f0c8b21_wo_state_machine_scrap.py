"""工单状态机补齐 + 完工自动入库 + 独立报废单

「第一批 P0 闭环」的三处 DDL：

1. **MF-005 工单状态机**：``work_order`` 补 ``planned_at / dispatched_at /
   paused_at / pause_reason / received_at / received_qty``，让「已排产 / 已派工 /
   已暂停 / 已入库」这些状态有落库的时点与原因，报表与看板可直接读列而不必翻审计日志。
2. **WM-009 完工自动入库**：落库字段即上面的 ``received_at / received_qty``；
   入库单本身复用 ``stock_order``（``src_doc_type='work_order'``），不新增表。
3. **MF-032 / QM-020 报废单**：新增 ``scrap_order``，与返工单分离，
   走 草稿→待审批→已批准→已出库 的审批流，执行时生成 ``SCRAP_OUT`` 出库单，
   金额 ``amount = qty × unit_cost`` 是质量成本（报废损失）的取数口径。

Revision ID: 3d7a5f0c8b21
Revises: 9c1f4a2b7e30, c4a7e3b91f52
Create Date: 2026-11-20 09:00:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '3d7a5f0c8b21'
down_revision = ('9c1f4a2b7e30', 'c4a7e3b91f52')
branch_labels = None
depends_on = None


WO_COLUMNS = (
    ("planned_at", sa.DateTime(), True),
    ("dispatched_at", sa.DateTime(), True),
    ("paused_at", sa.DateTime(), True),
    ("pause_reason", sa.String(length=255), True),
    ("received_at", sa.DateTime(), True),
    ("received_qty", sa.Numeric(18, 4), False),
)

SCRAP_INDEXES = (
    ("ix_scrap_order_scrap_no", ["scrap_no"]),
    ("ix_scrap_order_wo_id", ["wo_id"]),
    ("ix_scrap_order_task_id", ["task_id"]),
    ("ix_scrap_order_process_id", ["process_id"]),
    ("ix_scrap_order_product_id", ["product_id"]),
    ("ix_scrap_order_batch_no", ["batch_no"]),
    ("ix_scrap_order_defect_record_id", ["defect_record_id"]),
    ("ix_scrap_order_status", ["status"]),
    ("ix_scrap_order_tenant_id", ["tenant_id"]),
    ("ix_scrap_order_is_deleted", ["is_deleted"]),
)


def _columns(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {item["name"] for item in inspector.get_columns(table)}


def upgrade() -> None:
    existing = _columns("work_order")
    for name, type_, nullable in WO_COLUMNS:
        if name in existing:
            continue
        kwargs: dict = {"nullable": nullable}
        if name == "received_qty":
            kwargs["server_default"] = "0"
        op.add_column("work_order", sa.Column(name, type_, **kwargs))

    op.create_table(
        "scrap_order",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("scrap_no", sa.String(length=64), nullable=False),
        sa.Column("wo_id", sa.BigInteger()),
        sa.Column("wo_no", sa.String(length=64)),
        sa.Column("task_id", sa.BigInteger()),
        sa.Column("process_id", sa.BigInteger()),
        sa.Column("process_name", sa.String(length=128)),
        sa.Column("product_id", sa.BigInteger()),
        sa.Column("product_code", sa.String(length=64)),
        sa.Column("product_name", sa.String(length=128)),
        sa.Column("unit_id", sa.BigInteger()),
        sa.Column("unit_name", sa.String(length=32)),
        sa.Column("batch_no", sa.String(length=64)),
        sa.Column("warehouse_id", sa.BigInteger()),
        sa.Column("warehouse_name", sa.String(length=128)),
        sa.Column("qty", sa.Numeric(18, 4), nullable=False),
        sa.Column("unit_cost", sa.Numeric(18, 6), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("defect_item_id", sa.BigInteger()),
        sa.Column("defect_item_name", sa.String(length=128)),
        sa.Column("defect_record_id", sa.BigInteger()),
        sa.Column("reason", sa.String(length=255)),
        sa.Column("responsibility", sa.String(length=32)),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("apply_user_id", sa.BigInteger()),
        sa.Column("apply_name", sa.String(length=50)),
        sa.Column("approved_by", sa.BigInteger()),
        sa.Column("approved_name", sa.String(length=50)),
        sa.Column("approved_at", sa.DateTime()),
        sa.Column("reject_reason", sa.String(length=255)),
        sa.Column("executed_at", sa.DateTime()),
        sa.Column("stock_order_id", sa.BigInteger()),
        sa.Column("stock_order_no", sa.String(length=64)),
        sa.Column("cancel_reason", sa.String(length=255)),
        # --- AuditModel 公共列 ---
        sa.Column("tenant_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.BigInteger()),
        sa.Column("updated_by", sa.BigInteger()),
        sa.Column("is_deleted", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("deleted_at", sa.DateTime()),
        sa.Column("deleted_by", sa.BigInteger()),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("remark", sa.String(length=500)),
        sa.PrimaryKeyConstraint("id", name="pk_scrap_order"),
    )
    for name, cols in SCRAP_INDEXES:
        op.create_index(name, "scrap_order", cols)


def downgrade() -> None:
    for name, _cols in reversed(SCRAP_INDEXES):
        op.drop_index(name, table_name="scrap_order")
    op.drop_table("scrap_order")

    existing = _columns("work_order")
    for name, _type, _nullable in reversed(WO_COLUMNS):
        if name in existing:
            op.drop_column("work_order", name)
