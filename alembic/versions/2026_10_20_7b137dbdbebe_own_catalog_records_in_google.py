"""own catalog and records: no booking platform, records shown in Google Calendar

Revision ID: 7b137dbdbebe
Revises: f94a40784648
Create Date: 2026-10-20 22:01:17.949012

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "7b137dbdbebe"
down_revision: str | Sequence[str] | None = "f94a40784648"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    # everything below pointed at YCLIENTS ids; masters get new calendars when they are added again
    op.execute("DELETE FROM credentials WHERE kind = 'yclients'")
    op.drop_constraint(op.f("ck_credentials_kind_known"), "credentials", type_="check")
    op.create_check_constraint(
        op.f("ck_credentials_kind_known"), "credentials", "kind IN ('telegram_bot', 'google', 'smtp')"
    )
    op.drop_table("calendar_blocks")
    op.drop_table("schedule_snapshots")
    op.drop_table("record_events")
    op.drop_table("staff_calendars")
    op.execute("DELETE FROM waitlist_entries")
    op.drop_column("waitlist_entries", "external_staff_id")
    op.drop_column("waitlist_entries", "external_service_id")

    op.create_table(
        "services",
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("duration_min", sa.Integer(), nullable=False),
        sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.CheckConstraint("duration_min > 0 AND duration_min % 5 = 0", name=op.f("ck_services_duration_step")),
        sa.CheckConstraint("price >= 0", name=op.f("ck_services_price_non_negative")),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_services_organization_id_organizations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_services")),
    )
    op.create_table(
        "staff",
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_staff_organization_id_organizations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_staff")),
    )
    op.create_table(
        "staff_services",
        sa.Column("staff_id", sa.BigInteger(), nullable=False),
        sa.Column("service_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["service_id"], ["services.id"], name=op.f("fk_staff_services_service_id_services"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["staff_id"], ["staff.id"], name=op.f("fk_staff_services_staff_id_staff"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("staff_id", "service_id", name=op.f("pk_staff_services")),
    )
    op.create_table(
        "staff_calendars",
        sa.Column("staff_id", sa.BigInteger(), nullable=False),
        sa.Column("google_calendar_id", sa.Text(), nullable=False),
        sa.Column("hours_calendar_id", sa.Text(), nullable=False),
        sa.Column("sync_token", sa.Text(), nullable=True),
        sa.Column("watch_channel_id", sa.Text(), nullable=True),
        sa.Column("watch_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["staff_id"], ["staff.id"], name=op.f("fk_staff_calendars_staff_id_staff"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("staff_id", name=op.f("pk_staff_calendars")),
        sa.UniqueConstraint("google_calendar_id", name=op.f("uq_staff_calendars_google_calendar_id")),
        sa.UniqueConstraint("hours_calendar_id", name=op.f("uq_staff_calendars_hours_calendar_id")),
    )
    op.create_table(
        "records",
        sa.Column("staff_id", sa.BigInteger(), nullable=False),
        sa.Column("service_id", sa.BigInteger(), nullable=False),
        sa.Column("client_id", sa.BigInteger(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        postgresql.ExcludeConstraint(
            (sa.column("staff_id"), "="),
            (sa.text("tstzrange(starts_at, ends_at)"), "&&"),
            using="gist",
            name="ex_records_staff_overlap",
        ),
        sa.CheckConstraint("starts_at < ends_at", name=op.f("ck_records_time_order")),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], name=op.f("fk_records_client_id_clients")),
        sa.ForeignKeyConstraint(["service_id"], ["services.id"], name=op.f("fk_records_service_id_services")),
        sa.ForeignKeyConstraint(["staff_id"], ["staff.id"], name=op.f("fk_records_staff_id_staff")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_records")),
    )
    op.add_column("waitlist_entries", sa.Column("service_id", sa.BigInteger(), nullable=False))
    op.add_column("waitlist_entries", sa.Column("staff_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_waitlist_entries_service_id_services"),
        "waitlist_entries",
        "services",
        ["service_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        op.f("fk_waitlist_entries_staff_id_staff"),
        "waitlist_entries",
        "staff",
        ["staff_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.execute("DELETE FROM waitlist_entries")
    op.drop_column("waitlist_entries", "staff_id")
    op.drop_column("waitlist_entries", "service_id")
    op.add_column("waitlist_entries", sa.Column("external_service_id", sa.Text(), nullable=False))
    op.add_column("waitlist_entries", sa.Column("external_staff_id", sa.Text(), nullable=True))
    for table in ("records", "staff_calendars", "staff_services", "staff", "services"):
        op.drop_table(table)
    op.execute("DROP EXTENSION IF EXISTS btree_gist")
    op.create_table(
        "staff_calendars",
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("external_staff_id", sa.Text(), nullable=False),
        sa.Column("google_calendar_id", sa.Text(), nullable=False),
        sa.Column("sync_token", sa.Text(), nullable=True),
        sa.Column("watch_channel_id", sa.Text(), nullable=True),
        sa.Column("watch_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_staff_calendars_organization_id_organizations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_staff_calendars")),
        sa.UniqueConstraint("google_calendar_id", name=op.f("uq_staff_calendars_google_calendar_id")),
        sa.UniqueConstraint("organization_id", "external_staff_id", name=op.f("uq_staff_calendars_organization_id")),
    )
    calendar_id = sa.Column("staff_calendar_id", sa.BigInteger(), nullable=False)
    op.create_table(
        "record_events",
        calendar_id.copy(),
        sa.Column("external_record_id", sa.Text(), nullable=False),
        sa.Column("google_event_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["staff_calendar_id"],
            ["staff_calendars.id"],
            name=op.f("fk_record_events_staff_calendar_id_staff_calendars"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("staff_calendar_id", "external_record_id", name=op.f("pk_record_events")),
    )
    op.create_table(
        "schedule_snapshots",
        calendar_id.copy(),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("slots", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["staff_calendar_id"],
            ["staff_calendars.id"],
            name=op.f("fk_schedule_snapshots_staff_calendar_id_staff_calendars"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("staff_calendar_id", "date", name=op.f("pk_schedule_snapshots")),
    )
    op.create_table(
        "calendar_blocks",
        calendar_id.copy(),
        sa.Column("google_event_id", sa.Text(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("starts_at < ends_at", name=op.f("ck_calendar_blocks_time_order")),
        sa.ForeignKeyConstraint(
            ["staff_calendar_id"],
            ["staff_calendars.id"],
            name=op.f("fk_calendar_blocks_staff_calendar_id_staff_calendars"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("staff_calendar_id", "google_event_id", name=op.f("pk_calendar_blocks")),
    )
    op.drop_constraint(op.f("ck_credentials_kind_known"), "credentials", type_="check")
    op.create_check_constraint(
        op.f("ck_credentials_kind_known"), "credentials", "kind IN ('yclients', 'telegram_bot', 'google', 'smtp')"
    )
