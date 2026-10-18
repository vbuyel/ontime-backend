"""Slot watches: a client asks to be told when a busy time frees up."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base


class SlotWatchRow(Base):
    __tablename__ = "slot_watches"
    __table_args__ = (
        CheckConstraint("window_start <= window_end", name="ck_slot_watches_window"),
        CheckConstraint(
            "status IN ('active','notified','cancelled','expired')", name="ck_slot_watches_status"
        ),
        Index("ix_slot_watches_customer", "customer_id", "created_at"),
        Index(
            "ix_slot_watches_active",
            "organization_id",
            "created_at",
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customer_profiles.id", ondelete="CASCADE"), nullable=False
    )
    service_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    personnel_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="active", server_default=text("'active'")
    )
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
