"""purchase receipt audited_by

采购入库单审核留痕（BR-PUR-013）：补充 ``audited_by``。

Revision ID: b7e2d10c4f51
Revises: 9c1f4a2b7e30
Create Date: 2025-05-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2d10c4f51"
down_revision: str | None = "9c1f4a2b7e30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("purchase_receipt") as batch:
        batch.add_column(sa.Column("audited_by", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("purchase_receipt") as batch:
        batch.drop_column("audited_by")
