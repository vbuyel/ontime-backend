"""Telegram as a notification channel; make the support routing map unambiguous.

* ``notifications.channel`` accepts ``'telegram'`` (queued like e-mail).
* ``telegram_message_map`` is keyed by ``(admin_chat_id, admin_message_id)``: Telegram
  message ids are only unique inside one chat, so a changed or upgraded support group
  used to collide with stale rows and route a reply to the wrong customer.
  Existing rows have no chat id and are dropped; replying to an old thread then
  simply finds no mapping.

Revision ID: q78d0e2f46b8
Revises: p67c9d1e35a7
Create Date: 2026-10-12 13:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "q78d0e2f46b8"
down_revision: str | None = "p67c9d1e35a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_notifications_channel", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_channel",
        "notifications",
        "channel IN ('internal','email','telegram')",
    )
    op.execute(
        """
        CREATE INDEX ix_notifications_telegram_queue ON notifications (next_attempt_at)
        WHERE channel = 'telegram' AND status = 'queued'
        """
    )

    op.execute("DELETE FROM telegram_message_map")
    op.execute("ALTER TABLE telegram_message_map DROP CONSTRAINT telegram_message_map_pkey")
    op.execute("ALTER TABLE telegram_message_map ADD COLUMN admin_chat_id bigint NOT NULL")
    op.execute(
        "ALTER TABLE telegram_message_map ADD PRIMARY KEY (admin_chat_id, admin_message_id)"
    )
    op.execute("CREATE INDEX ix_telegram_message_map_created ON telegram_message_map (created_at)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_telegram_message_map_created")
    op.execute("DELETE FROM telegram_message_map")
    op.execute("ALTER TABLE telegram_message_map DROP CONSTRAINT telegram_message_map_pkey")
    op.execute("ALTER TABLE telegram_message_map DROP COLUMN admin_chat_id")
    op.execute("ALTER TABLE telegram_message_map ADD PRIMARY KEY (admin_message_id)")

    op.execute("DROP INDEX IF EXISTS ix_notifications_telegram_queue")
    op.execute("DELETE FROM notifications WHERE channel = 'telegram'")
    op.drop_constraint("ck_notifications_channel", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_channel", "notifications", "channel IN ('internal','email')"
    )
