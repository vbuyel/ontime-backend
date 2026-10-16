"""A master's e-mail (optional): the master is invited to each of their bookings in the
business Google Calendar, so the bookings appear in the master's own calendar.

Revision ID: w34d6e8f0a25
Revises: v23c5d7e9f14
Create Date: 2026-10-16 15:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "w34d6e8f0a25"
down_revision: str | None = "v23c5d7e9f14"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE personnel ADD COLUMN email varchar(320)")


def downgrade() -> None:
    op.execute("ALTER TABLE personnel DROP COLUMN email")
