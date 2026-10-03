"""Catalog (Services) API v1 endpoints."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_catalog_service, get_optional_user
from api.guards import ADMIN, ensure_same_organization, require_role
from services.auth.models import CurrentUser
from services.catalog.models import OfferedService, ServiceCreate
from services.catalog.service import CatalogService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/services", tags=["services"])


@router.post("", response_model=OfferedService, status_code=201)
def create_service(
    data: ServiceCreate,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: CatalogService = Depends(get_catalog_service),
) -> OfferedService:
    ensure_same_organization(user, data.organization_id)
    return service.create(data)


@router.get("", response_model=Page[OfferedService])
def list_services(
    organization_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser | None = Depends(get_optional_user),
    service: CatalogService = Depends(get_catalog_service),
) -> Page[OfferedService]:
    """Public storefront listing. Signed-in admin/staff are pinned to their own organization."""
    org = str(organization_id) if organization_id else None
    if user is not None and user.organization_id is not None:
        org = user.organization_id
    return service.list_all(organization_id=org, cursor=cursor, limit=limit)


@router.get("/{service_id}", response_model=OfferedService)
def get_service(
    service_id: uuid.UUID,
    service: CatalogService = Depends(get_catalog_service),
) -> OfferedService:
    return service.get(str(service_id))


@router.delete("/{service_id}", status_code=204)
def delete_service(
    service_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(ADMIN)),
) -> None:
    """
    Delete / deactivate an offered service (soft delete).

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")

