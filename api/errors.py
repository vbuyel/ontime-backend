"""Domain errors -> HTTP responses. Add a row to ``STATUS_BY_ERROR`` for a new error type."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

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
from services.exceptions import ValidationError as DomainValidationError

STATUS_BY_ERROR: dict[type[DomainError], int] = {
    AuthenticationError: 401,
    PaymentRequiredError: 402,
    PermissionDeniedError: 403,
    NotFoundError: 404,
    SlotConflictError: 409,
    StateTransitionError: 409,
    ConflictError: 409,
    DomainValidationError: 422,
    QuotaExceededError: 429,
    ExternalServiceError: 502,
    DomainError: 400,
}


def status_for(exc: DomainError) -> int:
    """The status of the most specific registered class of *exc*."""
    return next(STATUS_BY_ERROR[cls] for cls in type(exc).__mro__ if cls in STATUS_BY_ERROR)


async def handle_domain_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    status = status_for(exc)
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse(status_code=status, content={"detail": str(exc)}, headers=headers)


def register_error_handlers(app: FastAPI) -> None:
    for error in STATUS_BY_ERROR:
        app.add_exception_handler(error, handle_domain_error)
