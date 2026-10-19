"""Slot watches: a client asks to be told when a busy time becomes free.

Revision ID: y56f8a0b2c47
Revises: x45e7f9a1b36
Create Date: 2026-10-18 18:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "y56f8a0b2c47"
down_revision: str | None = "x45e7f9a1b36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE slot_watches (
            id uuid PRIMARY KEY,
            organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            customer_id uuid NOT NULL REFERENCES customer_profiles(id) ON DELETE CASCADE,
            service_id uuid NOT NULL,
            personnel_id uuid,
            window_start timestamptz NOT NULL,
            window_end timestamptz NOT NULL,
            status varchar(20) NOT NULL DEFAULT 'active',
            notified_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_slot_watches_window CHECK (window_start <= window_end),
            CONSTRAINT ck_slot_watches_status
                CHECK (status IN ('active','notified','cancelled','expired'))
        )
        """
    )
    op.execute("CREATE INDEX ix_slot_watches_customer ON slot_watches (customer_id, created_at)")
    op.execute(
        "CREATE INDEX ix_slot_watches_active ON slot_watches (organization_id, created_at) "
        "WHERE status = 'active'"
    )


def downgrade() -> None:
    op.execute("DROP TABLE slot_watches")
