"""booking correctness: hold TTL, no_show/expired, cancellation, org slot settings

Phase 2, steps 2.4 / 2.6 / 2.7 / 2.8.

* ``organizations.slot_step_minutes`` / ``min_lead_minutes``;
* ``bookings.held_until`` (a ``held`` booking must carry an expiry);
* new statuses ``expired`` and ``no_show``;
* ``bookings.cancelled_at`` / ``cancelled_by`` / ``cancellation_reason``.

The ``EXCLUDE`` constraint is intentionally untouched: only ``held`` and
``confirmed`` rows block a slot, so the new terminal statuses never do.

Revision ID: g78c0d2e56f8
Revises: f67b9c1d45e7
Create Date: 2026-10-03 13:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "g78c0d2e56f8"
down_revision: str | None = "f67b9c1d45e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STATUSES = "status IN ('held','confirmed','cancelled','completed')"
_NEW_STATUSES = "status IN ('held','confirmed','cancelled','completed','expired','no_show')"


def upgrade() -> None:
    # --- organizations -------------------------------------------------
    op.add_column(
        "organizations",
        sa.Column("slot_step_minutes", sa.Integer(), server_default="15", nullable=False),
    )
    op.add_column(
        "organizations",
        sa.Column("min_lead_minutes", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_check_constraint(
        "ck_organizations_slot_step",
        "organizations",
        "slot_step_minutes IN (5, 10, 15, 20, 30, 60)",
    )
    op.create_check_constraint(
        "ck_organizations_min_lead", "organizations", "min_lead_minutes >= 0"
    )

    # --- bookings ------------------------------------------------------
    op.add_column("bookings", sa.Column("held_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("bookings", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("bookings", sa.Column("cancelled_by", sa.String(length=20), nullable=True))
    op.add_column("bookings", sa.Column("cancellation_reason", sa.Text(), nullable=True))

    # Existing holds get a fresh TTL so the new CHECK can be applied.
    op.execute(
        "UPDATE bookings SET held_until = now() + interval '15 minutes' WHERE status = 'held'"
    )
    op.execute(
        "UPDATE bookings SET cancelled_at = updated_at, cancelled_by = 'business' "
        "WHERE status = 'cancelled'"
    )

    op.drop_constraint("ck_bookings_status", "bookings", type_="check")
    op.create_check_constraint("ck_bookings_status", "bookings", _NEW_STATUSES)
    op.create_check_constraint(
        "ck_bookings_held_until", "bookings", "status <> 'held' OR held_until IS NOT NULL"
    )
    op.create_check_constraint(
        "ck_bookings_cancelled_by",
        "bookings",
        "cancelled_by IS NULL OR cancelled_by IN ('customer','business','system')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_bookings_cancelled_by", "bookings", type_="check")
    op.drop_constraint("ck_bookings_held_until", "bookings", type_="check")

    # Map the new statuses onto the old vocabulary before narrowing the CHECK.
    op.execute("UPDATE bookings SET status = 'cancelled' WHERE status IN ('expired','no_show')")
    op.drop_constraint("ck_bookings_status", "bookings", type_="check")
    op.create_check_constraint("ck_bookings_status", "bookings", _OLD_STATUSES)

    op.drop_column("bookings", "cancellation_reason")
    op.drop_column("bookings", "cancelled_by")
    op.drop_column("bookings", "cancelled_at")
    op.drop_column("bookings", "held_until")

    op.drop_constraint("ck_organizations_min_lead", "organizations", type_="check")
    op.drop_constraint("ck_organizations_slot_step", "organizations", type_="check")
    op.drop_column("organizations", "min_lead_minutes")
    op.drop_column("organizations", "slot_step_minutes")
