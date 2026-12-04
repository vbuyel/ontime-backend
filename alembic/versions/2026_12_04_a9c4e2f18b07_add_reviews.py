"""add reviews table

Revision ID: a9c4e2f18b07
Revises: d82c6f19a403
Create Date: 2026-12-04 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9c4e2f18b07"
down_revision: str | Sequence[str] | None = "d82c6f19a403"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reviews",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("record_id", sa.BigInteger(), nullable=True),
        sa.Column("client_id", sa.BigInteger(), nullable=True),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("block_reason", sa.Text(), nullable=True),
        sa.Column("complaint_reason", sa.Text(), nullable=True),
        sa.Column("complaint_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name=op.f("ck_reviews_rating_range")),
        sa.CheckConstraint("char_length(text) BETWEEN 1 AND 1000", name=op.f("ck_reviews_text_length")),
        sa.CheckConstraint("text ~ '[^[:space:]]'", name=op.f("ck_reviews_text_not_blank")),
        sa.CheckConstraint(
            "status IN ('pending', 'published', 'rejected', 'blocked')",
            name=op.f("ck_reviews_status_known"),
        ),
        sa.CheckConstraint(
            "block_reason IS NULL OR char_length(block_reason) BETWEEN 1 AND 500",
            name=op.f("ck_reviews_block_reason_length"),
        ),
        sa.CheckConstraint(
            "complaint_reason IS NULL OR char_length(complaint_reason) BETWEEN 1 AND 500",
            name=op.f("ck_reviews_complaint_reason_length"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_reviews_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["records.id"],
            name=op.f("fk_reviews_record_id_records"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["client_id"],
            ["clients.id"],
            name=op.f("fk_reviews_client_id_clients"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reviews")),
        sa.UniqueConstraint("record_id", name=op.f("uq_reviews_record_id")),
    )
    op.create_index(
        "ix_reviews_org_published",
        "reviews",
        ["organization_id", "published_at"],
        unique=False,
        postgresql_where=sa.text("status = 'published'"),
    )
    op.create_index(
        "ix_reviews_org_client_created",
        "reviews",
        ["organization_id", "client_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_reviews_org_client_created", table_name="reviews")
    op.drop_index("ix_reviews_org_published", table_name="reviews", postgresql_where=sa.text("status = 'published'"))
    op.drop_table("reviews")
