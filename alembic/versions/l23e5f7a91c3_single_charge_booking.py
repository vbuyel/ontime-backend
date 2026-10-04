"""One charge per booking: on_site or prepaid.

Revision ID: l23e5f7a91c3
Revises: k12c4d6e8f02
Create Date: 2026-10-04 19:40:00.000000

The client chooses ``on_site`` (platform fee) or ``prepaid`` (service + fee).
The old T-5h fee index is unused: the charge happens when an admin confirms.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "l23e5f7a91c3"
down_revision: str | None = "k12c4d6e8f02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE bookings SET payment_type = CASE payment_type
            WHEN 'pay_now' THEN 'prepaid'
            ELSE 'on_site'
        END
        """
    )
    op.execute("ALTER TABLE bookings DROP CONSTRAINT ck_bookings_payment_type")
    op.execute(
        """
        ALTER TABLE bookings
            ADD CONSTRAINT ck_bookings_payment_type
                CHECK (payment_type IN ('on_site', 'prepaid'))
        """
    )
    op.execute("DROP INDEX IF EXISTS ix_bookings_fee_due")


def downgrade() -> None:
    op.execute(
        """
        UPDATE bookings SET payment_type = CASE payment_type
            WHEN 'prepaid' THEN 'pay_now'
            ELSE 'pay_later'
        END
        """
    )
    op.execute("ALTER TABLE bookings DROP CONSTRAINT ck_bookings_payment_type")
    op.execute(
        """
        ALTER TABLE bookings
            ADD CONSTRAINT ck_bookings_payment_type
                CHECK (payment_type IN ('pay_now', 'pay_later', 'cash'))
        """
    )
    op.execute(
        """
        CREATE INDEX ix_bookings_fee_due ON bookings (starts_at)
        WHERE payment_status IN ('authorized', 'fee_pending') AND status = 'confirmed'
        """
    )
