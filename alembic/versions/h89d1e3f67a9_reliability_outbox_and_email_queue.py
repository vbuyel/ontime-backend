"""reliability: outbox delivery bookkeeping and the e-mail queue

Phase 3, steps 3.1 / 3.3 / 3.4.

* ``domain_outbox``: ``attempts`` / ``last_error`` / ``next_attempt_at`` / ``dead_at``
  (relay back-off + dead-letter) and partial indexes for the relay scan and the
  retention sweep;
* ``notifications``: becomes the e-mail queue (``channel='email'``, ``queued ->
  sent | failed``) — recipient / template / payload / retry columns, a unique
  ``dedupe_key`` for idempotent enqueueing, ``organization_id`` / ``booking_id``
  nullable (welcome and password-reset mails belong to no booking).

Revision ID: h89d1e3f67a9
Revises: g78c0d2e56f8
Create Date: 2026-10-03 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "h89d1e3f67a9"
down_revision: str | None = "g78c0d2e56f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- domain_outbox -------------------------------------------------
    op.add_column(
        "domain_outbox",
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("domain_outbox", sa.Column("last_error", sa.Text(), nullable=True))
    op.add_column(
        "domain_outbox",
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column("domain_outbox", sa.Column("dead_at", sa.DateTime(timezone=True), nullable=True))

    # Events written before the relay existed were handled in-process: do not replay them.
    op.execute("UPDATE domain_outbox SET published_at = now() WHERE published_at IS NULL")

    op.drop_index("ix_outbox_pending", table_name="domain_outbox")
    op.create_index(
        "ix_outbox_pending",
        "domain_outbox",
        ["next_attempt_at", "occurred_at"],
        postgresql_where=sa.text("published_at IS NULL AND dead_at IS NULL"),
    )
    op.create_index(
        "ix_outbox_published",
        "domain_outbox",
        ["published_at"],
        postgresql_where=sa.text("published_at IS NOT NULL"),
    )

    # --- notifications -------------------------------------------------
    op.alter_column("notifications", "organization_id", nullable=True)
    op.alter_column("notifications", "booking_id", nullable=True)
    op.add_column("notifications", sa.Column("recipient", sa.String(length=320), nullable=True))
    op.add_column("notifications", sa.Column("template", sa.String(length=60), nullable=True))
    op.add_column(
        "notifications", sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("notifications", sa.Column("dedupe_key", sa.String(length=255), nullable=True))
    op.add_column(
        "notifications",
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "notifications",
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column("notifications", sa.Column("last_error", sa.Text(), nullable=True))
    op.add_column("notifications", sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True))

    # Existing rows are the in-app log: recorded, not waiting for delivery.
    op.execute("UPDATE notifications SET status = 'sent', sent_at = created_at")

    op.create_check_constraint(
        "ck_notifications_channel", "notifications", "channel IN ('internal','email')"
    )
    op.create_check_constraint(
        "ck_notifications_status", "notifications", "status IN ('queued','sent','failed')"
    )
    op.create_index("uq_notifications_dedupe_key", "notifications", ["dedupe_key"], unique=True)
    op.create_index(
        "ix_notifications_email_queue",
        "notifications",
        ["next_attempt_at"],
        postgresql_where=sa.text("channel = 'email' AND status = 'queued'"),
    )


def downgrade() -> None:
    op.drop_index("ix_notifications_email_queue", table_name="notifications")
    op.drop_index("uq_notifications_dedupe_key", table_name="notifications")
    op.drop_constraint("ck_notifications_status", "notifications", type_="check")
    op.drop_constraint("ck_notifications_channel", "notifications", type_="check")

    # The old schema only knows booking-bound in-app rows.
    op.execute(
        "DELETE FROM notifications "
        "WHERE channel <> 'internal' OR booking_id IS NULL OR organization_id IS NULL"
    )
    op.execute("UPDATE notifications SET status = 'queued'")

    op.drop_column("notifications", "sent_at")
    op.drop_column("notifications", "last_error")
    op.drop_column("notifications", "next_attempt_at")
    op.drop_column("notifications", "attempts")
    op.drop_column("notifications", "dedupe_key")
    op.drop_column("notifications", "payload")
    op.drop_column("notifications", "template")
    op.drop_column("notifications", "recipient")
    op.alter_column("notifications", "booking_id", nullable=False)
    op.alter_column("notifications", "organization_id", nullable=False)

    op.drop_index("ix_outbox_published", table_name="domain_outbox")
    op.drop_index("ix_outbox_pending", table_name="domain_outbox")
    op.create_index("ix_outbox_pending", "domain_outbox", ["published_at", "occurred_at"])
    op.drop_column("domain_outbox", "dead_at")
    op.drop_column("domain_outbox", "next_attempt_at")
    op.drop_column("domain_outbox", "last_error")
    op.drop_column("domain_outbox", "attempts")
