from datetime import datetime

from fastapi import FastAPI

from database import (
    SessionFactory,
    SqlAuditRepository,
    SqlBookingRepository,
    SqlCalendarSyncRepository,
    SqlCustomerRepository,
    SqlNotificationRepository,
    SqlOrganizationRepository,
    SqlPersonnelRepository,
    SqlServiceRepository,
)
from services.audit import AuditService, build_router as audit_router
from services.availability import (
    AvailabilityService,
    Slot,
    build_router as availability_router,
)
from services.bookings import BookingService, build_router as booking_router
from services.catalog import CatalogService, build_router as catalog_router
from services.customers import CustomerService, build_router as customer_router
from services.integrations import (
    IntegrationService,
    build_router as integration_router,
)
from services.notifications import (
    NotificationService,
    build_router as notification_router,
)
from services.organizations import (
    OrganizationService,
    build_router as organization_router,
)
from services.personnel import PersonnelService, build_router as personnel_router
from services.shared import EventBus


def create_app() -> FastAPI:
    app = FastAPI(title="Scheduling Backend", version="0.1.0")

    # ------------------------------------------------------------------
    # Repositories — each receives the shared SessionFactory (DIP).
    # The concrete SQL implementation is injected here so services never
    # import from the database package (dependency flows inward only).
    # ------------------------------------------------------------------
    org_repo = SqlOrganizationRepository(SessionFactory)
    svc_repo = SqlServiceRepository(SessionFactory)
    cust_repo = SqlCustomerRepository(SessionFactory)
    pers_repo = SqlPersonnelRepository(SessionFactory)
    booking_repo = SqlBookingRepository(SessionFactory)
    notif_repo = SqlNotificationRepository(SessionFactory)
    cal_repo = SqlCalendarSyncRepository(SessionFactory)
    audit_repo = SqlAuditRepository(SessionFactory)

    # ------------------------------------------------------------------
    # Services — receive repositories (not the DB) via constructor.
    # ------------------------------------------------------------------
    events = EventBus()
    organizations = OrganizationService(org_repo)
    catalog = CatalogService(organizations, svc_repo)
    personnel = PersonnelService(organizations, pers_repo)
    customers = CustomerService(cust_repo)

    availability: AvailabilityService

    def validate_slot(service_id: str, resource_id: str, start: datetime) -> Slot:
        return availability.require_slot(service_id, resource_id, start)

    bookings = BookingService(
        catalog=catalog,
        customers=customers,
        personnel=personnel,
        events=events,
        validate_slot=validate_slot,
        store=booking_repo,
    )
    availability = AvailabilityService(catalog, personnel, bookings.is_occupied)
    notifications = NotificationService(notif_repo)
    integrations = IntegrationService(cal_repo)
    audit = AuditService(audit_repo)

    # ------------------------------------------------------------------
    # Event subscriptions (booking events fan out to secondary modules).
    # ------------------------------------------------------------------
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

    # ------------------------------------------------------------------
    # Routers
    # ------------------------------------------------------------------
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
