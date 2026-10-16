"""Audit API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.dependencies import get_audit_service
from api.guards import ADMIN, require_role, tenant_id
from services.audit.base import AbstractAuditService
from services.audit.models import AuditEntry
from services.auth.models import CurrentUser
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=Page[AuditEntry])
def list_audit_entries(
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractAuditService = Depends(get_audit_service),
) -> Page[AuditEntry]:
    return service.list_all(
        organization_id=tenant_id(user), cursor=cursor, limit=limit
    )
