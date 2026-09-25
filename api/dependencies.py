"""FastAPI dependency providers for domain services."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from services.audit.service import AuditService
from services.auth.models import UserResponse
from services.auth.security import decode_token
from services.auth.service import AuthService
from services.availability.service import AvailabilityService
from services.bookings.service import BookingService
from services.catalog.service import CatalogService
from services.customers.service import CustomerService
from services.email.service import EmailService
from services.integrations.service import IntegrationService
from services.notifications.service import NotificationService
from services.organizations.service import OrganizationService
from services.personnel.service import PersonnelService

_bearer_scheme = HTTPBearer(auto_error=False)


def get_auth_service(request: Request) -> AuthService:
    return request.app.state.services["auth"]


def get_email_service(request: Request) -> EmailService:
    return request.app.state.services["email"]


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer_scheme),
    auth: AuthService = Depends(get_auth_service),
) -> UserResponse:
    """Extracts and validates the current authenticated user from the Bearer token."""
    if not credentials:
        raise HTTPException(status_code=401, detail="Not authenticated")
    payload = decode_token(credentials.credentials)
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token payload")
    return auth.get_current_user(user_id)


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
