"""A catalogue service belongs to one master.

Revision ID: n45a7b9c13e5
Revises: m34f6a8b02d4
Create Date: 2026-10-05 11:10:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "n45a7b9c13e5"
down_revision: str | None = "m34f6a8b02d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM personnel_services AS extra
        USING personnel_services AS kept
        WHERE extra.service_id = kept.service_id
          AND extra.personnel_id > kept.personnel_id
        """
    )
    op.create_index(
        "uq_personnel_services_one_master",
        "personnel_services",
        ["service_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_personnel_services_one_master", table_name="personnel_services")
