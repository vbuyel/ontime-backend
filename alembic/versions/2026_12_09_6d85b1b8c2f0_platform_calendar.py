"""platform calendar

Revision ID: 6d85b1b8c2f0
Revises: 1b5b69a838d9
Create Date: 2026-12-09 18:36:56.697793

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "6d85b1b8c2f0"
down_revision = "1b5b69a838d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "user_google_credentials",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("secret", sa.LargeBinary(), nullable=False),
        sa.Column("calendar_id", sa.Text(), server_default="primary", nullable=False),
        sa.Column("sync_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_token", sa.Text(), nullable=True),
        sa.Column("watch_channel_id", sa.Text(), nullable=True),
        sa.Column("watch_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("watch_resource_id", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_google_credentials_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_user_google_credentials")),
        sa.UniqueConstraint("watch_channel_id", name=op.f("uq_user_google_credentials_watch_channel_id")),
    )
    op.create_table(
        "external_busy_slots",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("google_event_id", sa.Text(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.CheckConstraint("starts_at < ends_at", name=op.f("ck_external_busy_slots_time_order")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_google_credentials.user_id"],
            name=op.f("fk_external_busy_slots_user_id_user_google_credentials"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_external_busy_slots")),
        sa.UniqueConstraint("user_id", "google_event_id", name=op.f("uq_external_busy_slots_user_id")),
    )
    op.create_table(
        "user_google_exports",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("google_event_id", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user_google_credentials.user_id"],
            name=op.f("fk_user_google_exports_user_id_user_google_credentials"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "source_id", name=op.f("pk_user_google_exports")),
        sa.UniqueConstraint("google_event_id", name=op.f("uq_user_google_exports_google_event_id")),
    )
    op.create_table(
        "calendar_events",
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.CheckConstraint("starts_at < ends_at", name=op.f("ck_calendar_events_time_order")),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], name=op.f("fk_calendar_events_author_id_users")),
        sa.ForeignKeyConstraint(
            ["location_id"], ["locations.id"], name=op.f("fk_calendar_events_location_id_locations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calendar_events")),
    )
    op.create_index(op.f("ix_calendar_events_author_id"), "calendar_events", ["author_id"], unique=False)
    op.create_index(op.f("ix_calendar_events_location_id"), "calendar_events", ["location_id"], unique=False)
    op.create_table(
        "calendar_shifts",
        sa.Column("staff_id", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        postgresql.ExcludeConstraint(
            (sa.column("staff_id"), "="),
            (sa.text("tstzrange(starts_at, ends_at)"), "&&"),
            where=sa.text("kind = 'shift'"),
            using="gist",
            name="ex_calendar_shifts_staff_overlap",
        ),
        sa.CheckConstraint("kind IN ('shift', 'block')", name=op.f("ck_calendar_shifts_kind_known")),
        sa.CheckConstraint("starts_at < ends_at", name=op.f("ck_calendar_shifts_time_order")),
        sa.ForeignKeyConstraint(
            ["location_id"], ["locations.id"], name=op.f("fk_calendar_shifts_location_id_locations")
        ),
        sa.ForeignKeyConstraint(
            ["staff_id"], ["staff.id"], name=op.f("fk_calendar_shifts_staff_id_staff"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calendar_shifts")),
    )
    op.create_index(op.f("ix_calendar_shifts_location_id"), "calendar_shifts", ["location_id"], unique=False)
    op.create_index(op.f("ix_calendar_shifts_staff_id"), "calendar_shifts", ["staff_id"], unique=False)
    op.create_table(
        "calendar_event_participants",
        sa.Column("event_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["calendar_events.id"],
            name=op.f("fk_calendar_event_participants_event_id_calendar_events"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_calendar_event_participants_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("event_id", "user_id", name=op.f("pk_calendar_event_participants")),
    )
    op.add_column(
        "records", sa.Column("platform_managed", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.add_column("records", sa.Column("conflict_ack", sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("records", "conflict_ack")
    op.drop_column("records", "platform_managed")
    op.drop_table("calendar_event_participants")
    op.drop_index(op.f("ix_calendar_shifts_staff_id"), table_name="calendar_shifts")
    op.drop_index(op.f("ix_calendar_shifts_location_id"), table_name="calendar_shifts")
    op.drop_table("calendar_shifts")
    op.drop_index(op.f("ix_calendar_events_location_id"), table_name="calendar_events")
    op.drop_index(op.f("ix_calendar_events_author_id"), table_name="calendar_events")
    op.drop_table("calendar_events")
    op.drop_table("user_google_exports")
    op.drop_table("external_busy_slots")
    op.drop_table("user_google_credentials")
