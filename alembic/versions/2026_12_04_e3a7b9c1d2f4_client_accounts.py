"""client accounts

Revision ID: e3a7b9c1d2f4
Revises: d82c6f19a403
Create Date: 2026-12-04 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e3a7b9c1d2f4"
down_revision: str | Sequence[str] | None = "d82c6f19a403"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("phone", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(op.f("ck_users_phone_format"), "users", r"phone ~ '^\+375[0-9]{9}$'")

    op.add_column("clients", sa.Column("user_id", sa.BigInteger(), nullable=True))
    op.add_column("clients", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.alter_column("clients", "phone", existing_type=sa.Text(), nullable=True)
    op.create_foreign_key(
        op.f("fk_clients_user_id_users"), "clients", "users", ["user_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index(op.f("ix_clients_user_id"), "clients", ["user_id"], unique=False)
    op.create_check_constraint(
        op.f("ck_clients_phone_required_unless_deleted"), "clients", "deleted_at IS NOT NULL OR phone IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_clients_phone_required_unless_deleted"), "clients", type_="check")
    op.drop_index(op.f("ix_clients_user_id"), table_name="clients")
    op.drop_constraint(op.f("fk_clients_user_id_users"), "clients", type_="foreignkey")
    op.alter_column("clients", "phone", existing_type=sa.Text(), nullable=False)
    op.drop_column("clients", "deleted_at")
    op.drop_column("clients", "user_id")

    op.drop_constraint(op.f("ck_users_phone_format"), "users", type_="check")
    op.drop_column("users", "deleted_at")
    op.drop_column("users", "phone")
