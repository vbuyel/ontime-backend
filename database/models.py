"""
SQLAlchemy 2.0 declarative ORM models.

Each class maps 1-to-1 to an existing PostgreSQL table.
Domain (Pydantic) models live in each service module; these Row classes
are strictly a persistence concern and never leave the database package.

Naming convention: <Entity>Row to distinguish ORM models from Pydantic domain models.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------------------
# Organizations
# ---------------------------------------------------------------------------


class OrganizationRow(Base):
    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    timezone: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


# ---------------------------------------------------------------------------
# Services (Catalog)
# ---------------------------------------------------------------------------


class ServiceRow(Base):
    __tablename__ = "services"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_services_org_id"),
        CheckConstraint("cost >= 0", name="ck_services_cost"),
        CheckConstraint("duration_minutes > 0", name="ck_services_duration"),
        Index("ix_services_organization_active", "organization_id", "active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


# ---------------------------------------------------------------------------
# Personnel
# ---------------------------------------------------------------------------


class PersonnelRow(Base):
    __tablename__ = "personnel"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_personnel_org_id"),
        Index("ix_personnel_organization", "organization_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    bio: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class PersonnelServiceRow(Base):
    """Junction table: M:N between personnel and services (same org)."""

    __tablename__ = "personnel_services"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "personnel_id"],
            ["personnel.organization_id", "personnel.id"],
            ondelete="CASCADE",
            name="personnel_services_organization_id_personnel_id_fkey",
        ),
        ForeignKeyConstraint(
            ["organization_id", "service_id"],
            ["services.organization_id", "services.id"],
            ondelete="CASCADE",
            name="personnel_services_organization_id_service_id_fkey",
        ),
        Index("ix_personnel_services_service", "organization_id", "service_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    personnel_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    service_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)


class WorkingHoursRow(Base):
    """Per-weekday working schedule for a personnel member."""

    __tablename__ = "working_hours"
    __table_args__ = (
        UniqueConstraint("personnel_id", "weekday", name="uq_working_hours_day"),
        CheckConstraint("work_start < work_end", name="ck_working_hours_range"),
        CheckConstraint(
            "weekday >= 0 AND weekday <= 6", name="ck_working_hours_weekday"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    personnel_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personnel.id", ondelete="CASCADE"), nullable=False
    )
    # Python weekday convention: 0 = Monday … 6 = Sunday
    weekday: Mapped[int] = mapped_column(Integer, nullable=False)
    work_start: Mapped[time] = mapped_column(Time, nullable=False)
    work_end: Mapped[time] = mapped_column(Time, nullable=False)


class ScheduleExceptionRow(Base):
    """Day-specific overrides: blocked day or alternate hours."""

    __tablename__ = "schedule_exceptions"
    __table_args__ = (
        UniqueConstraint("personnel_id", "day", name="uq_schedule_exception_day"),
        CheckConstraint(
            "unavailable OR (work_start IS NOT NULL AND work_end IS NOT NULL AND work_start < work_end)",
            name="ck_schedule_exception_range",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    personnel_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personnel.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    unavailable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    work_start: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    work_end: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------


class CustomerRow(Base):
    __tablename__ = "customer_profiles"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    phone: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    email: Mapped[Optional[str]] = mapped_column(String(320), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


# ---------------------------------------------------------------------------
# Bookings
# ---------------------------------------------------------------------------


class BookingRow(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        # Composite FKs ensure service and personnel belong to the same org.
        ForeignKeyConstraint(
            ["organization_id", "service_id"],
            ["services.organization_id", "services.id"],
            name="bookings_organization_id_service_id_fkey",
        ),
        ForeignKeyConstraint(
            ["organization_id", "personnel_id"],
            ["personnel.organization_id", "personnel.id"],
            name="bookings_organization_id_personnel_id_fkey",
        ),
        CheckConstraint("starts_at < ends_at", name="ck_bookings_range"),
        CheckConstraint("price_amount >= 0", name="ck_bookings_price"),
        CheckConstraint(
            "status IN ('held','confirmed','cancelled','completed')",
            name="ck_bookings_status",
        ),
        Index("ix_bookings_personnel_start", "personnel_id", "starts_at"),
        Index("ix_bookings_customer_start", "customer_id", "starts_at"),
        Index("ix_bookings_org_start", "organization_id", "starts_at"),
        # The EXCLUDE USING gist constraint enforces non-overlapping active
        # bookings per personnel at the storage level — the true ACID guarantee.
        # It is already present in the DB and intentionally not redeclared here
        # to avoid conflicts on metadata reflection.
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customer_profiles.id", ondelete="RESTRICT"), nullable=False
    )
    service_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    personnel_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    price_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    price_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    service_version: Mapped[int] = mapped_column(Integer, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


class NotificationRow(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_org_created", "organization_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    booking_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="internal")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


# ---------------------------------------------------------------------------
# Calendar syncs (Integrations)
# ---------------------------------------------------------------------------


class CalendarSyncRow(Base):
    __tablename__ = "calendar_syncs"
    __table_args__ = (
        Index("ix_calendar_syncs_org", "organization_id", "synced_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    booking_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(120), nullable=False)
    provider_event_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------


class AuditLogRow(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_org_occurred", "organization_id", "occurred_at"),
        Index("ix_audit_actor_occurred", "actor_user_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True
    )
    # actor_user_id is nullable FK to users; defined as raw UUID column here to
    # avoid pulling in UserRow which is not needed by any active service.
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    event: Mapped[str] = mapped_column(String(120), nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


# ---------------------------------------------------------------------------
# Domain outbox (transactional outbox pattern)
# ---------------------------------------------------------------------------


class DomainOutboxRow(Base):
    """
    Events inserted atomically with the booking write.

    Persisting the event alongside the booking in a single transaction is the
    ACID guarantee that no booking state change is ever silently lost — even if
    the process crashes before in-memory event handlers fire.
    """

    __tablename__ = "domain_outbox"
    __table_args__ = (Index("ix_outbox_pending", "published_at", "occurred_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )
    aggregate_type: Mapped[str] = mapped_column(String(80), nullable=False)
    aggregate_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    event_type: Mapped[str] = mapped_column(String(120), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    published_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


# ---------------------------------------------------------------------------
# Portfolio items (personnel showcase)
# ---------------------------------------------------------------------------


class PortfolioItemRow(Base):
    __tablename__ = "portfolio_items"
    __table_args__ = (
        UniqueConstraint("personnel_id", "position", name="uq_portfolio_position"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    personnel_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personnel.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


# ---------------------------------------------------------------------------
# Payment transactions
# ---------------------------------------------------------------------------


class PaymentTransactionRow(Base):
    __tablename__ = "payment_transactions"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_payments_amount"),
        CheckConstraint(
            "status IN ('succeeded','declined')", name="ck_payments_status"
        ),
        UniqueConstraint("idempotency_key"),
        Index("ix_payments_org_created", "organization_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    booking_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bookings.id", ondelete="RESTRICT"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customer_profiles.id", ondelete="RESTRICT"), nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    provider_reference: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
