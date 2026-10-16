"""Personnel, working hours, and schedule exception ORM models."""
from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal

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
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base


class PersonnelRow(Base):
    __tablename__ = "personnel"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_personnel_org_id"),
        Index("ix_personnel_organization", "organization_id"),
        Index("ix_personnel_org_created_id", "organization_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    bio: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Optional. Seen by the organization's admin only; the master is invited to their bookings
    # in the business Google Calendar at this address.
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    # Denormalised review aggregates, recomputed in the transaction of every review change.
    rating_avg: Mapped[Decimal] = mapped_column(
        Numeric(3, 2), nullable=False, default=0, server_default=text("0")
    )
    rating_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=func.now()
    )


class PersonnelServiceRow(Base):
    """A master performs many services. Each service belongs to one master."""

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
        Index("ix_personnel_services_service_id", "service_id"),
        Index(
            "uq_personnel_services_one_master",
            "service_id",
            unique=True,
        ),
        Index("ix_personnel_services_service_personnel", "service_id", "personnel_id"),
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
            "unavailable OR (work_start IS NOT NULL AND work_end IS NOT NULL"
            " AND work_start < work_end)",
            name="ck_schedule_exception_range",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    personnel_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("personnel.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    unavailable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    work_start: Mapped[time | None] = mapped_column(Time, nullable=True)
    work_end: Mapped[time | None] = mapped_column(Time, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
