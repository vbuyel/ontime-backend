"""
Domain exceptions — infrastructure-agnostic error types.

SOLID / DIP: Repositories raise these instead of HTTPException so the
data layer has zero dependency on HTTP concerns. The service layer (or
a FastAPI exception handler) is responsible for translating them to the
appropriate HTTP status codes.

Usage:
    # In a repository:
    raise SlotConflictError("Time slot overlaps an existing booking")

    # In a service or exception handler:
    except SlotConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
"""
from __future__ import annotations


class DomainError(Exception):
    """Base class for all domain-layer exceptions."""


class NotFoundError(DomainError):
    """Raised when a requested resource does not exist."""


class ConflictError(DomainError):
    """Raised when a write operation conflicts with existing state."""


class SlotConflictError(ConflictError):
    """Raised when a booking overlaps an existing active booking."""


class StateTransitionError(ConflictError):
    """Raised when a booking status transition is not permitted."""


class AuthenticationError(DomainError):
    """Raised when credentials/tokens are missing, invalid, expired or revoked (HTTP 401)."""


class PermissionDeniedError(DomainError):
    """Raised when an authenticated actor lacks the rights for an action (HTTP 403)."""


class ValidationError(DomainError):
    """Raised when business-rule validation fails (not schema validation)."""


class PaymentRequiredError(DomainError):
    """Raised when a plan limit / unpaid subscription blocks an action (HTTP 402)."""


class ExternalServiceError(DomainError):
    """Raised when a third-party provider (Stripe, Google, S3...) is unavailable (HTTP 502/503)."""


class QuotaExceededError(DomainError):
    """Raised when a usage quota is exhausted (HTTP 429)."""
