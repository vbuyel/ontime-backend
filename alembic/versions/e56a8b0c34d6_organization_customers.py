"""organization_customers: per-business client base

Phase 1, step 1.4. ``customer_profiles`` stays a global profile table; the new
``organization_customers`` table is the client base of one business. It is seeded
from existing bookings and phone numbers are normalised to E.164.

Revision ID: e56a8b0c34d6
Revises: d45f7a9b23c5
Create Date: 2026-10-03 11:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e56a8b0c34d6"
down_revision: str | None = "d45f7a9b23c5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _normalize_existing_phones() -> None:
    """Best-effort E.164 normalisation of stored phones (skips unparseable/duplicate ones)."""
    from services.customers.phone import normalize_phone

    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, phone FROM customer_profiles")).fetchall()
    taken = {phone for _, phone in rows}
    for row_id, phone in rows:
        try:
            normalized = normalize_phone(phone)
        except ValueError:
            continue
        if normalized == phone or normalized in taken:
            continue
        conn.execute(
            sa.text("UPDATE customer_profiles SET phone = :p WHERE id = :i"),
            {"p": normalized, "i": row_id},
        )
        taken.discard(phone)
        taken.add(normalized)


def upgrade() -> None:
    op.create_table(
        "organization_customers",
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customer_profiles.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("organization_id", "customer_id"),
    )
    op.create_index(
        "ix_organization_customers_customer",
        "organization_customers",
        ["customer_id"],
        unique=False,
    )
    op.execute(
        "INSERT INTO organization_customers (organization_id, customer_id) "
        "SELECT DISTINCT organization_id, customer_id FROM bookings "
        "ON CONFLICT DO NOTHING"
    )
    _normalize_existing_phones()


def downgrade() -> None:
    op.drop_index("ix_organization_customers_customer", table_name="organization_customers")
    op.drop_table("organization_customers")
