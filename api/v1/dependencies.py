"""FastAPI dependency providers for domain services."""
from __future__ import annotations

from fastapi import Request

from services.audit.service import AuditService
from services.availability.service import AvailabilityService
from services.bookings.service import BookingService
from services.catalog.service import CatalogService
from services.customers.service import CustomerService
from services.integrations.service import IntegrationService
from services.notifications.service import NotificationService
from services.organizations.service import OrganizationService
from services.personnel.service import PersonnelService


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
