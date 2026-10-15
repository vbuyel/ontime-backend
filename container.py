"""Composition root shared by the API process (``main``) and the worker (``workers``).

Everything is wired here once: repositories -> services -> event subscriptions.
The only thing the caller supplies is the mail transport.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from core.config import settings
from database import (
    SessionFactory,
    SqlAiRepository,
    SqlAnalyticsRepository,
    SqlAuditRepository,
    SqlBillingRepository,
    SqlBookingRepository,
    SqlCalendarSyncRepository,
    SqlCustomerRepository,
    SqlGoogleTokenRepository,
    SqlMessagingRepository,
    SqlNotificationRepository,
    SqlOrganizationRepository,
    SqlOutboxRepository,
    SqlPaymentRepository,
    SqlPersonnelRepository,
    SqlPortfolioRepository,
    SqlReviewRepository,
    SqlServiceRepository,
    SqlUserRepository,
)
from services.ai.guard import RegionParser, build_region_parser
from services.ai.provider import ImageProvider, build_provider
from services.ai.rewriter import PromptRewriter, build_rewriter
from services.ai.service import AiService
from services.analytics import AnalyticsService
from services.audit import AuditService
from services.auth import AuthService
from services.availability import AvailabilityService, Slot
from services.availability.models import CalendarUnavailable
from services.billing.service import BillingService
from services.bookings import BookingService
from services.catalog import CatalogService
from services.customers import CustomerService
from services.email import EmailService
from services.email.protocols import EmailSender
from services.integrations import IntegrationService
from services.integrations.google import (
    GoogleApiError,
    GoogleCalendarApi,
    GoogleCalendarService,
    HttpGoogleCalendarApi,
    InvalidGrant,
)
from services.messaging.service import MessagingService
from services.messaging.telegram import (
    EVENT_UPDATE,
    HttpTelegramApi,
    TelegramApi,
    TelegramSupportService,
)
from services.notifications import NotificationService
from services.organizations import OrganizationService
from services.outbox import OutboxRelay
from services.payments.protocols import PaymentGateway
from services.payments.service import PaymentService
from services.payments.stripe_client import build_gateway
from services.payments.webhooks import StripeWebhookService
from services.personnel import PersonnelService
from services.portfolio.service import PortfolioService
from services.reviews import ReviewService
from services.shared import EventBus
from services.storage.service import StorageService, build_storage

# Booking lifecycle events fanned out to the secondary modules by the outbox relay.
BOOKING_EVENTS = (
    "booking.held",
    "booking.confirmed",
    "booking.rescheduled",
    "booking.cancelled",
    "booking.completed",
    "booking.no_show",
    "booking.expired",
)


@dataclass
class Adapters:
    """Third-party edges. Production values come from ``default_adapters``; tests swap them."""

    gateway: PaymentGateway
    storage: StorageService
    image_provider: ImageProvider
    google_api: GoogleCalendarApi
    telegram: TelegramApi | None = None
    prompt_rewriter: PromptRewriter | None = None
    region_parser: RegionParser | None = None
    extras: dict[str, Any] = field(default_factory=dict)


def default_adapters() -> Adapters:
    return Adapters(
        gateway=build_gateway(),
        storage=build_storage(),
        image_provider=build_provider(),
        google_api=HttpGoogleCalendarApi(),
        # Notifications need only the token; the support chat is optional.
        telegram=HttpTelegramApi(settings.telegram_bot_token)
        if settings.telegram_bot_token
        else None,
        prompt_rewriter=build_rewriter(),
        region_parser=build_region_parser(),
    )


class _NoTelegram:
    """Placeholder so the webhook answers cleanly when the bot is not configured."""

    def forward_message(self, *args: Any, **kwargs: Any) -> int:
        raise RuntimeError("Telegram is not configured")

    def send_message(self, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("Telegram is not configured")


def build_services(email_sender: EmailSender, adapters: Adapters | None = None) -> dict[str, Any]:
    """Create every domain service; returns them keyed by name."""
    adapters = adapters or default_adapters()
    org_repo = SqlOrganizationRepository(SessionFactory)
    svc_repo = SqlServiceRepository(SessionFactory)
    cust_repo = SqlCustomerRepository(SessionFactory)
    pers_repo = SqlPersonnelRepository(SessionFactory)
    booking_repo = SqlBookingRepository(SessionFactory)
    notif_repo = SqlNotificationRepository(SessionFactory)
    cal_repo = SqlCalendarSyncRepository(SessionFactory)
    audit_repo = SqlAuditRepository(SessionFactory)
    user_repo = SqlUserRepository(SessionFactory)
    outbox_repo = SqlOutboxRepository(SessionFactory)
    review_repo = SqlReviewRepository(SessionFactory)
    analytics_repo = SqlAnalyticsRepository(SessionFactory)
    payment_repo = SqlPaymentRepository(SessionFactory)
    billing_repo = SqlBillingRepository(SessionFactory)
    google_repo = SqlGoogleTokenRepository(SessionFactory)
    messaging_repo = SqlMessagingRepository(SessionFactory)
    portfolio_repo = SqlPortfolioRepository(SessionFactory)
    ai_repo = SqlAiRepository(SessionFactory)

    events = EventBus()
    organizations = OrganizationService(org_repo)
    catalog = CatalogService(organizations, svc_repo)
    personnel = PersonnelService(organizations, pers_repo)
    customers = CustomerService(cust_repo)
    auth = AuthService(user_repo, personnel)
    email = EmailService(email_sender)

    availability: AvailabilityService

    def validate_slot(
        service_id: str,
        personnel_id: str,
        start: datetime,
        *,
        exclude_booking_id: str | None = None,
    ) -> Slot:
        return availability.require_slot(
            service_id, personnel_id, start, exclude_booking_id=exclude_booking_id
        )

    bookings = BookingService(
        catalog=catalog,
        customers=customers,
        personnel=personnel,
        validate_slot=validate_slot,
        store=booking_repo,
    )
    availability = AvailabilityService(
        catalog,
        personnel,
        organizations,
        bookings.get_occupied_intervals,
    )
    notifications = NotificationService(
        notif_repo,
        email_service=email,
        bookings=bookings,
        customers=customers,
        catalog=catalog,
        personnel=personnel,
        organizations=organizations,
        messaging=messaging_repo,
        telegram=adapters.telegram,
    )
    integrations = IntegrationService(cal_repo)
    audit = AuditService(audit_repo)
    reviews = ReviewService(review_repo)
    analytics = AnalyticsService(organizations, analytics_repo)

    # --- Phase 5 ---
    payments = PaymentService(payment_repo, adapters.gateway, bookings, notifications)
    billing = BillingService(billing_repo, adapters.gateway, organizations, notifications)
    ai = AiService(
        ai_repo,
        adapters.gateway,
        adapters.storage,
        adapters.image_provider,
        adapters.prompt_rewriter,
        adapters.region_parser,
    )
    stripe_webhooks = StripeWebhookService(
        payment_repo, adapters.gateway, payments, billing, ai
    )
    google = GoogleCalendarService(
        google_repo,
        adapters.google_api,
        bookings,
        catalog,
        customers,
        personnel,
        notifications,
    )
    messaging = MessagingService(messaging_repo)
    telegram = TelegramSupportService(messaging_repo, adapters.telegram or _NoTelegram())
    portfolio = PortfolioService(personnel, portfolio_repo, adapters.storage)

    def booking_gate(org_id: Any, payment_type: str) -> None:
        billing.ensure_can_book(org_id, payment_type)
        payments.require_online_payments(org_id)

    bookings.set_gate(booking_gate)

    def sync_org_bill(org_id: str) -> None:
        billing.sync_usage(uuid.UUID(org_id))

    catalog.set_usage_sync(sync_org_bill)
    personnel.set_usage_sync(sync_org_bill)

    def external_busy(personnel_id: str, start: datetime, end: datetime, tz: Any):
        try:
            return google.external_busy(personnel_id, start, end, tz)
        except (GoogleApiError, InvalidGrant, PermissionError) as exc:
            raise CalendarUnavailable(str(exc)) from exc

    availability.set_external_busy(external_busy)

    # Handlers run ONLY in the relay (worker process), never inside a request, and
    # must be idempotent — see EventBus.
    for event_name in BOOKING_EVENTS:
        events.subscribe(event_name, notifications.handle)
        events.subscribe(event_name, integrations.handle)
        events.subscribe(event_name, audit.handle)
    for event_name in ("booking.cancelled", "booking.expired"):
        events.subscribe(event_name, payments.handle)
    for event_name in (
        "booking.confirmed",
        "booking.rescheduled",
        "booking.cancelled",
        "booking.expired",
    ):
        events.subscribe(event_name, google.handle)
    events.subscribe("organization.registered", billing.handle)
    events.subscribe("stripe.event", stripe_webhooks.handle)
    events.subscribe("storage.object_deleted", portfolio.handle)
    events.subscribe("user.registered", notifications.handle)
    events.subscribe(EVENT_UPDATE, telegram.handle_event)
    # Integration clean-up (Stripe, Google, S3 — phase 5) will subscribe here as well.
    events.subscribe("organization.deleted", audit.handle)

    outbox = OutboxRelay(
        outbox_repo,
        events,
        batch_size=settings.outbox_batch_size,
        max_attempts=settings.outbox_max_attempts,
        retention=timedelta(days=settings.outbox_retention_days),
    )

    return {
        "organizations": organizations,
        "catalog": catalog,
        "customers": customers,
        "personnel": personnel,
        "availability": availability,
        "bookings": bookings,
        "notifications": notifications,
        "integrations": integrations,
        "audit": audit,
        "reviews": reviews,
        "analytics": analytics,
        "payments": payments,
        "billing": billing,
        "stripe_webhooks": stripe_webhooks,
        "google": google,
        "messaging": messaging,
        "telegram": telegram,
        "portfolio": portfolio,
        "ai": ai,
        "storage": adapters.storage,
        "auth": auth,
        "email": email,
        "events": events,
        "outbox": outbox,
    }
