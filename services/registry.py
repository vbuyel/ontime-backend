"""Typed registry of every domain service, built once by ``container.build_services``.

Fields are typed with the abstract contracts only, so the API layer and the worker
depend on abstractions (DIP) and any implementation can be swapped in (LSP).
"""
from __future__ import annotations

from dataclasses import dataclass

from services.ai.base import (
    AbstractAiService,
    AbstractAiSubscriptionService,
    AbstractGenerationWorker,
)
from services.analytics.base import AbstractAnalyticsService
from services.audit.base import AbstractAuditService
from services.auth.base import (
    AbstractAccountService,
    AbstractInvitationService,
    AbstractPasswordResetService,
    AbstractRegistrationService,
    AbstractSessionService,
)
from services.availability.base import AbstractAvailabilityService
from services.billing.base import (
    AbstractBillingService,
    AbstractConnectService,
    AbstractOverdueProcessor,
)
from services.bookings.base import AbstractBookingService
from services.catalog.base import AbstractCatalogService
from services.customers.base import AbstractCustomerService
from services.email.base import AbstractEmailService
from services.integrations.base import AbstractIntegrationService
from services.integrations.google_base import AbstractGoogleCalendarService
from services.messaging.base import AbstractMessagingService
from services.messaging.telegram_base import AbstractTelegramSupportService
from services.notifications.base import (
    AbstractMessageQueue,
    AbstractNotificationDispatcher,
    AbstractNotificationService,
    AbstractReminderScheduler,
    AbstractVisitWatch,
)
from services.organizations.base import AbstractOrganizationService
from services.outbox.base import AbstractOutboxRelay
from services.payments.base import AbstractCardService, AbstractChargeService, AbstractRefundService
from services.payments.webhooks_base import AbstractStripeWebhookService
from services.personnel.base import AbstractPersonnelService
from services.portfolio.base import AbstractPortfolioService
from services.reviews.base import AbstractReviewService
from services.shared.events import EventBus
from services.storage.ports import ObjectStorage
from services.watches.base import AbstractWatchNotifier, AbstractWatchService


@dataclass(frozen=True, kw_only=True)
class Services:
    # scheduling
    organizations: AbstractOrganizationService
    catalog: AbstractCatalogService
    customers: AbstractCustomerService
    personnel: AbstractPersonnelService
    availability: AbstractAvailabilityService
    bookings: AbstractBookingService
    reviews: AbstractReviewService
    analytics: AbstractAnalyticsService
    # accounts
    registration: AbstractRegistrationService
    invitations: AbstractInvitationService
    sessions: AbstractSessionService
    passwords: AbstractPasswordResetService
    accounts: AbstractAccountService
    # notifications
    notifications: AbstractNotificationService
    message_queue: AbstractMessageQueue
    notification_dispatcher: AbstractNotificationDispatcher
    reminders: AbstractReminderScheduler
    visit_watch: AbstractVisitWatch
    watches: AbstractWatchService
    watch_notifier: AbstractWatchNotifier
    email: AbstractEmailService
    messaging: AbstractMessagingService
    telegram: AbstractTelegramSupportService
    # money
    cards: AbstractCardService
    charges: AbstractChargeService
    refunds: AbstractRefundService
    billing: AbstractBillingService
    connect: AbstractConnectService
    overdue: AbstractOverdueProcessor
    stripe_webhooks: AbstractStripeWebhookService
    # integrations and media
    integrations: AbstractIntegrationService
    audit: AbstractAuditService
    google: AbstractGoogleCalendarService
    portfolio: AbstractPortfolioService
    ai: AbstractAiService
    ai_subscriptions: AbstractAiSubscriptionService
    ai_worker: AbstractGenerationWorker
    storage: ObjectStorage
    # infrastructure
    events: EventBus
    outbox: AbstractOutboxRelay
