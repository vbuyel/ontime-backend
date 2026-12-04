"""Organization locations and cabinet roles.

Revision ID: 5015eb1cf839
Revises: f3a9c2d7e610
"""

import sqlalchemy as sa
from alembic import op

revision = "5015eb1cf839"
down_revision = "f3a9c2d7e610"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("role", sa.Text(), server_default="director", nullable=False))
    op.add_column("users", sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column("users", sa.Column("member_organization_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_users_member_organization_id_organizations"),
        "users",
        "organizations",
        ["member_organization_id"],
        ["id"],
    )
    op.create_index(op.f("ix_users_member_organization_id"), "users", ["member_organization_id"])
    op.create_check_constraint(op.f("ck_users_role_known"), "users", "role IN ('director', 'manager', 'master')")
    op.create_check_constraint(
        op.f("ck_users_role_membership"), "users", "(role = 'director') = (member_organization_id IS NULL)"
    )
    op.create_table(
        "locations",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("address", sa.Text()),
        sa.Column("phone", sa.Text()),
        sa.Column("timezone", sa.Text(), server_default="Europe/Minsk", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.create_index(op.f("ix_locations_organization_id"), "locations", ["organization_id"])
    op.create_table(
        "manager_locations",
        sa.Column("manager_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id"), primary_key=True),
    )
    op.add_column("staff", sa.Column("user_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(op.f("fk_staff_user_id_users"), "staff", "users", ["user_id"], ["id"], ondelete="SET NULL")
    op.create_unique_constraint(op.f("uq_staff_user_id"), "staff", ["user_id"])
    op.create_table(
        "staff_locations",
        sa.Column("staff_id", sa.BigInteger(), sa.ForeignKey("staff.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id"), primary_key=True),
    )
    op.execute("""
        INSERT INTO locations (organization_id, name, address, phone)
        SELECT id, 'Основная точка', address, phone FROM organizations
    """)
    op.execute("""
        INSERT INTO staff_locations (staff_id, location_id)
        SELECT staff.id, locations.id FROM staff JOIN locations ON locations.organization_id = staff.organization_id
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM users WHERE member_organization_id IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot remove cabinet membership while member accounts exist';
            END IF;
        END $$
    """)
    op.drop_table("staff_locations")
    op.drop_constraint(op.f("uq_staff_user_id"), "staff", type_="unique")
    op.drop_constraint(op.f("fk_staff_user_id_users"), "staff", type_="foreignkey")
    op.drop_column("staff", "user_id")
    op.drop_table("manager_locations")
    op.drop_index(op.f("ix_locations_organization_id"), "locations")
    op.drop_table("locations")
    op.drop_constraint(op.f("ck_users_role_known"), "users", type_="check")
    op.drop_constraint(op.f("ck_users_role_membership"), "users", type_="check")
    op.drop_index(op.f("ix_users_member_organization_id"), "users")
    op.drop_constraint(op.f("fk_users_member_organization_id_organizations"), "users", type_="foreignkey")
    op.drop_column("users", "member_organization_id")
    op.drop_column("users", "is_active")
    op.drop_column("users", "role")
