"""Session cut-off for access tokens; per-business visibility of a client's e-mail.

* ``users.sessions_valid_after`` — access tokens issued before it are rejected
  (logout everywhere, password / e-mail change and reset take effect at once).
* ``organization_customers.contact_visible`` — false when a business linked an
  existing profile by phone + name only; existing links stay visible.

Revision ID: o56b8c0d24f6
Revises: n45a7b9c13e5
Create Date: 2026-10-12 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "o56b8c0d24f6"
down_revision: str | None = "n45a7b9c13e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("sessions_valid_after", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "organization_customers",
        sa.Column("contact_visible", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )


def downgrade() -> None:
    op.drop_column("organization_customers", "contact_visible")
    op.drop_column("users", "sessions_valid_after")
