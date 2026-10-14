"""AI generations: extra reference photos next to the client's own photo.

Revision ID: t01a3b5c79e1
Revises: s90f2a4b68d0
Create Date: 2026-10-14 15:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t01a3b5c79e1"
down_revision: str | None = "s90f2a4b68d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE ai_generations "
        "ADD COLUMN reference_storage_keys varchar(500)[] NOT NULL DEFAULT '{}'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE ai_generations DROP COLUMN reference_storage_keys")
