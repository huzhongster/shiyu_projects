"""measurement units (PLT)

F-PLT-002 计量单位内核：单位换算表、换率留痕、单据行「主单位 + 录入单位」双记录、
库存结存单位快照、报工计量值与计价周期字段（F-PLT-001）。

所有 ``qty`` 列的语义固定为**主单位数量**（BR-PLT-020）；``input_*`` 列为录入原值，
``unit_rate_snapshot`` 为录入时的换算率，历史单据不随换率重算（BR-PLT-021）。

Revision ID: c3f8a41d9b27
Revises: b7e2d10c4f51
Create Date: 2025-05-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "c3f8a41d9b27"
down_revision: str | None = "b7e2d10c4f51"
branch_labels = None
depends_on = None

#: 带多单位留痕列的单据行/流水表（均为「数量 + 换算快照」语义）
CONVERTED_TABLES = (
    "stock_order_line",
    "stock_txn",
    "purchase_order_line",
    "purchase_receipt_line",
    "purchase_return_line",
    "sales_order_line",
    "shipment_line",
    "sales_return_line",
    "work_report",
)


def _add_conversion_columns(table: str) -> None:
    with op.batch_alter_table(table) as batch:
        batch.add_column(sa.Column("input_qty", sa.Numeric(18, 4), nullable=True))
        batch.add_column(sa.Column("input_unit_id", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("input_unit_name", sa.String(32), nullable=True))
        batch.add_column(
            sa.Column(
                "unit_rate_snapshot",
                sa.Numeric(18, 6),
                nullable=False,
                server_default="1",
            )
        )


def _drop_conversion_columns(table: str) -> None:
    with op.batch_alter_table(table) as batch:
        batch.drop_column("unit_rate_snapshot")
        batch.drop_column("input_unit_name")
        batch.drop_column("input_unit_id")
        batch.drop_column("input_qty")


def upgrade() -> None:
    # ------------------------------------------------------------- 单位主数据
    with op.batch_alter_table("unit") as batch:
        batch.add_column(
            sa.Column("convert_type", sa.String(16), nullable=False, server_default="FIXED")
        )
        batch.add_column(
            sa.Column("allow_entry", sa.SmallInteger(), nullable=False, server_default="1")
        )

    with op.batch_alter_table("product") as batch:
        batch.add_column(
            sa.Column("unit_mode", sa.String(16), nullable=False, server_default="SINGLE")
        )

    # ------------------------------------------------------------- 计量工资方案
    with op.batch_alter_table("pay_scheme") as batch:
        batch.add_column(sa.Column("metric_unit_id", sa.BigInteger(), nullable=True))
        batch.add_column(
            sa.Column("defect_rate", sa.Numeric(8, 4), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column("tier_scope", sa.String(16), nullable=False, server_default="NONE")
        )
        batch.add_column(
            sa.Column("tier_mode", sa.String(16), nullable=False, server_default="FLAT")
        )

    # ------------------------------------------------------------- 单据行换算留痕
    for table in CONVERTED_TABLES:
        _add_conversion_columns(table)

    # 报工：计量单位快照 + 报工日期（阶梯「按日」累计的索引列）
    with op.batch_alter_table("work_report") as batch:
        batch.add_column(sa.Column("metric_unit_id", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("metric_unit_name", sa.String(32), nullable=True))
        batch.add_column(sa.Column("report_date", sa.Date(), nullable=True))
    op.create_index("ix_work_report_report_date", "work_report", ["report_date"], unique=False)

    # 库存：流水补单位快照，结存补主单位（用于审计比对）
    with op.batch_alter_table("stock_txn") as batch:
        batch.add_column(sa.Column("unit_id", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("unit_name", sa.String(32), nullable=True))
    with op.batch_alter_table("stock_balance") as batch:
        batch.add_column(sa.Column("unit_id", sa.BigInteger(), nullable=True))

    # 工资明细：阶梯命中的口径快照
    with op.batch_alter_table("wage_detail") as batch:
        batch.add_column(sa.Column("tier_applied", sa.JSON(), nullable=True))

    # ------------------------------------------------------------- 新表
    op.create_table(
        "product_unit",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("unit_id", sa.BigInteger(), nullable=False),
        sa.Column("unit_name", sa.String(32), nullable=True),
        sa.Column("unit_code", sa.String(32), nullable=True),
        sa.Column("rate", sa.Numeric(18, 6), nullable=False, server_default="1"),
        sa.Column("is_base", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("is_default_input", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("seq", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column("tenant_id", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("is_deleted", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("deleted_by", sa.BigInteger(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("remark", sa.String(500), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_unit")),
    )
    with op.batch_alter_table("product_unit") as batch:
        batch.create_index(batch.f("ix_product_unit_product_id"), ["product_id"], unique=False)
        batch.create_index(batch.f("ix_product_unit_unit_id"), ["unit_id"], unique=False)
        batch.create_index(batch.f("ix_product_unit_is_deleted"), ["is_deleted"], unique=False)
        batch.create_index(batch.f("ix_product_unit_tenant_id"), ["tenant_id"], unique=False)

    op.create_table(
        "unit_change_log",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("tenant_id", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("unit_id", sa.BigInteger(), nullable=False),
        sa.Column("old_rate", sa.Numeric(18, 6), nullable=False, server_default="1"),
        sa.Column("new_rate", sa.Numeric(18, 6), nullable=False, server_default="1"),
        sa.Column("reason", sa.String(255), nullable=True),
        sa.Column("operator_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_unit_change_log")),
    )
    with op.batch_alter_table("unit_change_log") as batch:
        batch.create_index(
            batch.f("ix_unit_change_log_tenant_id"), ["tenant_id"], unique=False
        )
        batch.create_index(
            batch.f("ix_unit_change_log_product_id"), ["product_id"], unique=False
        )
        batch.create_index(batch.f("ix_unit_change_log_unit_id"), ["unit_id"], unique=False)

    # ------------------------------------------------------------- 存量回填
    # 历史数据全部按「1:1，主单位录入」解释（BR-PLT-025 向后兼容）
    for table in CONVERTED_TABLES:
        if table == "work_report":
            op.execute(
                "UPDATE work_report SET input_qty = report_qty "
                "WHERE input_qty IS NULL"
            )
        else:
            op.execute(f"UPDATE {table} SET input_qty = qty WHERE input_qty IS NULL")
        op.execute(f"UPDATE {table} SET unit_rate_snapshot = 1 WHERE unit_rate_snapshot IS NULL")

    op.execute(
        "UPDATE work_report SET report_date = date(COALESCE(end_at, created_at)) "
        "WHERE report_date IS NULL"
    )
    op.execute(
        "UPDATE stock_txn SET unit_id = (SELECT p.unit_id FROM product p "
        "WHERE p.id = stock_txn.product_id) WHERE unit_id IS NULL"
    )
    op.execute(
        "UPDATE stock_txn SET unit_name = (SELECT p.unit_name FROM product p "
        "WHERE p.id = stock_txn.product_id) WHERE unit_name IS NULL"
    )
    op.execute(
        "UPDATE stock_balance SET unit_id = (SELECT p.unit_id FROM product p "
        "WHERE p.id = stock_balance.product_id) WHERE unit_id IS NULL"
    )
    # 单单位产品补齐主单位行，让换算内核始终有唯一真相源
    op.execute(
        "INSERT INTO product_unit (product_id, unit_id, unit_name, unit_code, rate, "
        "is_base, is_default_input, seq, status, tenant_id, created_at, updated_at, "
        "is_deleted, version) "
        "SELECT p.id, p.unit_id, p.unit_name, u.code, 1, 1, 1, 1, 'ACTIVE', p.tenant_id, "
        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 0, 1 "
        "FROM product p LEFT JOIN unit u ON u.id = p.unit_id "
        "WHERE p.unit_id IS NOT NULL AND p.is_deleted = 0 "
        "AND NOT EXISTS (SELECT 1 FROM product_unit pu WHERE pu.product_id = p.id "
        "AND pu.is_deleted = 0)"
    )


def downgrade() -> None:
    op.execute("DELETE FROM product_unit")
    op.drop_table("unit_change_log")
    op.drop_table("product_unit")

    with op.batch_alter_table("wage_detail") as batch:
        batch.drop_column("tier_applied")
    with op.batch_alter_table("stock_balance") as batch:
        batch.drop_column("unit_id")
    with op.batch_alter_table("stock_txn") as batch:
        batch.drop_column("unit_name")
        batch.drop_column("unit_id")

    op.drop_index("ix_work_report_report_date", table_name="work_report")
    with op.batch_alter_table("work_report") as batch:
        batch.drop_column("report_date")
        batch.drop_column("metric_unit_name")
        batch.drop_column("metric_unit_id")

    for table in reversed(CONVERTED_TABLES):
        _drop_conversion_columns(table)

    with op.batch_alter_table("pay_scheme") as batch:
        batch.drop_column("tier_mode")
        batch.drop_column("tier_scope")
        batch.drop_column("defect_rate")
        batch.drop_column("metric_unit_id")

    with op.batch_alter_table("product") as batch:
        batch.drop_column("unit_mode")

    with op.batch_alter_table("unit") as batch:
        batch.drop_column("allow_entry")
        batch.drop_column("convert_type")
