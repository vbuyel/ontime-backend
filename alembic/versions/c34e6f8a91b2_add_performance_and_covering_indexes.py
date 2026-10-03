"""add performance and covering indexes

Revision ID: c34e6f8a91b2
Revises: b23d5e7f12a4
Create Date: 2026-09-25 18:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c34e6f8a91b2"
down_revision: str | None = "b23d5e7f12a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Unique indexes on token hashes for O(1) auth lookup and integrity
    op.create_index(
        "ix_refresh_tokens_hash",
        "refresh_tokens",
        ["token_hash"],
        unique=True,
    )
    op.create_index(
        "ix_password_reset_tokens_hash",
        "password_reset_tokens",
        ["token_hash"],
        unique=True,
    )

    # 2. Covering partial index for slot occupancy check (enables Index Only Scan)
    op.create_index(
        "ix_bookings_active_personnel_window",
        "bookings",
        ["personnel_id", "starts_at", "ends_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('held', 'confirmed')"),
    )

    # 3. Composite indexes to eliminate Top-N sort during keyset pagination
    op.create_index(
        "ix_bookings_org_created_id",
        "bookings",
        ["organization_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_personnel_org_created_id",
        "personnel",
        ["organization_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_services_org_created_id",
        "services",
        ["organization_id", "created_at", "id"],
        unique=False,
    )

    # 4. Indexes for personnel eligibility lookup on service_id alone
    op.create_index(
        "ix_personnel_services_service_id",
        "personnel_services",
        ["service_id"],
        unique=False,
    )
    op.create_index(
        "ix_personnel_services_service_personnel",
        "personnel_services",
        ["service_id", "personnel_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_personnel_services_service_personnel", table_name="personnel_services")
    op.drop_index("ix_personnel_services_service_id", table_name="personnel_services")
    op.drop_index("ix_services_org_created_id", table_name="services")
    op.drop_index("ix_personnel_org_created_id", table_name="personnel")
    op.drop_index("ix_bookings_org_created_id", table_name="bookings")
    op.drop_index("ix_bookings_active_personnel_window", table_name="bookings")
    op.drop_index("ix_password_reset_tokens_hash", table_name="password_reset_tokens")
    op.drop_index("ix_refresh_tokens_hash", table_name="refresh_tokens")
