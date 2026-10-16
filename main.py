"""On Time API entrypoint.

AI Result is served by the REST API (``/api/v1/ai/...``): the client uploads a photo,
queues a generation and polls for the result. There is no live stream.
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi.errors import RateLimitExceeded

from api.errors import register_error_handlers
from api.middleware import request_context
from api.router import api_v1_router
from container import build_services, default_adapters
from core.config import settings
from core.rate_limit import (
    TooManyRequestsError,
    handle_rate_limit_exceeded,
    handle_too_many_requests,
    limiter,
)
from services.email.smtp import SmtpEmailSender
from services.logging import configure_logging, get_logger

# Configure structured logging before application setup
configure_logging()
log = get_logger(__name__)


def create_app() -> FastAPI:
    app = _new_app()
    # Rate limiting: per endpoint via @limiter.limit, globally in the HTTP middleware.
    app.state.limiter = limiter
    for error, handler in (
        (RateLimitExceeded, handle_rate_limit_exceeded),
        (TooManyRequestsError, handle_too_many_requests),
    ):
        app.add_exception_handler(error, handler)  # type: ignore[arg-type]
    _allow_frontend(app)
    app.middleware("http")(request_context)
    register_error_handlers(app)
    # Services come from the shared composition root. Domain events are NOT dispatched
    # here: they sit in the transactional outbox and the worker delivers them.
    app.state.services = build_services(SmtpEmailSender(), default_adapters())
    app.include_router(api_v1_router, prefix="/api/v1")
    log.info("application.initialized", version="0.1.0")
    return app


def _allow_frontend(app: FastAPI) -> None:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


def _new_app() -> FastAPI:
    # The full API map is not published in production.
    hidden = settings.is_production
    return FastAPI(
        title="On Time Scheduling Backend",
        version="0.1.0",
        description="Scalable appointment scheduling engine (OOP, SOLID, ACID).",
        docs_url=None if hidden else "/docs",
        redoc_url=None if hidden else "/redoc",
        openapi_url=None if hidden else "/openapi.json",
    )


app = create_app()
