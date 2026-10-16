"""link users to customers and personnel; drop dead tables

Phase 1, step 1.3.

* ``users.organization_id`` becomes nullable (marketplace customers have none);
* ``users.customer_id`` / ``users.personnel_id`` link accounts to their domain
  profile (needed for "my bookings");
* CHECK constraints keep the role <-> link invariants;
* restores ``audit_log.actor_user_id -> users.id`` (lost when the legacy
  ``users`` table was dropped with CASCADE);
* drops the unused ``sessions``, ``sms_challenges`` and ``sms_outbox`` tables;
* lower-cases stored e-mails (e-mail is case-insensitive, see step 1.7).

Legacy ``staff``/``customer`` accounts cannot be linked to a master/profile
automatically, so they are removed (they were created through the unauthenticated
``/auth/register`` and must re-onboard via invitation / customer registration).
``admin`` accounts are preserved.

Revision ID: d45f7a9b23c5
Revises: c34e6f8a91b2
Create Date: 2026-10-03 11:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d45f7a9b23c5"
down_revision: str | None = "c34e6f8a91b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. columns
    op.alter_column("users", "organization_id", existing_type=sa.UUID(), nullable=True)
    op.add_column("users", sa.Column("customer_id", sa.UUID(), nullable=True))
    op.add_column("users", sa.Column("personnel_id", sa.UUID(), nullable=True))

    # 2. data fix-ups before constraints are enforced
    op.execute("DELETE FROM users WHERE role IN ('staff', 'customer')")
    op.execute("UPDATE users SET email = lower(email)")
    op.execute(
        "UPDATE audit_log SET actor_user_id = NULL "
        "WHERE actor_user_id IS NOT NULL "
        "AND actor_user_id NOT IN (SELECT id FROM users)"
    )

    # 3. keys and invariants
    op.create_foreign_key(
        "fk_users_customer_id",
        "users",
        "customer_profiles",
        ["customer_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_users_personnel_id",
        "users",
        "personnel",
        ["personnel_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint("uq_users_customer_id", "users", ["customer_id"])
    op.create_unique_constraint("uq_users_personnel_id", "users", ["personnel_id"])
    op.create_check_constraint(
        "ck_users_org_required", "users", "role = 'customer' OR organization_id IS NOT NULL"
    )
    op.create_check_constraint(
        "ck_users_customer_link", "users", "role <> 'customer' OR customer_id IS NOT NULL"
    )
    op.create_check_constraint(
        "ck_users_staff_link", "users", "role <> 'staff' OR personnel_id IS NOT NULL"
    )
    op.create_foreign_key(
        "fk_audit_log_actor_user_id",
        "audit_log",
        "users",
        ["actor_user_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # 4. dead tables
    op.drop_index("ix_sessions_user_expires", table_name="sessions")
    op.drop_table("sessions")
    op.drop_index("ix_sms_outbox_org_created", table_name="sms_outbox")
    op.drop_table("sms_outbox")
    op.drop_index("ix_sms_challenges_phone_created", table_name="sms_challenges")
    op.drop_table("sms_challenges")


def downgrade() -> None:
    op.create_table(
        "sms_challenges",
        sa.Column("phone", sa.String(length=32), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_sms_challenges_phone_created",
        "sms_challenges",
        ["phone", "created_at"],
        unique=False,
    )
    op.create_table(
        "sms_outbox",
        sa.Column("organization_id", sa.UUID(), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_sms_outbox_org_created",
        "sms_outbox",
        ["organization_id", "sent_at"],
        unique=False,
    )
    op.create_table(
        "sessions",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        # No FK to users: the CASCADE drop in revision b23d5e7f12a4 removed it, and
        # restoring it would make that revision's downgrade (DROP TABLE users) fail.
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(
        "ix_sessions_user_expires", "sessions", ["user_id", "expires_at"], unique=False
    )

    op.drop_constraint("fk_audit_log_actor_user_id", "audit_log", type_="foreignkey")
    op.drop_constraint("ck_users_staff_link", "users", type_="check")
    op.drop_constraint("ck_users_customer_link", "users", type_="check")
    op.drop_constraint("ck_users_org_required", "users", type_="check")
    op.drop_constraint("uq_users_personnel_id", "users", type_="unique")
    op.drop_constraint("uq_users_customer_id", "users", type_="unique")
    op.drop_constraint("fk_users_personnel_id", "users", type_="foreignkey")
    op.drop_constraint("fk_users_customer_id", "users", type_="foreignkey")

    # Customers have no organization: they cannot exist in the old schema.
    op.execute("DELETE FROM users WHERE organization_id IS NULL")
    op.drop_column("users", "personnel_id")
    op.drop_column("users", "customer_id")
    op.alter_column("users", "organization_id", existing_type=sa.UUID(), nullable=False)
