"""账号有效期与在线续费：用户失效日 + 套餐/订单/支付/到期提醒

背景（``docs/17_账号有效期与在线续费.md``）：

1. ``sys_user`` 增加 ``expire_at``（``NULL`` = 永久有效）。到期后登录被拒，
   存量会话在下一次请求时由 ``api/deps.py::current_ctx`` 立即拦下。
2. 新增 ``saas_plan`` / ``saas_order`` / ``saas_payment`` / ``account_expiry_notice``
   四张表支撑「选套餐 → 下单 → 支付 → 自动顺延有效期」与到期前 7/3/1 天提醒。

本迁移幂等：先探测 ``_tables()`` / ``_columns()`` / ``_indexes()``。

Revision ID: a3c9e14d7b52
Revises: f2d5b18ae641
Create Date: 2026-11-05 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "a3c9e14d7b52"
down_revision = "f2d5b18ae641"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def _audit_columns() -> list[sa.Column]:
    """``AuditModel`` 的公共列（租户 + 审计 + 软删 + 乐观锁 + 备注）。"""
    return [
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
    ]


def _stamp_columns() -> list[sa.Column]:
    """``Base`` + ``TimestampMixin`` 的公共列。"""
    return [
        sa.Column("tenant_id", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    ]


def upgrade() -> None:
    tables = _tables()

    # ---------------------------------------------------------------- sys_user
    if "sys_user" in tables:
        if "expire_at" not in _columns("sys_user"):
            with op.batch_alter_table("sys_user") as batch:
                batch.add_column(sa.Column("expire_at", sa.DateTime(), nullable=True))
        if "expire_set_by" not in _columns("sys_user"):
            with op.batch_alter_table("sys_user") as batch:
                batch.add_column(sa.Column("expire_set_by", sa.BigInteger(), nullable=True))
        if "expire_set_at" not in _columns("sys_user"):
            with op.batch_alter_table("sys_user") as batch:
                batch.add_column(sa.Column("expire_set_at", sa.DateTime(), nullable=True))
        if "ix_sys_user_expire_at" not in _indexes("sys_user"):
            op.create_index("ix_sys_user_expire_at", "sys_user", ["expire_at"], unique=False)

    # ---------------------------------------------------------------- saas_plan
    if "saas_plan" not in tables:
        op.create_table(
            "saas_plan",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("code", sa.String(32), nullable=False),
            sa.Column("name", sa.String(64), nullable=False),
            sa.Column("duration_days", sa.Integer(), nullable=False, server_default="365"),
            sa.Column("price_cents", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("original_price_cents", sa.BigInteger(), nullable=True),
            sa.Column("seat_limit", sa.Integer(), nullable=True),
            sa.Column("device_scope", sa.String(100), nullable=True),
            sa.Column("features", sa.JSON(), nullable=True),
            sa.Column("description", sa.String(255), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="ON"),
            sa.Column("sort_no", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("is_recommended", sa.SmallInteger(), nullable=False, server_default="0"),
            *_audit_columns(),
        )
        op.create_index("ix_saas_plan_code", "saas_plan", ["code"], unique=False)
        op.create_index("ix_saas_plan_status", "saas_plan", ["status"], unique=False)
        op.create_index("ix_saas_plan_tenant_id", "saas_plan", ["tenant_id"], unique=False)

    # --------------------------------------------------------------- saas_order
    if "saas_order" not in tables:
        op.create_table(
            "saas_order",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("order_no", sa.String(64), nullable=False),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            sa.Column("account", sa.String(50), nullable=True),
            sa.Column("plan_id", sa.BigInteger(), nullable=True),
            sa.Column("plan_code", sa.String(32), nullable=True),
            sa.Column("plan_name", sa.String(64), nullable=True),
            sa.Column("duration_days", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("amount_cents", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("list_price_cents", sa.BigInteger(), nullable=True),
            sa.Column("discount_cents", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
            sa.Column("pay_channel", sa.String(20), nullable=False, server_default="MOCK"),
            sa.Column("paid_at", sa.DateTime(), nullable=True),
            sa.Column("close_at", sa.DateTime(), nullable=True),
            sa.Column("expire_at_before", sa.DateTime(), nullable=True),
            sa.Column("expire_at_after", sa.DateTime(), nullable=True),
            sa.Column("cancel_reason", sa.String(255), nullable=True),
            sa.Column("client_uuid", sa.String(64), nullable=True),
            *_audit_columns(),
        )
        op.create_index("ix_saas_order_order_no", "saas_order", ["order_no"], unique=False)
        op.create_index("ix_saas_order_user_id", "saas_order", ["user_id"], unique=False)
        op.create_index("ix_saas_order_status", "saas_order", ["status"], unique=False)
        op.create_index("ix_saas_order_client_uuid", "saas_order", ["client_uuid"], unique=False)
        op.create_index("ix_saas_order_tenant_id", "saas_order", ["tenant_id"], unique=False)
        op.create_index(
            "uq_saas_order_no", "saas_order", ["tenant_id", "order_no"], unique=True
        )

    # ------------------------------------------------------------- saas_payment
    if "saas_payment" not in tables:
        op.create_table(
            "saas_payment",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("order_no", sa.String(64), nullable=False),
            sa.Column("channel", sa.String(20), nullable=False, server_default="MOCK"),
            sa.Column("channel_trade_no", sa.String(64), nullable=False),
            sa.Column("amount_cents", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(20), nullable=False, server_default="SUCCESS"),
            sa.Column("request_payload", sa.JSON(), nullable=True),
            sa.Column("callback_payload", sa.Text(), nullable=True),
            sa.Column("sign_verified", sa.SmallInteger(), nullable=False, server_default="0"),
            sa.Column("notified_at", sa.DateTime(), nullable=True),
            *_stamp_columns(),
        )
        op.create_index(
            "ix_saas_payment_order_no", "saas_payment", ["order_no"], unique=False
        )
        op.create_index(
            "ix_saas_payment_tenant_id", "saas_payment", ["tenant_id"], unique=False
        )
        op.create_index(
            "uq_saas_payment_trade",
            "saas_payment",
            ["tenant_id", "channel", "channel_trade_no"],
            unique=True,
        )

    # ------------------------------------------------------- account_expiry_notice
    if "account_expiry_notice" not in tables:
        op.create_table(
            "account_expiry_notice",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            sa.Column("expire_on", sa.Date(), nullable=False),
            sa.Column("days_before", sa.Integer(), nullable=False),
            sa.Column("channel", sa.String(20), nullable=False, server_default="INBOX"),
            sa.Column("sent_at", sa.DateTime(), nullable=True),
            *_stamp_columns(),
        )
        op.create_index(
            "ix_account_expiry_notice_user_id",
            "account_expiry_notice",
            ["user_id"],
            unique=False,
        )
        op.create_index(
            "ix_account_expiry_notice_tenant_id",
            "account_expiry_notice",
            ["tenant_id"],
            unique=False,
        )
        op.create_index(
            "uq_account_expiry_notice_slot",
            "account_expiry_notice",
            ["tenant_id", "user_id", "expire_on", "days_before"],
            unique=True,
        )


def downgrade() -> None:
    tables = _tables()
    for name in ("account_expiry_notice", "saas_payment", "saas_order", "saas_plan"):
        if name in tables:
            op.drop_table(name)
    if "sys_user" in tables:
        if "ix_sys_user_expire_at" in _indexes("sys_user"):
            op.drop_index("ix_sys_user_expire_at", table_name="sys_user")
        for column in ("expire_set_at", "expire_set_by", "expire_at"):
            if column in _columns("sys_user"):
                with op.batch_alter_table("sys_user") as batch:
                    batch.drop_column(column)
