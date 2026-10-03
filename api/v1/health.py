"""Health check API endpoints.

* ``/health/live``  — liveness: the process answers; touches no dependency, so an
  orchestrator never restarts a healthy process because the database is down.
* ``/health/ready`` — readiness: the database answers ``SELECT 1`` within the timeout,
  else 503 (stop routing traffic here).
* ``/health``       — kept for existing clients; same as ``live``.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from database.engine import SessionFactory
from services.logging import get_logger

router = APIRouter(tags=["health"])
log = get_logger(__name__)

READINESS_TIMEOUT_SECONDS = 2.0


def _status(status: str) -> dict[str, str]:
    return {"status": status, "version": "v1", "timestamp": datetime.now(UTC).isoformat()}


def _check_database() -> None:
    with SessionFactory() as session:
        session.execute(text("SELECT 1"))


@router.get("/health")
@router.get("/health/live")
def live() -> dict[str, str]:
    return _status("ok")


@router.get("/health/ready")
async def ready() -> JSONResponse:
    try:
        await asyncio.wait_for(asyncio.to_thread(_check_database), READINESS_TIMEOUT_SECONDS)
    except Exception as exc:  # timeout, connection refused, auth failure, ...
        log.error("health.not_ready", error=type(exc).__name__)
        body = _status("unavailable")
        body["detail"] = "database unavailable"
        return JSONResponse(status_code=503, content=body)
    return JSONResponse(status_code=200, content=_status("ok"))
