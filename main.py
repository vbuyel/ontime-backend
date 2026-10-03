import uuid
from datetime import datetime, timedelta

import structlog
from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded

from api.router import api_v1_router
from core.config import settings
from core.rate_limit import (
    TooManyRequestsError,
    enforce_default_limit,
    handle_rate_limit_exceeded,
    handle_too_many_requests,
    limiter,
)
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
    SqlUserRepository,
)
from services.audit import AuditService
from services.auth import AuthService
from services.availability import AvailabilityService, Slot
from services.bookings import BookingService
from services.catalog import CatalogService
from services.customers import CustomerService
from services.email import EmailService
from services.email.smtp import SmtpEmailSender
from services.exceptions import (
    AuthenticationError,
    ConflictError,
    DomainError,
    NotFoundError,
    PermissionDeniedError,
    SlotConflictError,
    StateTransitionError,
)
from services.exceptions import (
    ValidationError as DomainValidationError,
)
from services.integrations import IntegrationService
from services.logging import configure_logging, get_logger
from services.notifications import NotificationService
from services.organizations import OrganizationService
from services.personnel import PersonnelService
from services.shared import EventBus

# Configure structured logging before application setup
configure_logging()
log = get_logger(__name__)


def create_app() -> FastAPI:
    app = FastAPI(
        title="On Time Scheduling Backend",
        version="0.1.0",
        description="Scalable appointment scheduling engine adhering to OOP, SOLID, and ACID principles.",
        docs_url="/docs",
        openapi_url="/openapi.json",
        dependencies=[Depends(enforce_default_limit)],
    )

    # ------------------------------------------------------------------
    # Rate limiting (per-endpoint limits are decorators; the global one is a dependency)
    # ------------------------------------------------------------------
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, handle_rate_limit_exceeded)  # type: ignore[arg-type]
    app.add_exception_handler(TooManyRequestsError, handle_too_many_requests)  # type: ignore[arg-type]

    # ------------------------------------------------------------------
    # CORS Middleware
    # ------------------------------------------------------------------
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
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
    @app.exception_handler(AuthenticationError)
    async def handle_authentication_error(request: Request, exc: AuthenticationError):
        return JSONResponse(
            status_code=401,
            content={"detail": str(exc)},
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.exception_handler(PermissionDeniedError)
    async def handle_permission_denied_error(request: Request, exc: PermissionDeniedError):
        return JSONResponse(status_code=403, content={"detail": str(exc)})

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
    user_repo = SqlUserRepository(SessionFactory)

    # ------------------------------------------------------------------
    # Services — receive repositories via constructor (DIP / SRP).
    # ------------------------------------------------------------------
    events = EventBus()
    organizations = OrganizationService(org_repo)
    catalog = CatalogService(organizations, svc_repo)
    personnel = PersonnelService(organizations, pers_repo)
    customers = CustomerService(cust_repo)
    auth = AuthService(user_repo, personnel)
    email_sender = SmtpEmailSender()
    email = EmailService(email_sender)

    availability: AvailabilityService

    def validate_slot(
        service_id: str,
        personnel_id: str,
        start: datetime,
        *,
        exclude_booking_id: str | None = None,
    ) -> Slot:
        return availability.require_slot(
            service_id, personnel_id, start, exclude_booking_id=exclude_booking_id
        )

    bookings = BookingService(
        catalog=catalog,
        customers=customers,
        personnel=personnel,
        events=events,
        validate_slot=validate_slot,
        store=booking_repo,
        hold_ttl=timedelta(minutes=settings.booking_hold_ttl_minutes),
    )
    availability = AvailabilityService(
        catalog,
        personnel,
        organizations,
        bookings.get_occupied_intervals,
    )
    notifications = NotificationService(
        notif_repo,
        email_service=email,
        bookings=bookings,
        customers=customers,
        catalog=catalog,
        personnel=personnel,
        organizations=organizations,
    )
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
        "booking.no_show",
    )
    for event_name in booking_events:
        events.subscribe(event_name, notifications.handle)
        events.subscribe(event_name, integrations.handle)
        events.subscribe(event_name, audit.handle)

    # Store domain services in state for FastAPI Depends() injection in api/v1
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
        "auth": auth,
        "email": email,
    }

    # ------------------------------------------------------------------
    # Mount Unified API v1 Router
    # ------------------------------------------------------------------
    app.include_router(api_v1_router, prefix="/api/v1")

    log.info("application.initialized", version="0.1.0")
    return app


app = create_app()
