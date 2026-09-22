"""Audit API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.v1.dependencies import get_audit_service
from services.audit.models import AuditEntry
from services.audit.service import AuditService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=Page[AuditEntry])
def list_audit_entries(
    organization_id: str | None = None,
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: AuditService = Depends(get_audit_service),
) -> Page[AuditEntry]:
    return service.list_all(
        organization_id=organization_id, cursor=cursor, limit=limit
    )
