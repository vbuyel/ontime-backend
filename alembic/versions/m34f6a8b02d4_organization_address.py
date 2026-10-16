"""Organization street address.

Revision ID: m34f6a8b02d4
Revises: l23e5f7a91c3
Create Date: 2026-10-05 10:50:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "m34f6a8b02d4"
down_revision: str | None = "l23e5f7a91c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("organizations", sa.Column("address", postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column("organizations", "address")
