"""Rate limiting (slowapi + limits).

* ``limiter`` provides the stricter per-endpoint limits via ``@limiter.limit(...)``
  (endpoints must accept ``request: Request``).
* ``enforce_default_limit`` is a global per-IP limit invoked from the HTTP middleware
  in ``main`` (not an app-level ``Depends`` — that breaks WebSocket upgrades).
  slowapi's ``default_limits`` + ``SlowAPIMiddleware`` cannot be used: the middleware
  resolves handlers through ``route.endpoint``, which newer FastAPI versions hide
  behind ``_IncludedRouter``, so it silently skips every route.
* ``hit_login_email_limit`` is a second, per-account bucket for ``/auth/login`` so
  that one account cannot be brute-forced from many IP addresses.

Client IP: behind a reverse proxy ``get_remote_address`` would return the proxy's
address. Run uvicorn with ``--proxy-headers`` and ``FORWARDED_ALLOW_IPS=<proxy ip>``
so ``X-Forwarded-For`` is honoured **only** when it comes from the trusted proxy.

Storage: ``memory://`` counts per worker process — keep a single worker or set
``RATE_LIMIT_STORAGE_URI`` to Redis in production.

Local development: when ``DEVELOPMENT_MODE`` is on (and ``APP_ENV`` is not
production), all rate limits are disabled so login lockouts do not block iteration.
"""
from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse
from limits import parse
from limits.storage import storage_from_string
from limits.strategies import FixedWindowRateLimiter
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from core.config import settings

# Skip throttling in development_mode so failed local logins cannot lock an account
# for an hour (LOGIN_PER_EMAIL). Production always keeps RATE_LIMIT_ENABLED as-is.
_rate_limits_on = settings.rate_limit_enabled and not settings.is_development_mode

limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=settings.rate_limit_storage_uri,
    enabled=_rate_limits_on,
)

# Buckets that are not decorator-based share one storage/strategy of our own.
_storage = storage_from_string(settings.rate_limit_storage_uri)
_strategy = FixedWindowRateLimiter(_storage)

LOGIN_PER_IP = "5/minute"
LOGIN_PER_EMAIL = "10/hour"
FORGOT_PASSWORD = "3/minute"
REGISTER = "10/minute"

_login_email_item = parse(LOGIN_PER_EMAIL)
_default_item = parse(settings.rate_limit_default)


class TooManyRequestsError(Exception):
    """Raised by manual (non-decorator) limit checks."""

    def __init__(self, retry_after: int) -> None:
        super().__init__("Rate limit exceeded")
        self.retry_after = retry_after


def hit_login_email_limit(email: str) -> None:
    """Count a login attempt for *email*; raise ``TooManyRequestsError`` over the limit."""
    if not limiter.enabled:
        return
    if not _strategy.hit(_login_email_item, "login-email", email):
        raise TooManyRequestsError(retry_after=_login_email_item.get_expiry())


def enforce_default_limit(request: Request) -> None:
    """Global per-IP request limit (call from HTTP middleware only)."""
    if not limiter.enabled:
        return
    if not _strategy.hit(_default_item, "default", get_remote_address(request)):
        raise TooManyRequestsError(retry_after=_default_item.get_expiry())


def reset_rate_limits() -> None:
    """Clear every counter (used by tests)."""
    limiter.reset()
    _storage.reset()


def _too_many(retry_after: int) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests. Please try again later."},
        headers={"Retry-After": str(max(1, retry_after))},
    )


def handle_rate_limit_exceeded(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    retry_after = exc.limit.limit.get_expiry() if exc.limit is not None else 60
    return _too_many(int(retry_after))


def handle_too_many_requests(request: Request, exc: TooManyRequestsError) -> JSONResponse:
    return _too_many(exc.retry_after)
