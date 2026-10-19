"""Booking and Domain Outbox ORM models."""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base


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
            "status IN ('held','confirmed','cancelled','completed','expired','no_show')",
            name="ck_bookings_status",
        ),
        CheckConstraint(
            "status <> 'held' OR held_until IS NOT NULL", name="ck_bookings_held_until"
        ),
        CheckConstraint(
            "cancelled_by IS NULL OR cancelled_by IN ('customer','business','system')",
            name="ck_bookings_cancelled_by",
        ),
        Index("ix_bookings_personnel_start", "personnel_id", "starts_at"),
        Index("ix_bookings_customer_start", "customer_id", "starts_at"),
        Index("ix_bookings_org_start", "organization_id", "starts_at"),
        Index("ix_bookings_org_created_id", "organization_id", "created_at", "id"),
        Index(
            "ix_bookings_active_personnel_window",
            "personnel_id",
            "starts_at",
            "ends_at",
            postgresql_where=text("status IN ('held', 'confirmed')"),
        ),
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
    # Money snapshot (5.4): fixed at creation like ``price_amount``. Decimal only.
    payment_type: Mapped[str] = mapped_column(String(10), nullable=False)
    service_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    platform_fee_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0")
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    payment_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="not_required"
    )
    stripe_payment_method_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    remember_card: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    held_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancelled_by: Mapped[str | None] = mapped_column(String(20), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=func.now()
    )


class BookingAttendanceRow(Base):
    """The client's own "I will come" answer to a reminder (one per booking)."""

    __tablename__ = "booking_attendance"

    booking_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), primary_key=True
    )
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


class DomainOutboxRow(Base):
    """
    Events inserted atomically with the booking write.

    Persisting the event alongside the booking in a single transaction is the
    ACID guarantee that no booking state change is ever silently lost — even if
    the process crashes before in-memory event handlers fire.
    """

    __tablename__ = "domain_outbox"
    __table_args__ = (
        # What the relay scans: undelivered, not dead-lettered, ordered by due time.
        Index(
            "ix_outbox_pending",
            "next_attempt_at",
            "occurred_at",
            postgresql_where=text("published_at IS NULL AND dead_at IS NULL"),
        ),
        # Retention sweep over delivered events.
        Index(
            "ix_outbox_published",
            "published_at",
            postgresql_where=text("published_at IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )
    aggregate_type: Mapped[str] = mapped_column(String(80), nullable=False)
    aggregate_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    event_type: Mapped[str] = mapped_column(String(120), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Delivery bookkeeping (relay): exponential back-off, then dead-letter.
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    dead_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
