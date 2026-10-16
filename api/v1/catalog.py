"""Catalog (Services) API v1 endpoints."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query

from api.dependencies import get_catalog_service, get_optional_user
from api.guards import ADMIN, ensure_same_organization, require_role
from services.auth.models import CurrentUser
from services.catalog.base import AbstractCatalogService
from services.catalog.models import OfferedService, ServiceCreate, ServiceUpdate
from services.exceptions import NotFoundError
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/services", tags=["services"])


@router.post("", response_model=OfferedService, status_code=201)
def create_service(
    data: ServiceCreate,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractCatalogService = Depends(get_catalog_service),
) -> OfferedService:
    ensure_same_organization(user, data.organization_id)
    return service.create(data)


@router.get("", response_model=Page[OfferedService])
def list_services(
    organization_id: uuid.UUID | None = None,
    active: bool | None = None,
    q: str | None = Query(default=None, max_length=100, description="Substring of the name"),
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser | None = Depends(get_optional_user),
    service: AbstractCatalogService = Depends(get_catalog_service),
) -> Page[OfferedService]:
    """Public storefront listing. Signed-in admin/staff are pinned to their own organization.

    Filters: ``active`` (true/false) and ``q`` (case-insensitive substring of the name).
    Deleted services are never listed.
    """
    org = str(organization_id) if organization_id else None
    if user is not None and user.organization_id is not None:
        org = user.organization_id
    return service.list_all(organization_id=org, cursor=cursor, limit=limit, active=active, q=q)


@router.get("/{service_id}", response_model=OfferedService)
def get_service(
    service_id: uuid.UUID,
    service: AbstractCatalogService = Depends(get_catalog_service),
) -> OfferedService:
    return service.get(str(service_id))


def _own_service(service: AbstractCatalogService, user: CurrentUser, service_id: uuid.UUID) -> str:
    """404 unless the service belongs to the caller's organization."""
    offered = service.get(str(service_id))
    if offered.organization_id != user.organization_id:
        raise NotFoundError("Service not found")
    return offered.id


@router.patch("/{service_id}", response_model=OfferedService)
def update_service(
    service_id: uuid.UUID,
    data: ServiceUpdate,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractCatalogService = Depends(get_catalog_service),
) -> OfferedService:
    """Partial update. A new ``cost`` / ``duration_minutes`` bumps ``version``.

    A new duration also applies to the *future* live bookings of the service (their end
    time moves; their price snapshot does not). 409 if that makes one of them overlap the
    next booking of its master.
    """
    sid = _own_service(service, user, service_id)
    return service.update(sid, data.changes())


@router.delete("/{service_id}", status_code=204)
def delete_service(
    service_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractCatalogService = Depends(get_catalog_service),
) -> None:
    """Retire a service (soft delete): no new bookings, existing ones and history stay."""
    sid = _own_service(service, user, service_id)
    service.delete(sid)
