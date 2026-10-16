"""resource management: soft delete, search indexes, reviews, e-mail change

Phase 4, steps 4.1 / 4.2 / 4.3 / 4.4 / 4.6.

* ``deleted_at`` on ``organizations`` / ``services`` / ``personnel`` /
  ``customer_profiles`` (soft delete; financial records are never cascaded away);
* ``customer_profiles.phone``: the plain ``UNIQUE`` becomes a partial unique index
  ``WHERE deleted_at IS NULL`` so an erased profile frees its phone number;
* ``pg_trgm`` + GIN indexes for the ``q`` substring search (services, customers);
* ``reviews`` and the denormalised ``personnel.rating_avg`` / ``rating_count``;
* ``email_change_tokens`` (``PATCH /auth/me`` e-mail re-confirmation).

Revision ID: i90e2f4a78b0
Revises: h89d1e3f67a9
Create Date: 2026-10-03 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "i90e2f4a78b0"
down_revision: str | None = "h89d1e3f67a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOFT_DELETE_TABLES = ("organizations", "services", "personnel", "customer_profiles")
_CUSTOMER_TRGM_COLUMNS = ("first_name", "last_name", "email")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    # --- soft delete ---------------------------------------------------
    for table in _SOFT_DELETE_TABLES:
        op.add_column(table, sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))

    # --- phone uniqueness only among live profiles ---------------------
    op.drop_constraint("customer_profiles_phone_key", "customer_profiles", type_="unique")
    op.create_index(
        "uq_customer_profiles_phone_active",
        "customer_profiles",
        ["phone"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # --- substring search (q) ------------------------------------------
    op.create_index(
        "ix_services_name_trgm",
        "services",
        ["name"],
        postgresql_using="gin",
        postgresql_ops={"name": "gin_trgm_ops"},
    )
    for column in _CUSTOMER_TRGM_COLUMNS:
        op.create_index(
            f"ix_customer_profiles_{column}_trgm",
            "customer_profiles",
            [column],
            postgresql_using="gin",
            postgresql_ops={column: "gin_trgm_ops"},
        )

    # --- ratings ---------------------------------------------------------
    op.add_column(
        "personnel",
        sa.Column("rating_avg", sa.Numeric(3, 2), server_default="0", nullable=False),
    )
    op.add_column(
        "personnel",
        sa.Column("rating_count", sa.Integer(), server_default="0", nullable=False),
    )

    op.create_table(
        "reviews",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("booking_id", sa.UUID(), nullable=False),
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("personnel_id", sa.UUID(), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="published", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name="ck_reviews_rating"),
        sa.CheckConstraint("status IN ('published','hidden')", name="ck_reviews_status"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["booking_id"], ["bookings.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["customer_id"], ["customer_profiles.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["organization_id", "personnel_id"],
            ["personnel.organization_id", "personnel.id"],
            name="reviews_organization_id_personnel_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("booking_id", name="uq_reviews_booking"),
    )
    op.create_index(
        "ix_reviews_personnel_created", "reviews", ["personnel_id", "created_at", "id"]
    )

    # --- e-mail change confirmation --------------------------------------
    op.create_table(
        "email_change_tokens",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("new_email", sa.String(length=320), nullable=False),
        sa.Column("token_hash", sa.String(length=200), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_email_change_tokens_user", "email_change_tokens", ["user_id"])
    op.create_index(
        "ix_email_change_tokens_hash", "email_change_tokens", ["token_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_email_change_tokens_hash", table_name="email_change_tokens")
    op.drop_index("ix_email_change_tokens_user", table_name="email_change_tokens")
    op.drop_table("email_change_tokens")

    op.drop_index("ix_reviews_personnel_created", table_name="reviews")
    op.drop_table("reviews")
    op.drop_column("personnel", "rating_count")
    op.drop_column("personnel", "rating_avg")

    for column in reversed(_CUSTOMER_TRGM_COLUMNS):
        op.drop_index(f"ix_customer_profiles_{column}_trgm", table_name="customer_profiles")
    op.drop_index("ix_services_name_trgm", table_name="services")

    op.drop_index("uq_customer_profiles_phone_active", table_name="customer_profiles")
    # Erased profiles were anonymised with a unique placeholder phone, so the plain
    # constraint can be restored.
    op.create_unique_constraint("customer_profiles_phone_key", "customer_profiles", ["phone"])

    for table in reversed(_SOFT_DELETE_TABLES):
        op.drop_column(table, "deleted_at")
