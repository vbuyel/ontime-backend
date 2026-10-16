"""HTTP middleware: request correlation, structured logging context, global rate limit."""
from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable

import structlog
from fastapi import Request, Response

from core.rate_limit import TooManyRequestsError, enforce_default_limit, handle_too_many_requests

_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


def request_id_of(request: Request) -> str:
    """A client-supplied id is echoed into logs and headers: accept only a plain token."""
    request_id = request.headers.get("X-Request-ID", "")
    return request_id if _REQUEST_ID_RE.fullmatch(request_id) else str(uuid.uuid4())


async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = request_id_of(request)
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(
        request_id=request_id, method=request.method, path=request.url.path
    )
    try:
        enforce_default_limit(request)
    except TooManyRequestsError as exc:
        return handle_too_many_requests(request, exc)
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response
