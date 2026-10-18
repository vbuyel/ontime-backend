"""Composition root shared by the API process (``main``) and the worker (``workers``).

Everything is wired here once, by constructor injection only (no setters, no
late binding): repositories -> services -> event subscriptions. The only things the
caller supplies are the mail transport and, optionally, the third-party adapters.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from core.config import settings
from database import (
    SessionFactory,
    SqlAiRepository,
    SqlAnalyticsRepository,
    SqlAttendanceRepository,
    SqlAuditRepository,
    SqlBillingRepository,
    SqlBookingRepository,
    SqlCalendarSyncRepository,
    SqlCustomerRepository,
    SqlGoogleTokenRepository,
    SqlInvitationRepository,
    SqlMessagingRepository,
    SqlNotificationRepository,
    SqlOrganizationRepository,
    SqlOutboxRepository,
    SqlPaymentRepository,
    SqlPersonnelRepository,
    SqlPortfolioRepository,
    SqlResetTokenRepository,
    SqlReviewRepository,
    SqlServiceRepository,
    SqlSessionRepository,
    SqlUserRepository,
    SqlWatchRepository,
)
from database.repositories.base import SessionMaker
from services.ai.capacity import AiCapacity
from services.ai.guard import build_region_parser
from services.ai.ports import ImageProvider, PromptRewriter, RegionParser, TextModel
from services.ai.provider import build_provider
from services.ai.rewriter import build_rewriter
from services.ai.service import AiService
from services.ai.subscriptions import AiSubscriptionService
from services.ai.text import build_text_model
from services.ai.worker import AiModels, GenerationWorker
from services.analytics import AnalyticsService
from services.audit import AuditService
from services.auth import (
    AccountService,
    InvitationService,
    PasswordResetService,
    RegistrationService,
    SessionService,
)
from services.availability import AvailabilityService
from services.billing.admin_notices import AdminNotifier
from services.billing.connect import ConnectService
from services.billing.guard import SubscriptionBookingGuard
from services.billing.limits import SubscriptionPlanLimits
from services.billing.overdue import OverdueProcessor
from services.billing.plan import StripePlan
from services.billing.provisioning import SubscriptionProvisioner
from services.billing.service import BillingService
from services.billing.webhooks import BillingWebhookConsumer
from services.bookings import (
    BookingCatalog,
    BookingOccupancy,
    BookingService,
    CompositeBookingPolicy,
)
from services.catalog import CatalogService
from services.customers import CustomerService
from services.email import EmailService
from services.email.ports import EmailSender
from services.integrations import IntegrationService
from services.integrations.google import GoogleCalendarService
from services.integrations.google_api import HttpGoogleCalendarApi
from services.integrations.google_busy import GoogleBusyCalendar
from services.integrations.google_sync import GoogleCalendarSync, GoogleEventLabels
from services.integrations.google_tokens import GoogleTokenKeeper
from services.integrations.ports import GoogleCalendarApi
from services.messaging.callbacks import CallbackDispatcher
from services.messaging.callbacks_base import CallbackHandler
from services.messaging.ports import Keyboard, TelegramApi
from services.messaging.service import MessagingService
from services.messaging.telegram import HttpTelegramApi, TelegramSupportService
from services.notifications import (
    AccountNotifier,
    BookingContext,
    BookingNotifier,
    ContactBook,
    Courier,
    EmailChannel,
    MessageQueue,
    NotificationChannel,
    NotificationDispatcher,
    NotificationService,
    ReminderReplies,
    ReminderScheduler,
    TelegramChannel,
    VisitWatch,
)
from services.organizations import OrganizationService
from services.outbox import OutboxRelay
from services.payments.cards import CardService
from services.payments.charges import ChargeCollaborators, ChargeService
from services.payments.guard import OnlinePaymentsBookingGuard
from services.payments.ports import PaymentGateway
from services.payments.refunds import RefundService
from services.payments.stripe_client import build_gateway
from services.payments.support import CustomerNotices, StripeCustomers
from services.payments.webhooks import StripeWebhookService
from services.payments.webhooks_base import StripeEventConsumer
from services.personnel import PersonnelService
from services.portfolio.service import PortfolioService
from services.registry import Services
from services.reviews import ReviewService
from services.shared import EventBus
from services.shared.base_event_handler import EventHandlingService
from services.storage.ports import ObjectStorage
from services.storage.service import build_storage
from services.watches import (
    SlotWatchNotifier,
    WatchLookups,
    WatchService,
    WindowFinder,
)


@dataclass
class Adapters:
    """Third-party edges. Production values come from ``default_adapters``; tests swap them."""

    gateway: PaymentGateway
    storage: ObjectStorage
    image_provider: ImageProvider
    google_api: GoogleCalendarApi
    telegram: TelegramApi | None = None
    prompt_rewriter: PromptRewriter | None = None
    region_parser: RegionParser | None = None
    text_model: TextModel | None = None
    extras: dict[str, Any] = field(default_factory=dict)


def default_adapters() -> Adapters:
    # Notifications need only the token; the support chat is optional.
    token = settings.telegram_bot_token
    return Adapters(
        gateway=build_gateway(),
        storage=build_storage(),
        image_provider=build_provider(),
        google_api=HttpGoogleCalendarApi(),
        telegram=HttpTelegramApi(token) if token else None,
        prompt_rewriter=build_rewriter(),
        region_parser=build_region_parser(),
        text_model=build_text_model(),
    )


class _NoTelegram(TelegramApi):
    """Placeholder so the webhook answers cleanly when the bot is not configured."""

    def forward_message(self, to_chat: str, from_chat: int, message_id: int) -> int:
        raise RuntimeError("Telegram is not configured")

    def send_message(
        self, chat_id: int | str, text: str, buttons: Keyboard | None = None
    ) -> None:
        raise RuntimeError("Telegram is not configured")

    def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        raise RuntimeError("Telegram is not configured")

    def edit_message(
        self, chat_id: int, message_id: int, text: str, buttons: Keyboard | None = None
    ) -> None:
        raise RuntimeError("Telegram is not configured")


@dataclass(frozen=True)
class Repositories:
    """One PostgreSQL repository per aggregate, sharing the session factory."""

    organizations: SqlOrganizationRepository
    services: SqlServiceRepository
    customers: SqlCustomerRepository
    personnel: SqlPersonnelRepository
    bookings: SqlBookingRepository
    notifications: SqlNotificationRepository
    calendar_sync: SqlCalendarSyncRepository
    audit: SqlAuditRepository
    users: SqlUserRepository
    sessions: SqlSessionRepository
    reset_tokens: SqlResetTokenRepository
    invitations: SqlInvitationRepository
    outbox: SqlOutboxRepository
    reviews: SqlReviewRepository
    analytics: SqlAnalyticsRepository
    payments: SqlPaymentRepository
    billing: SqlBillingRepository
    google: SqlGoogleTokenRepository
    messaging: SqlMessagingRepository
    portfolio: SqlPortfolioRepository
    ai: SqlAiRepository
    attendance: SqlAttendanceRepository
    watches: SqlWatchRepository

    @classmethod
    def create(cls, session_factory: SessionMaker) -> Repositories:
        return cls(**{name: kind(session_factory) for name, kind in _REPOSITORY_TYPES.items()})


# name -> class; the fields of ``Repositories`` give each one its precise type.
_REPOSITORY_TYPES: dict[str, Callable[[SessionMaker], Any]] = {
    "organizations": SqlOrganizationRepository,
    "services": SqlServiceRepository,
    "customers": SqlCustomerRepository,
    "personnel": SqlPersonnelRepository,
    "bookings": SqlBookingRepository,
    "notifications": SqlNotificationRepository,
    "calendar_sync": SqlCalendarSyncRepository,
    "audit": SqlAuditRepository,
    "users": SqlUserRepository,
    "sessions": SqlSessionRepository,
    "reset_tokens": SqlResetTokenRepository,
    "invitations": SqlInvitationRepository,
    "outbox": SqlOutboxRepository,
    "reviews": SqlReviewRepository,
    "analytics": SqlAnalyticsRepository,
    "payments": SqlPaymentRepository,
    "billing": SqlBillingRepository,
    "google": SqlGoogleTokenRepository,
    "messaging": SqlMessagingRepository,
    "portfolio": SqlPortfolioRepository,
    "ai": SqlAiRepository,
    "attendance": SqlAttendanceRepository,
    "watches": SqlWatchRepository,
}


class ServiceWiring:
    """Builds the object graph one subsystem at a time; ``build`` returns the registry."""

    def __init__(self, email_sender: EmailSender, adapters: Adapters, repos: Repositories) -> None:
        self._sender = email_sender
        self._a = adapters
        self._r = repos
        self._built: dict[str, Any] = {}
        self._handlers: list[EventHandlingService] = []
        self._callbacks: list[CallbackHandler] = []

    def build(self) -> Services:
        self._scheduling()
        self._accounts()
        self._bookings()
        self._notifications()
        self._payments()
        self._billing()
        self._integrations()
        self._ai()
        self._events()
        return Services(**self._built)

    def _scheduling(self) -> None:
        r = self._r
        self.plan = StripePlan(r.billing, self._a.gateway)
        limits = SubscriptionPlanLimits(r.billing)
        self.organizations = OrganizationService(r.organizations)
        self.catalog = CatalogService(self.organizations, r.services, limits)
        self.personnel = PersonnelService(self.organizations, r.personnel, limits)
        self.customers = CustomerService(r.customers)
        self.queue = MessageQueue(r.notifications)
        self.google_tokens = GoogleTokenKeeper(r.google, self._a.google_api, self.queue)
        self._built.update(
            organizations=self.organizations,
            catalog=self.catalog,
            personnel=self.personnel,
            customers=self.customers,
            reviews=ReviewService(r.reviews),
            analytics=AnalyticsService(self.organizations, r.analytics),
        )

    def _accounts(self) -> None:
        r = self._r
        self._built.update(
            registration=RegistrationService(r.users),
            invitations=InvitationService(r.invitations, r.users, self.personnel),
            sessions=SessionService(r.users, r.sessions),
            passwords=PasswordResetService(r.users, r.reset_tokens, r.sessions),
            accounts=AccountService(r.users, r.sessions),
        )

    def _bookings(self) -> None:
        r = self._r
        busy = GoogleBusyCalendar(r.google, self._a.google_api, self.google_tokens)
        self.availability = AvailabilityService(
            self.catalog, self.personnel, self.organizations, BookingOccupancy(r.bookings), busy
        )
        policy = CompositeBookingPolicy(
            [SubscriptionBookingGuard(r.billing), OnlinePaymentsBookingGuard(r.payments)]
        )
        refs = BookingCatalog(self.catalog, self.customers, self.personnel)
        self.bookings = BookingService(refs, self.availability, policy, r.bookings)
        self._built.update(availability=self.availability, bookings=self.bookings)

    def _notifications(self) -> None:
        r = self._r
        email = EmailService(self._sender)
        contacts = ContactBook(r.messaging)
        context = BookingContext(self.catalog, self.personnel, self.organizations)
        courier = Courier(self.queue, telegram_configured=self._a.telegram is not None)
        notifier = BookingNotifier(
            self.queue, self.bookings, self.customers, contacts, context, courier
        )
        reminders = ReminderScheduler(self.bookings, self.customers, contacts, context, courier)
        self._handlers += [notifier, AccountNotifier(self.queue)]
        self._callbacks.append(
            ReminderReplies(self.bookings, self.customers, r.attendance, r.messaging, context)
        )
        self._built.update(
            email=email,
            notifications=NotificationService(r.notifications),
            message_queue=self.queue,
            notification_dispatcher=NotificationDispatcher(r.notifications, self._channels(email)),
            reminders=reminders,
            visit_watch=VisitWatch(
                self.bookings, self.customers, contacts, context, courier,
                r.attendance, r.notifications,
            ),
            messaging=MessagingService(r.messaging),
        )
        self._watches(contacts, courier)

    def _watches(self, contacts: ContactBook, courier: Courier) -> None:
        """"Tell me when this time is free": clients' watches and the worker that serves them."""
        r = self._r
        finder = WindowFinder(self.availability, self.catalog, self.organizations)
        lookups = WatchLookups(self.catalog, self.personnel, self.organizations, self.customers)
        notifier = SlotWatchNotifier(r.watches, finder, lookups, contacts, courier)
        self._handlers.append(notifier)
        self._built.update(
            watches=WatchService(r.watches, self.catalog, self.personnel, self.customers, finder),
            watch_notifier=notifier,
        )

    def _channels(self, email: EmailService) -> list[NotificationChannel]:
        channels: list[NotificationChannel] = [EmailChannel(email)]
        if self._a.telegram is not None:
            channels.append(TelegramChannel(self._a.telegram, self._r.messaging))
        return channels

    def _payments(self) -> None:
        store, gateway = self._r.payments, self._a.gateway
        customers = StripeCustomers(store, gateway)
        notices = CustomerNotices(store, self.queue)
        refunds = RefundService(store, gateway, notices)
        cards = CardService(store, gateway, self.bookings, customers)
        collaborators = ChargeCollaborators(cards, refunds, customers, notices)
        charges = ChargeService(store, gateway, self.bookings, collaborators)
        self.stripe_consumers: list[StripeEventConsumer] = [charges, cards]
        self._handlers.append(refunds)
        self._built.update(cards=cards, charges=charges, refunds=refunds)

    def _billing(self) -> None:
        store, gateway = self._r.billing, self._a.gateway
        connect = ConnectService(store, gateway)
        admins = AdminNotifier(store, self.queue)
        self.stripe_consumers += [connect, BillingWebhookConsumer(store, gateway)]
        self._handlers.append(SubscriptionProvisioner(store, gateway, self.plan))
        self._built.update(
            billing=BillingService(store, gateway, self.plan),
            connect=connect,
            overdue=OverdueProcessor(store, gateway, self.organizations, admins),
        )

    def _integrations(self) -> None:
        r, api = self._r, self._a.google_api
        labels = GoogleEventLabels(
            self.catalog, self.customers, self.personnel, settings.frontend_url
        )
        sync = GoogleCalendarSync(r.google, api, self.google_tokens, self.bookings, labels)
        integrations = IntegrationService(r.calendar_sync)
        audit = AuditService(r.audit)
        telegram = TelegramSupportService(r.messaging, self._a.telegram or _NoTelegram())
        portfolio = PortfolioService(self.personnel, r.portfolio, self._a.storage)
        self._handlers += [sync, integrations, audit, telegram, portfolio]
        self._built.update(
            google=GoogleCalendarService(r.google, api),
            integrations=integrations,
            audit=audit,
            telegram=telegram,
            portfolio=portfolio,
            storage=self._a.storage,
        )

    def _ai(self) -> None:
        store, storage = self._r.ai, self._a.storage
        capacity = AiCapacity(store, self._a.image_provider)
        subscriptions = AiSubscriptionService(store, self._a.gateway)
        models = AiModels(self._a.image_provider, self._a.prompt_rewriter, self._a.region_parser)
        self.stripe_consumers.append(subscriptions)
        self._built.update(
            ai=AiService(store, storage, subscriptions, capacity),
            ai_subscriptions=subscriptions,
            ai_worker=GenerationWorker(store, storage, models, capacity),
        )

    def _events(self) -> None:
        """Handlers run ONLY in the relay (worker process) and must be idempotent."""
        webhooks = StripeWebhookService(self._r.payments, self._a.gateway, self.stripe_consumers)
        telegram = CallbackDispatcher(
            self._r.messaging, self._a.telegram or _NoTelegram(), self._callbacks
        )
        events = EventBus()
        for handler in [*self._handlers, telegram, webhooks]:
            events.register(handler)
        outbox = OutboxRelay(
            self._r.outbox,
            events,
            batch_size=settings.outbox_batch_size,
            max_attempts=settings.outbox_max_attempts,
            retention=timedelta(days=settings.outbox_retention_days),
        )
        self._built.update(stripe_webhooks=webhooks, events=events, outbox=outbox)


def build_services(email_sender: EmailSender, adapters: Adapters | None = None) -> Services:
    """Create every domain service and wire the event subscriptions."""
    repos = Repositories.create(SessionFactory)
    return ServiceWiring(email_sender, adapters or default_adapters(), repos).build()
