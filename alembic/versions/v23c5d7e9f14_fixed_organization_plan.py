"""Organization subscription becomes a fixed plan: a number of masters and services.

Existing subscriptions keep what they are billed for today (the live counts).

Revision ID: v23c5d7e9f14
Revises: u12b4c6d8f03
Create Date: 2026-10-16 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "v23c5d7e9f14"
down_revision: str | None = "u12b4c6d8f03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE subscriptions ADD COLUMN plan_personnel integer")
    op.execute("ALTER TABLE subscriptions ADD COLUMN plan_services integer")
    op.execute("ALTER TABLE subscriptions ADD COLUMN plan_changed_at timestamptz")
    op.execute(
        "ALTER TABLE subscriptions ADD CONSTRAINT ck_subscriptions_plan "
        "CHECK (plan_personnel >= 0 AND plan_services >= 0)"
    )
    op.execute(
        """
        UPDATE subscriptions s SET
          plan_personnel = (SELECT count(*) FROM personnel p
                            WHERE p.organization_id = s.organization_id AND p.deleted_at IS NULL),
          plan_services = (SELECT count(*) FROM services c
                           WHERE c.organization_id = s.organization_id AND c.deleted_at IS NULL)
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE subscriptions DROP CONSTRAINT ck_subscriptions_plan")
    op.execute("ALTER TABLE subscriptions DROP COLUMN plan_changed_at")
    op.execute("ALTER TABLE subscriptions DROP COLUMN plan_services")
    op.execute("ALTER TABLE subscriptions DROP COLUMN plan_personnel")
