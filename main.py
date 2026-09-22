import os
import uuid
from datetime import datetime

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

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
from services.exceptions import (
    ConflictError,
    DomainError,
    NotFoundError,
    SlotConflictError,
    StateTransitionError,
    ValidationError as DomainValidationError,
)
from services.integrations import (
    IntegrationService,
    build_router as integration_router,
)
from services.logging import configure_logging, get_logger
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

# Configure structured logging before application setup
configure_logging()
log = get_logger(__name__)


def create_app() -> FastAPI:
    app = FastAPI(
        title="Market View Scheduling Backend",
        version="0.1.0",
        description="Scalable appointment scheduling engine adhering to OOP, SOLID, and ACID principles.",
        docs_url="/docs",
        openapi_url="/openapi.json",
    )

    # ------------------------------------------------------------------
    # CORS Middleware
    # ------------------------------------------------------------------
    origins_raw = os.getenv("CORS_ORIGINS", "*")
    origins = [o.strip() for o in origins_raw.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------
    # Request Correlation & Structured Logging Middleware
    # ------------------------------------------------------------------
    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
        )

        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    # ------------------------------------------------------------------
    # Global Domain Exception Handlers (Translates Domain -> HTTP)
    # ------------------------------------------------------------------
    @app.exception_handler(NotFoundError)
    async def handle_not_found_error(request: Request, exc: NotFoundError):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(SlotConflictError)
    async def handle_slot_conflict_error(request: Request, exc: SlotConflictError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(StateTransitionError)
    async def handle_state_transition_error(request: Request, exc: StateTransitionError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(ConflictError)
    async def handle_conflict_error(request: Request, exc: ConflictError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(DomainValidationError)
    async def handle_validation_error(request: Request, exc: DomainValidationError):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(DomainError)
    async def handle_domain_error(request: Request, exc: DomainError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    # ------------------------------------------------------------------
    # Repositories — each receives the shared SessionFactory (DIP).
    # Concrete SQL implementations injected here; services depend on Protocols.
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
    # Services — receive repositories via constructor (DIP / SRP).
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
    # Event subscriptions (booking events fan out asynchronously to secondary modules).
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
    # Routers mounted under /api/v1 (and backwards compatible root mount)
    # ------------------------------------------------------------------
    routers = (
        organization_router(organizations),
        catalog_router(catalog),
        customer_router(customers),
        personnel_router(personnel),
        availability_router(availability),
        booking_router(bookings),
        notification_router(notifications),
        integration_router(integrations),
        audit_router(audit),
    )

    for router in routers:
        # Mount with /api/v1 prefix
        app.include_router(router, prefix="/api/v1")
        # Also mount without prefix for backward compatibility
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
    @app.get("/api/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "timestamp": datetime.utcnow().isoformat() + "Z"}

    log.info("application.initialized", version="0.1.0")
    return app


app = create_app()
