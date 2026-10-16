"""Notification ORM mapped model.

One table serves two purposes:

* ``channel='internal'`` — the in-app log of booking lifecycle events (always ``sent``);
* ``channel='email'`` / ``channel='telegram'`` — the outgoing queues:
  ``queued -> sent | failed``, with retries (``attempts`` / ``next_attempt_at`` /
  ``last_error``) driven by the worker. For e-mail ``recipient`` is the address, for
  Telegram the chat id.

``dedupe_key`` makes enqueueing idempotent (outbox redelivery, reminder re-scans).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base


class NotificationRow(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('internal','email','telegram')", name="ck_notifications_channel"
        ),
        CheckConstraint("status IN ('queued','sent','failed')", name="ck_notifications_status"),
        Index("ix_notifications_org_created", "organization_id", "created_at"),
        Index("uq_notifications_dedupe_key", "dedupe_key", unique=True),
        Index(
            "ix_notifications_email_queue",
            "next_attempt_at",
            postgresql_where=text("channel = 'email' AND status = 'queued'"),
        ),
        Index(
            "ix_notifications_telegram_queue",
            "next_attempt_at",
            postgresql_where=text("channel = 'telegram' AND status = 'queued'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )
    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="internal")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    recipient: Mapped[str | None] = mapped_column(String(320), nullable=True)
    template: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # Template context. Cleared once the message reaches a final state (it may hold
    # one-time links).
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
