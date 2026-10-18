"""Reminder times chosen by the client, and the client's "I will come" answer.

* ``notification_preferences.reminder_leads``: minutes before a visit to remind at
  (NULL = the default, 24 h);
* ``booking_attendance``: one row when the client confirmed a visit from the reminder.

Revision ID: x45e7f9a1b36
Revises: w34d6e8f0a25
Create Date: 2026-10-18 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "x45e7f9a1b36"
down_revision: str | None = "w34d6e8f0a25"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE notification_preferences ADD COLUMN reminder_leads integer[]")
    op.execute(
        """
        CREATE TABLE booking_attendance (
            booking_id uuid PRIMARY KEY REFERENCES bookings(id) ON DELETE CASCADE,
            confirmed_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE booking_attendance")
    op.execute("ALTER TABLE notification_preferences DROP COLUMN reminder_leads")
