"""merge demo and dev heads

Revision ID: 19088e0d5a24
Revises: 5d1c7e9a3b42, 6d85b1b8c2f0
Create Date: 2026-12-16 19:40:25.302806

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "19088e0d5a24"
down_revision: str | Sequence[str] | None = ("5d1c7e9a3b42", "6d85b1b8c2f0")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
