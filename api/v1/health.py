"""Health check API endpoint."""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "version": "v1",
        "timestamp": datetime.now(UTC).isoformat(),
    }
