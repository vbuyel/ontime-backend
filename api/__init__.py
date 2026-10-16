"""API presentation layer."""
from .dependencies import (
    get_audit_service,
    get_availability_service,
    get_booking_service,
    get_catalog_service,
    get_current_user,
    get_customer_service,
    get_email_service,
    get_integration_service,
    get_notification_service,
    get_organization_service,
    get_personnel_service,
    get_session_service,
)
from .router import api_router, api_v1_router

__all__ = [
    "api_router",
    "api_v1_router",
    "get_session_service",
    "get_email_service",
    "get_current_user",
    "get_organization_service",
    "get_catalog_service",
    "get_customer_service",
    "get_personnel_service",
    "get_availability_service",
    "get_booking_service",
    "get_notification_service",
    "get_integration_service",
    "get_audit_service",
]
