"""Remove Viber: link tokens, the customer binding and the consent flag.

Revision ID: p67c9d1e35a7
Revises: o56b8c0d24f6
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "p67c9d1e35a7"
down_revision: str | None = "o56b8c0d24f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS viber_link_tokens")
    op.execute("ALTER TABLE customer_profiles DROP COLUMN IF EXISTS viber_user_id")
    op.execute("ALTER TABLE notification_preferences DROP COLUMN IF EXISTS viber_enabled")
    # Messages that were already sent over Viber stay in the log as 'viber' rows would
    # have violated the channel constraint, so there is nothing to migrate.


def downgrade() -> None:
    op.execute("ALTER TABLE notification_preferences ADD COLUMN viber_enabled boolean NOT NULL DEFAULT true")
    op.execute("ALTER TABLE customer_profiles ADD COLUMN viber_user_id varchar(255)")
    op.execute(
        """
        CREATE TABLE viber_link_tokens (
            token varchar(80) PRIMARY KEY,
            customer_id uuid NOT NULL REFERENCES customer_profiles(id) ON DELETE CASCADE,
            expires_at timestamptz NOT NULL
        )
        """
    )
