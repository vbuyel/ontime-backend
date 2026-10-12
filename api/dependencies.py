"""FastAPI dependency providers for domain services."""
from __future__ import annotations

from typing import Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from services.analytics.service import AnalyticsService
from services.audit.service import AuditService
from services.auth.models import CurrentUser
from services.auth.service import AuthService
from services.availability.service import AvailabilityService
from services.billing.service import BillingService
from services.bookings.service import BookingService
from services.catalog.service import CatalogService
from services.customers.service import CustomerService
from services.email.service import EmailService
from services.exceptions import AuthenticationError
from services.integrations.service import IntegrationService
from services.notifications.service import NotificationService
from services.organizations.service import OrganizationService
from services.payments.service import PaymentService
from services.personnel.service import PersonnelService
from services.reviews.service import ReviewService

_bearer_scheme = HTTPBearer(auto_error=False)


def get_auth_service(request: Request) -> AuthService:
    return request.app.state.services["auth"]


def get_email_service(request: Request) -> EmailService:
    return request.app.state.services["email"]


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    auth: AuthService = Depends(get_auth_service),
) -> CurrentUser:
    """Resolve the Bearer access token to an active user (401 otherwise)."""
    if credentials is None:
        raise AuthenticationError("Not authenticated")
    return auth.authenticate(credentials.credentials)


def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    auth: AuthService = Depends(get_auth_service),
) -> CurrentUser | None:
    """Like ``get_current_user`` but anonymous requests yield ``None``.

    A token that is present but invalid is still a 401 (never silently anonymous).
    """
    if credentials is None:
        return None
    return auth.authenticate(credentials.credentials)


def get_organization_service(request: Request) -> OrganizationService:
    return request.app.state.services["organizations"]


def get_catalog_service(request: Request) -> CatalogService:
    return request.app.state.services["catalog"]


def get_customer_service(request: Request) -> CustomerService:
    return request.app.state.services["customers"]


def get_personnel_service(request: Request) -> PersonnelService:
    return request.app.state.services["personnel"]


def get_availability_service(request: Request) -> AvailabilityService:
    return request.app.state.services["availability"]


def get_booking_service(request: Request) -> BookingService:
    return request.app.state.services["bookings"]


def get_notification_service(request: Request) -> NotificationService:
    return request.app.state.services["notifications"]


def get_integration_service(request: Request) -> IntegrationService:
    return request.app.state.services["integrations"]


def get_audit_service(request: Request) -> AuditService:
    return request.app.state.services["audit"]


def get_review_service(request: Request) -> ReviewService:
    return request.app.state.services["reviews"]


def get_analytics_service(request: Request) -> AnalyticsService:
    return request.app.state.services["analytics"]


def get_payment_service(request: Request) -> PaymentService:
    return request.app.state.services["payments"]


def get_billing_service(request: Request) -> BillingService:
    return request.app.state.services["billing"]


def get_stripe_webhook_service(request: Request) -> Any:
    return request.app.state.services["stripe_webhooks"]


def get_google_service(request: Request) -> Any:
    return request.app.state.services["google"]


def get_messaging_service(request: Request) -> Any:
    return request.app.state.services["messaging"]


def get_telegram_service(request: Request) -> Any:
    return request.app.state.services["telegram"]


def get_portfolio_service(request: Request) -> Any:
    return request.app.state.services["portfolio"]


def get_ai_service(request: Request) -> Any:
    return request.app.state.services["ai"]
