"""record confirmation: a new record waits for the owner

Revision ID: c4e8a1f2b9d3
Revises: 7b137dbdbebe
Create Date: 2026-10-25 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4e8a1f2b9d3"
down_revision: str | Sequence[str] | None = "7b137dbdbebe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("records", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE records SET confirmed_at = created_at")  # records made before confirmation existed stand


def downgrade() -> None:
    op.drop_column("records", "confirmed_at")
