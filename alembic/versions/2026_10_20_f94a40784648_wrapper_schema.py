"""wrapper schema: drop the native booking engine, add credentials, calendars and workflows

Revision ID: f94a40784648
Revises: 66518eb665c9
Create Date: 2026-10-20 16:41:40.127939

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f94a40784648"
down_revision: str | Sequence[str] | None = "66518eb665c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # waitlist entries point at local services and staff, which no longer exist
    op.execute("DELETE FROM waitlist_entries")
    op.drop_constraint(op.f("fk_waitlist_entries_service_id_services"), "waitlist_entries", type_="foreignkey")
    op.drop_constraint(op.f("fk_waitlist_entries_staff_id_staff"), "waitlist_entries", type_="foreignkey")
    op.drop_column("waitlist_entries", "staff_id")
    op.drop_column("waitlist_entries", "service_id")
    op.add_column("waitlist_entries", sa.Column("external_service_id", sa.Text(), nullable=False))
    op.add_column("waitlist_entries", sa.Column("external_staff_id", sa.Text(), nullable=True))

    for table in (
        "bookings",
        "staff_services",
        "work_intervals",
        "schedule_exceptions",
        "staff",
        "services",
        "invoice_lines",
        "invoices",
    ):
        op.drop_table(table)
    op.execute("DROP TYPE booking_status")
    op.execute("DROP EXTENSION IF EXISTS btree_gist")

    for column in (
        "address",
        "lat",
        "lon",
        "min_lead_minutes",
        "ai_tariff_code",
        "google_refresh_token",
        "google_calendar_id",
    ):
        op.drop_column("organizations", column)
    op.drop_table("tariffs")
    op.alter_column("organizations", "telegram_chat_id", new_column_name="owner_telegram_chat_id")
    op.add_column(
        "organizations", sa.Column("daily_broadcast_limit", sa.Integer(), server_default=sa.text("300"), nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_organizations_daily_broadcast_limit_non_negative"), "organizations", "daily_broadcast_limit >= 0"
    )

    op.drop_constraint(op.f("ck_clients_phone_format"), "clients", type_="check")
    op.create_check_constraint(op.f("ck_clients_phone_format"), "clients", r"phone ~ '^\+[0-9]{11,15}$'")
    op.add_column("clients", sa.Column("marketing_consent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("clients", sa.Column("unsubscribed_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "credentials",
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("secret", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.CheckConstraint(
            "kind IN ('yclients', 'telegram_bot', 'google', 'smtp')", name=op.f("ck_credentials_kind_known")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_credentials_organization_id_organizations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credentials")),
        sa.UniqueConstraint("kind", "external_id", name=op.f("uq_credentials_kind")),
        sa.UniqueConstraint("organization_id", "kind", name=op.f("uq_credentials_organization_id")),
    )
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
    op.create_table(
        "workflows",
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("template_key", sa.Text(), nullable=True),
        sa.Column("published_version_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], name=op.f("fk_workflows_organization_id_organizations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflows")),
        sa.UniqueConstraint("organization_id", "template_key", name=op.f("uq_workflows_organization_id")),
    )
    op.create_table(
        "calendar_blocks",
        sa.Column("staff_calendar_id", sa.BigInteger(), nullable=False),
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
    op.create_table(
        "record_events",
        sa.Column("staff_calendar_id", sa.BigInteger(), nullable=False),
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
        sa.Column("staff_calendar_id", sa.BigInteger(), nullable=False),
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
        "workflow_versions",
        sa.Column("workflow_id", sa.BigInteger(), nullable=False),
        sa.Column("trigger_key", sa.Text(), nullable=False),
        sa.Column(
            "trigger_params", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.Column("steps", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflows.id"],
            name=op.f("fk_workflow_versions_workflow_id_workflows"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_versions")),
        sa.UniqueConstraint("id", "workflow_id", name=op.f("uq_workflow_versions_id")),
    )
    op.create_foreign_key(
        op.f("fk_workflows_published_version_id_workflow_versions"),
        "workflows",
        "workflow_versions",
        ["published_version_id", "id"],
        ["id", "workflow_id"],
        deferrable=True,
        initially="DEFERRED",
    )
    op.create_table(
        "workflow_runs",
        sa.Column("workflow_version_id", sa.BigInteger(), nullable=False),
        sa.Column("trigger_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("dedupe_key", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("next_step", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("resume_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.CheckConstraint(
            "(status = 'waiting') = (resume_at IS NOT NULL)", name=op.f("ck_workflow_runs_waiting_has_resume_at")
        ),
        sa.CheckConstraint(
            "status IN ('waiting', 'running', 'success', 'failed', 'skipped')",
            name=op.f("ck_workflow_runs_status_known"),
        ),
        sa.CheckConstraint("next_step >= 0", name=op.f("ck_workflow_runs_next_step_non_negative")),
        sa.ForeignKeyConstraint(
            ["workflow_version_id"],
            ["workflow_versions.id"],
            name=op.f("fk_workflow_runs_workflow_version_id_workflow_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_runs")),
        sa.UniqueConstraint("workflow_version_id", "dedupe_key", name=op.f("uq_workflow_runs_workflow_version_id")),
    )
    op.create_index(
        "ix_workflow_runs_record_id",
        "workflow_runs",
        [sa.literal_column("(trigger_data->>'record_id')")],
        unique=False,
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.create_index(
        op.f("ix_workflow_runs_resume_at"),
        "workflow_runs",
        ["resume_at"],
        unique=False,
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.create_table(
        "workflow_run_steps",
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("step_path", sa.Text(), nullable=False),
        sa.Column("attempt", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("output", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('success', 'failed', 'skipped')", name=op.f("ck_workflow_run_steps_status_known")
        ),
        sa.CheckConstraint("attempt >= 1", name=op.f("ck_workflow_run_steps_attempt_positive")),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["workflow_runs.id"],
            name=op.f("fk_workflow_run_steps_run_id_workflow_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", "step_path", "attempt", name=op.f("pk_workflow_run_steps")),
    )


def downgrade() -> None:
    raise NotImplementedError("The native booking engine data is gone; restore from a backup instead")
