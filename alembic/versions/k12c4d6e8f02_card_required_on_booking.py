"""Bookings require a card: drop payment_type 'none'.

Revision ID: k12c4d6e8f02
Revises: j01a3b5c7d90
Create Date: 2026-10-04 11:20:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "k12c4d6e8f02"
down_revision: str | None = "j01a3b5c7d90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Historical card-free rows cannot stay: the check below rejects 'none'.
    # They had no Stripe charge, so they become pay_later with no saved card.
    op.execute("UPDATE bookings SET payment_type = 'pay_later' WHERE payment_type = 'none'")
    op.execute("ALTER TABLE bookings DROP CONSTRAINT ck_bookings_payment_type")
    op.execute(
        """
        ALTER TABLE bookings
            ADD CONSTRAINT ck_bookings_payment_type
                CHECK (payment_type IN ('pay_now','pay_later','cash')),
            ALTER COLUMN payment_type DROP DEFAULT
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE bookings DROP CONSTRAINT ck_bookings_payment_type")
    op.execute(
        """
        ALTER TABLE bookings
            ADD CONSTRAINT ck_bookings_payment_type
                CHECK (payment_type IN ('none','pay_now','pay_later','cash')),
            ALTER COLUMN payment_type SET DEFAULT 'none'
        """
    )
