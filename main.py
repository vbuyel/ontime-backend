"""On Time API entrypoint.

AI Camera live stream is always mounted:

  WS  /stream?ticket=… — frontend AI Camera (``image`` + ``prompt`` JSON); the ticket
                         comes from ``POST /api/v1/ai/camera-ticket`` (customers)
  GET /camera/health   — pipeline mode (passthrough | styled)

Styled frames need the optional dependency group:

  uv sync --group realtime-camera
  export GOOGLE_API_KEY=...   # optional Gemini prompt enrichment

Frontend default: ``ws://localhost:8000/stream``
  (or ``VITE_AI_CAMERA_WS_URL``).
"""
from __future__ import annotations

import re
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded

from api.router import api_v1_router
from container import build_services, default_adapters
from core.config import settings
from core.rate_limit import (
    TooManyRequestsError,
    enforce_default_limit,
    handle_rate_limit_exceeded,
    handle_too_many_requests,
    limiter,
)
from realtime_camera import camera_lifespan, register_realtime_camera
from services.email.smtp import SmtpEmailSender
from services.exceptions import (
    AuthenticationError,
    ConflictError,
    DomainError,
    ExternalServiceError,
    NotFoundError,
    PaymentRequiredError,
    PermissionDeniedError,
    QuotaExceededError,
    SlotConflictError,
    StateTransitionError,
)
from services.exceptions import (
    ValidationError as DomainValidationError,
)
from services.logging import configure_logging, get_logger

# Configure structured logging before application setup
configure_logging()
log = get_logger(__name__)

_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with camera_lifespan(app):
            yield

    app = FastAPI(
        title="On Time Scheduling Backend",
        version="0.1.0",
        description="Scalable appointment scheduling engine adhering to OOP, SOLID, and ACID principles.",
        # The full API map is not published in production.
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )

    # ------------------------------------------------------------------
    # Rate limiting (per-endpoint via @limiter.limit; global via HTTP middleware).
    # Must NOT be an app-level Depends — that breaks WebSocket upgrades (/stream)
    # because Request is not injected into WS dependency resolution.
    # ------------------------------------------------------------------
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, handle_rate_limit_exceeded)  # type: ignore[arg-type]
    app.add_exception_handler(TooManyRequestsError, handle_too_many_requests)  # type: ignore[arg-type]

    # ------------------------------------------------------------------
    # CORS Middleware (HTTP). It does not apply to the WebSocket upgrade: /stream
    # is protected by its own short-lived ticket instead.
    # ------------------------------------------------------------------
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------
    # Request Correlation, Structured Logging, Global Rate Limit (HTTP only)
    # ------------------------------------------------------------------
    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        # A client-supplied id is echoed into logs and headers: accept only a plain token.
        request_id = request.headers.get("X-Request-ID", "")
        if not _REQUEST_ID_RE.fullmatch(request_id):
            request_id = str(uuid.uuid4())
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
        )

        try:
            enforce_default_limit(request)
        except TooManyRequestsError as exc:
            return handle_too_many_requests(request, exc)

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

    @app.exception_handler(PaymentRequiredError)
    async def handle_payment_required(request: Request, exc: PaymentRequiredError):
        return JSONResponse(status_code=402, content={"detail": str(exc)})

    @app.exception_handler(QuotaExceededError)
    async def handle_quota_exceeded(request: Request, exc: QuotaExceededError):
        return JSONResponse(status_code=429, content={"detail": str(exc)})

    @app.exception_handler(ExternalServiceError)
    async def handle_external_service_error(request: Request, exc: ExternalServiceError):
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(DomainValidationError)
    async def handle_validation_error(request: Request, exc: DomainValidationError):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(DomainError)
    async def handle_domain_error(request: Request, exc: DomainError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    # ------------------------------------------------------------------
    # Services are wired in the shared composition root (``container``). Domain events
    # are NOT dispatched here: they sit in the transactional outbox and are delivered
    # by the worker process (``python -m workers``).
    # ------------------------------------------------------------------
    services = build_services(SmtpEmailSender(), default_adapters())

    # Store domain services in state for FastAPI Depends() injection in api/v1
    app.state.services = services

    # ------------------------------------------------------------------
    # Mount Unified API v1 Router
    # ------------------------------------------------------------------
    app.include_router(api_v1_router, prefix="/api/v1")

    # AI Camera WebSocket — same origin/port as REST (ws://localhost:8000/stream)
    register_realtime_camera(app)

    log.info("application.initialized", version="0.1.0")
    return app


app = create_app()
