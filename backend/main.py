from datetime import datetime

from fastapi import FastAPI

from backend.services.audit import AuditService, build_router as audit_router
from backend.services.availability import (
    AvailabilityService,
    Slot,
    build_router as availability_router,
)
from backend.services.bookings import BookingService, build_router as booking_router
from backend.services.catalog import CatalogService, build_router as catalog_router
from backend.services.customers import CustomerService, build_router as customer_router
from backend.services.integrations import (
    IntegrationService,
    build_router as integration_router,
)
from backend.services.notifications import (
    NotificationService,
    build_router as notification_router,
)
from backend.services.organizations import (
    OrganizationService,
    build_router as organization_router,
)
from backend.services.personnel import PersonnelService, build_router as personnel_router
from backend.services.shared import EventBus


def create_app() -> FastAPI:
    app = FastAPI(title="Scheduling Backend", version="0.1.0")
    events = EventBus()
    organizations = OrganizationService()
    catalog = CatalogService(organizations)
    customers = CustomerService(organizations)
    personnel = PersonnelService(organizations)

    availability: AvailabilityService

    def validate_slot(service_id: str, resource_id: str, start: datetime) -> Slot:
        return availability.require_slot(service_id, resource_id, start)

    bookings = BookingService(catalog, customers, personnel, events, validate_slot)
    availability = AvailabilityService(catalog, personnel, bookings.is_occupied)
    notifications = NotificationService()
    integrations = IntegrationService()
    audit = AuditService()

    booking_events = (
        "booking.held",
        "booking.confirmed",
        "booking.rescheduled",
        "booking.cancelled",
        "booking.completed",
    )
    for event_name in booking_events:
        events.subscribe(event_name, notifications.handle)
        events.subscribe(event_name, integrations.handle)
        events.subscribe(event_name, audit.handle)

    for router in (
        organization_router(organizations),
        catalog_router(catalog),
        customer_router(customers),
        personnel_router(personnel),
        availability_router(availability),
        booking_router(bookings),
        notification_router(notifications),
        integration_router(integrations),
        audit_router(audit),
    ):
        app.include_router(router)

    app.state.services = {
        "organizations": organizations,
        "catalog": catalog,
        "customers": customers,
        "personnel": personnel,
        "availability": availability,
        "bookings": bookings,
        "notifications": notifications,
        "integrations": integrations,
        "audit": audit,
    }

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
