"""client blocking

Revision ID: 9f4e2a7c1b30
Revises: d82c6f19a403
Create Date: 2026-12-04 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9f4e2a7c1b30"
down_revision: str | Sequence[str] | None = "d82c6f19a403"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("clients", sa.Column("blocked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("clients", sa.Column("block_reason", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_clients_block_reason_requires_blocked"),
        "clients",
        "blocked_at IS NOT NULL OR block_reason IS NULL",
    )
    op.create_check_constraint(
        op.f("ck_clients_block_reason_valid"),
        "clients",
        "block_reason IS NULL OR (block_reason ~ '[^[:space:]]' AND char_length(block_reason) <= 500)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_clients_block_reason_valid"), "clients", type_="check")
    op.drop_constraint(op.f("ck_clients_block_reason_requires_blocked"), "clients", type_="check")
    op.drop_column("clients", "block_reason")
    op.drop_column("clients", "blocked_at")
