"""Composition root shared by the API process (``main``) and the worker (``workers``).

Everything is wired here once: repositories -> services -> event subscriptions.
The only thing the caller supplies is the mail transport.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from core.config import settings
from database import (
    SessionFactory,
    SqlAnalyticsRepository,
    SqlAuditRepository,
    SqlBookingRepository,
    SqlCalendarSyncRepository,
    SqlCustomerRepository,
    SqlNotificationRepository,
    SqlOrganizationRepository,
    SqlOutboxRepository,
    SqlPersonnelRepository,
    SqlReviewRepository,
    SqlServiceRepository,
    SqlUserRepository,
)
from services.analytics import AnalyticsService
from services.audit import AuditService
from services.auth import AuthService
from services.availability import AvailabilityService, Slot
from services.bookings import BookingService
from services.catalog import CatalogService
from services.customers import CustomerService
from services.email import EmailService
from services.email.protocols import EmailSender
from services.integrations import IntegrationService
from services.notifications import NotificationService
from services.organizations import OrganizationService
from services.outbox import OutboxRelay
from services.personnel import PersonnelService
from services.reviews import ReviewService
from services.shared import EventBus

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


def build_services(email_sender: EmailSender) -> dict[str, Any]:
    """Create every domain service; returns them keyed by name."""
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
        hold_ttl=timedelta(minutes=settings.booking_hold_ttl_minutes),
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
    )
    integrations = IntegrationService(cal_repo)
    audit = AuditService(audit_repo)
    reviews = ReviewService(review_repo)
    analytics = AnalyticsService(organizations, analytics_repo)

    # Handlers run ONLY in the relay (worker process), never inside a request, and
    # must be idempotent — see EventBus.
    for event_name in BOOKING_EVENTS:
        events.subscribe(event_name, notifications.handle)
        events.subscribe(event_name, integrations.handle)
        events.subscribe(event_name, audit.handle)
    events.subscribe("user.registered", notifications.handle)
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
        "auth": auth,
        "email": email,
        "events": events,
        "outbox": outbox,
    }
