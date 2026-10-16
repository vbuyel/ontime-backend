"""AI generations: what to take from each reference photo, and what the request is about.

Revision ID: u12b4c6d8f03
Revises: t01a3b5c79e1
Create Date: 2026-10-15 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "u12b4c6d8f03"
down_revision: str | None = "t01a3b5c79e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE ai_generations ADD COLUMN reference_takes jsonb NOT NULL DEFAULT '[]'")
    op.execute("ALTER TABLE ai_generations ADD COLUMN elements varchar(32)[] NOT NULL DEFAULT '{}'")


def downgrade() -> None:
    op.execute("ALTER TABLE ai_generations DROP COLUMN elements")
    op.execute("ALTER TABLE ai_generations DROP COLUMN reference_takes")
