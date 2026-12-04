"""client card: notes, blocking, soft delete and tags

Revision ID: a1b2c3d4e5f6
Revises: d82c6f19a403
Create Date: 2026-12-04 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "d82c6f19a403"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("clients", "phone", existing_type=sa.Text(), nullable=True)
    op.add_column("clients", sa.Column("notes", sa.Text(), server_default="", nullable=False))
    op.add_column("clients", sa.Column("blocked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("clients", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(op.f("ck_clients_notes_length"), "clients", "char_length(notes) <= 2000")
    op.create_check_constraint(
        op.f("ck_clients_phone_unless_deleted"), "clients", "(deleted_at IS NULL) = (phone IS NOT NULL)"
    )
    op.create_index(
        "ix_clients_telegram_chat_id",
        "clients",
        ["telegram_chat_id"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL AND telegram_chat_id IS NOT NULL"),
    )

    op.create_table(
        "client_tags",
        sa.Column("client_id", sa.BigInteger(), nullable=False),
        sa.Column("tag", sa.Text(), nullable=False),
        sa.CheckConstraint("char_length(tag) BETWEEN 1 AND 20", name=op.f("ck_client_tags_tag_length")),
        sa.CheckConstraint("tag = lower(btrim(tag))", name=op.f("ck_client_tags_tag_normalized")),
        sa.ForeignKeyConstraint(
            ["client_id"], ["clients.id"], name=op.f("fk_client_tags_client_id_clients"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("client_id", "tag", name=op.f("pk_client_tags")),
    )
    op.create_index("ix_client_tags_tag_client_id", "client_tags", ["tag", "client_id"], unique=False)
    op.create_index(
        "ix_records_client_id_starts_at",
        "records",
        ["client_id", sa.text("starts_at DESC"), sa.text("id DESC")],
        unique=False,
    )


def downgrade() -> None:
    deleted_count = op.get_bind().execute(sa.text("SELECT count(*) FROM clients WHERE phone IS NULL")).scalar_one()
    if deleted_count:
        raise RuntimeError(f"Cannot downgrade: {deleted_count} soft-deleted client rows have NULL phone")
    op.drop_index("ix_records_client_id_starts_at", table_name="records")
    op.drop_index("ix_client_tags_tag_client_id", table_name="client_tags")
    op.drop_table("client_tags")
    op.drop_index("ix_clients_telegram_chat_id", table_name="clients")
    op.drop_constraint(op.f("ck_clients_phone_unless_deleted"), "clients", type_="check")
    op.drop_constraint(op.f("ck_clients_notes_length"), "clients", type_="check")
    op.drop_column("clients", "deleted_at")
    op.drop_column("clients", "blocked_at")
    op.drop_column("clients", "notes")
    op.alter_column("clients", "phone", existing_type=sa.Text(), nullable=False)
