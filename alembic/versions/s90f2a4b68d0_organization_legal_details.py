"""Organization legal details: legal form, UNP, legal address, registration date.

``legal_form`` is ``individual`` (ИП) or ``legal_entity`` (юридическое лицо).

Required at business registration; nullable in the table because organizations
registered earlier have none.

Revision ID: s90f2a4b68d0
Revises: r89e1f3a57c9
Create Date: 2026-10-14 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "s90f2a4b68d0"
down_revision: str | None = "r89e1f3a57c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE organizations
            ADD COLUMN legal_form varchar(20),
            ADD COLUMN unp varchar(9),
            ADD COLUMN legal_address jsonb,
            ADD COLUMN registration_date date,
            ADD CONSTRAINT ck_organizations_legal_form
                CHECK (legal_form IN ('individual', 'legal_entity'))
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE organizations
            DROP COLUMN registration_date,
            DROP COLUMN legal_address,
            DROP COLUMN unp,
            DROP COLUMN legal_form
        """
    )
