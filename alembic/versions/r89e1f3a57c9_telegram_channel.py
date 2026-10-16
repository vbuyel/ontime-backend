"""Telegram account binding, link tokens, update dedupe; preferences keyed by user.

* ``telegram_bindings`` — one Telegram chat per user, and one user per chat.
* ``telegram_link_tokens`` — one-time deep-link tokens (``/start <token>``).
* ``telegram_updates`` — Telegram redelivers an update until it gets a 2xx; the
  ``update_id`` makes intake idempotent.
* ``notification_preferences`` moves from ``customer_id`` to ``user_id`` so that
  admins and masters can opt in or out too. Rows of customers without an account
  are dropped: nobody could ever have set them (the endpoint needs a sign-in).

Revision ID: r89e1f3a57c9
Revises: q78d0e2f46b8
Create Date: 2026-10-12 13:30:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "r89e1f3a57c9"
down_revision: str | None = "q78d0e2f46b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE telegram_bindings (
            user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            chat_id bigint NOT NULL,
            linked_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_telegram_bindings_chat UNIQUE (chat_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE telegram_link_tokens (
            token varchar(80) PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at timestamptz NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_telegram_link_tokens_user ON telegram_link_tokens (user_id)")
    op.execute(
        """
        CREATE TABLE telegram_updates (
            update_id bigint PRIMARY KEY,
            received_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    op.execute("ALTER TABLE notification_preferences ADD COLUMN user_id uuid")
    op.execute(
        """
        UPDATE notification_preferences np SET user_id = u.id
        FROM users u WHERE u.customer_id = np.customer_id
        """
    )
    op.execute("DELETE FROM notification_preferences WHERE user_id IS NULL")
    # Dropping a column that is part of the primary key drops the constraint with it.
    op.execute("ALTER TABLE notification_preferences DROP COLUMN customer_id")
    op.execute(
        """
        ALTER TABLE notification_preferences
            ALTER COLUMN user_id SET NOT NULL,
            ADD PRIMARY KEY (user_id),
            ADD CONSTRAINT fk_notification_preferences_user
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            ADD COLUMN telegram_enabled boolean NOT NULL DEFAULT true
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM notification_preferences")
    op.execute("ALTER TABLE notification_preferences DROP COLUMN telegram_enabled")
    op.execute("ALTER TABLE notification_preferences DROP COLUMN user_id")
    op.execute(
        """
        ALTER TABLE notification_preferences
            ADD COLUMN customer_id uuid NOT NULL
                REFERENCES customer_profiles(id) ON DELETE CASCADE,
            ADD PRIMARY KEY (customer_id)
        """
    )
    op.execute("DROP TABLE telegram_updates")
    op.execute("DROP TABLE telegram_link_tokens")
    op.execute("DROP TABLE telegram_bindings")
