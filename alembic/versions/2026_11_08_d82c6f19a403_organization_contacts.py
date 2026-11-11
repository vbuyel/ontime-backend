"""organization address and phone

Revision ID: d82c6f19a403
Revises: c4e8a1f2b9d3
Create Date: 2026-11-08 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d82c6f19a403"
down_revision: str | Sequence[str] | None = "c4e8a1f2b9d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing organizations have no contact data; new signups require it through the API.
    op.add_column("organizations", sa.Column("address", sa.Text(), nullable=True))
    op.add_column("organizations", sa.Column("phone", sa.Text(), nullable=True))
    op.create_check_constraint(op.f("ck_organizations_address_not_blank"), "organizations", "address ~ '[^[:space:]]'")
    op.create_check_constraint(op.f("ck_organizations_phone_format"), "organizations", r"phone ~ '^\+375[0-9]{9}$'")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_organizations_phone_format"), "organizations", type_="check")
    op.drop_constraint(op.f("ck_organizations_address_not_blank"), "organizations", type_="check")
    op.drop_column("organizations", "phone")
    op.drop_column("organizations", "address")
