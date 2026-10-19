"""FastAPI dependency providers: each returns one service, typed by its abstract class."""
from __future__ import annotations

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from services.ai.base import AbstractAiService, AbstractAiSubscriptionService
from services.analytics.base import AbstractAnalyticsService
from services.audit.base import AbstractAuditService
from services.auth.base import (
    AbstractAccountService,
    AbstractInvitationService,
    AbstractPasswordResetService,
    AbstractRegistrationService,
    AbstractSessionService,
)
from services.auth.models import CurrentUser
from services.availability.base import AbstractAvailabilityService
from services.billing.base import AbstractBillingService, AbstractConnectService
from services.bookings.base import AbstractBookingService
from services.catalog.base import AbstractCatalogService
from services.customers.base import AbstractCustomerService
from services.email.base import AbstractEmailService
from services.exceptions import AuthenticationError
from services.integrations.base import AbstractIntegrationService
from services.integrations.google_base import AbstractGoogleCalendarService
from services.messaging.base import AbstractMessagingService
from services.messaging.telegram_base import AbstractTelegramSupportService
from services.notifications.base import AbstractMessageQueue, AbstractNotificationService
from services.organizations.base import AbstractOrganizationService
from services.payments.base import AbstractCardService, AbstractChargeService
from services.payments.webhooks_base import AbstractStripeWebhookService
from services.personnel.base import AbstractPersonnelService
from services.portfolio.base import AbstractPortfolioService
from services.registry import Services
from services.reviews.base import AbstractReviewService
from services.watches.base import AbstractWatchService

_bearer_scheme = HTTPBearer(auto_error=False)


def _services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


# --- authentication --------------------------------------------------------
def get_session_service(request: Request) -> AbstractSessionService:
    return _services(request).sessions


def get_registration_service(request: Request) -> AbstractRegistrationService:
    return _services(request).registration


def get_invitation_service(request: Request) -> AbstractInvitationService:
    return _services(request).invitations


def get_password_reset_service(request: Request) -> AbstractPasswordResetService:
    return _services(request).passwords


def get_account_service(request: Request) -> AbstractAccountService:
    return _services(request).accounts


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    auth: AbstractSessionService = Depends(get_session_service),
) -> CurrentUser:
    """Resolve the Bearer access token to an active user (401 otherwise)."""
    if credentials is None:
        raise AuthenticationError("Not authenticated")
    return auth.authenticate(credentials.credentials)


def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    auth: AbstractSessionService = Depends(get_session_service),
) -> CurrentUser | None:
    """Like ``get_current_user`` but anonymous requests yield ``None``.

    A token that is present but invalid is still a 401 (never silently anonymous).
    """
    if credentials is None:
        return None
    return auth.authenticate(credentials.credentials)


# --- scheduling ------------------------------------------------------------
def get_organization_service(request: Request) -> AbstractOrganizationService:
    return _services(request).organizations


def get_catalog_service(request: Request) -> AbstractCatalogService:
    return _services(request).catalog


def get_customer_service(request: Request) -> AbstractCustomerService:
    return _services(request).customers


def get_personnel_service(request: Request) -> AbstractPersonnelService:
    return _services(request).personnel


def get_availability_service(request: Request) -> AbstractAvailabilityService:
    return _services(request).availability


def get_booking_service(request: Request) -> AbstractBookingService:
    return _services(request).bookings


def get_review_service(request: Request) -> AbstractReviewService:
    return _services(request).reviews


def get_analytics_service(request: Request) -> AbstractAnalyticsService:
    return _services(request).analytics


# --- notifications -----------------------------------------------------------
def get_email_service(request: Request) -> AbstractEmailService:
    return _services(request).email


def get_notification_service(request: Request) -> AbstractNotificationService:
    return _services(request).notifications


def get_message_queue(request: Request) -> AbstractMessageQueue:
    return _services(request).message_queue


def get_messaging_service(request: Request) -> AbstractMessagingService:
    return _services(request).messaging


def get_telegram_service(request: Request) -> AbstractTelegramSupportService:
    return _services(request).telegram


# --- money ---------------------------------------------------------------------
def get_card_service(request: Request) -> AbstractCardService:
    return _services(request).cards


def get_charge_service(request: Request) -> AbstractChargeService:
    return _services(request).charges


def get_billing_service(request: Request) -> AbstractBillingService:
    return _services(request).billing


def get_connect_service(request: Request) -> AbstractConnectService:
    return _services(request).connect


def get_stripe_webhook_service(request: Request) -> AbstractStripeWebhookService:
    return _services(request).stripe_webhooks


# --- integrations and media ------------------------------------------------------
def get_integration_service(request: Request) -> AbstractIntegrationService:
    return _services(request).integrations


def get_audit_service(request: Request) -> AbstractAuditService:
    return _services(request).audit


def get_google_service(request: Request) -> AbstractGoogleCalendarService:
    return _services(request).google


def get_portfolio_service(request: Request) -> AbstractPortfolioService:
    return _services(request).portfolio


def get_ai_service(request: Request) -> AbstractAiService:
    return _services(request).ai


def get_ai_subscription_service(request: Request) -> AbstractAiSubscriptionService:
    return _services(request).ai_subscriptions


def get_watch_service(request: Request) -> AbstractWatchService:
    return _services(request).watches
