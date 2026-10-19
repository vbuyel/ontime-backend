"""Phase 5 ORM models: Stripe events, billing, Google Calendar, messengers, AI."""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database.base import Base


def _now() -> Any:
    return mapped_column(DateTime(timezone=True), server_default=text("now()"))


def _touch() -> Any:
    return mapped_column(
        DateTime(timezone=True), server_default=text("now()"), onupdate=func.now()
    )


class StripeEventRow(Base):
    """A verified webhook event. The Stripe event id is the PK -> idempotent intake."""

    __tablename__ = "stripe_events"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    type: Mapped[str] = mapped_column(String(120), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = _now()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SubscriptionRow(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('trialing','active','past_due','unpaid','canceled')",
            name="ck_subscriptions_status",
        ),
        CheckConstraint("included_personnel >= 0", name="ck_subscriptions_limit"),
        CheckConstraint(
            "plan_personnel >= 0 AND plan_services >= 0", name="ck_subscriptions_plan"
        ),
        Index("ix_subscriptions_customer", "stripe_customer_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    stripe_customer_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    tier: Mapped[str] = mapped_column(String(40), nullable=False, default="standard")
    # Legacy column. The limits are ``plan_personnel`` and ``plan_services``.
    included_personnel: Mapped[int] = mapped_column(Integer, nullable=False)
    # The fixed plan: how many masters and services the organization pays for.
    # NULL until the admin chooses it; nothing can be added before that.
    plan_personnel: Mapped[int | None] = mapped_column(Integer, nullable=True)
    plan_services: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Last paid-for change; the first choice leaves it NULL. One change per subscription month.
    plan_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trial_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    past_due_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _touch()


class InvoiceRow(Base):
    __tablename__ = "invoices"
    __table_args__ = (Index("ix_invoices_org", "organization_id", desc("created_at")),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    stripe_invoice_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    billing_period: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    base_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    penalty_percentage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    penalty_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0")
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    hosted_invoice_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _touch()


class GoogleOAuthTokenRow(Base):
    __tablename__ = "google_oauth_tokens"
    __table_args__ = (Index("ix_google_tokens_org", "organization_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    # NULL = the business calendar (admin sees every master); set = that master's own.
    personnel_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("personnel.id", ondelete="CASCADE"), nullable=True
    )
    access_token_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    refresh_token_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    scopes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _touch()


class GoogleOAuthStateRow(Base):
    __tablename__ = "google_oauth_states"

    state: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class NotificationPreferenceRow(Base):
    """Per-user channel consent. Telegram is only used once the user has a binding."""

    __tablename__ = "notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    email_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    telegram_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Minutes before a visit to remind at; NULL = the default (24 h).
    reminder_leads: Mapped[list[int] | None] = mapped_column(ARRAY(Integer), nullable=True)
    updated_at: Mapped[datetime] = _touch()


class TelegramBindingRow(Base):
    """A user's Telegram chat. One chat per user and one user per chat."""

    __tablename__ = "telegram_bindings"
    __table_args__ = (UniqueConstraint("chat_id", name="uq_telegram_bindings_chat"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    linked_at: Mapped[datetime] = _now()


class TelegramLinkTokenRow(Base):
    __tablename__ = "telegram_link_tokens"
    __table_args__ = (Index("ix_telegram_link_tokens_user", "user_id"),)

    token: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TelegramUpdateRow(Base):
    """Seen ``update_id`` values: Telegram redelivers until it gets a 2xx."""

    __tablename__ = "telegram_updates"

    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    received_at: Mapped[datetime] = _now()


class TelegramMessageRow(Base):
    """Support routing: a copy forwarded into the admin chat -> the user it came from.

    Telegram message ids are only unique inside one chat, hence the composite key.
    """

    __tablename__ = "telegram_message_map"
    __table_args__ = (Index("ix_telegram_message_map_created", "created_at"),)

    admin_chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    admin_message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = _now()


class CustomerSubscriptionRow(Base):
    __tablename__ = "customer_subscriptions"
    __table_args__ = (Index("ix_customer_subscriptions_customer", "customer_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customer_profiles.id", ondelete="CASCADE"), nullable=False
    )
    stripe_subscription_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _touch()


class AiGenerationRow(Base):
    __tablename__ = "ai_generations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed')", name="ck_ai_status"
        ),
        Index("ix_ai_generations_customer", "customer_id", desc("created_at")),
        Index(
            "ix_ai_generations_queue",
            "created_at",
            postgresql_where=text("status = 'queued'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customer_profiles.id", ondelete="CASCADE"), nullable=False
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), nullable=True
    )
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    source_storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Extra photos (e.g. a haircut example) the result is guided by; deleted with the source.
    reference_storage_keys: Mapped[list[str]] = mapped_column(
        ARRAY(String(500)), nullable=False, default=list, server_default=text("'{}'")
    )
    # Per reference photo: the elements to take from it (parallel to the keys above).
    reference_takes: Mapped[list[list[str]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    # What the client's words are about; locks the rest of the photo when known.
    elements: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), nullable=False, default=list, server_default=text("'{}'")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    cost: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False, default=Decimal("0"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _touch()
