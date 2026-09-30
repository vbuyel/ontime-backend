"""Catalog (Services) API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_catalog_service
from services.catalog.models import OfferedService, ServiceCreate
from services.catalog.service import CatalogService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/services", tags=["services"])


@router.post("", response_model=OfferedService, status_code=201)
def create_service(
    data: ServiceCreate,
    service: CatalogService = Depends(get_catalog_service),
) -> OfferedService:
    return service.create(data)


@router.get("", response_model=Page[OfferedService])
def list_services(
    organization_id: str | None = None,
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: CatalogService = Depends(get_catalog_service),
) -> Page[OfferedService]:
    return service.list_all(organization_id=organization_id, cursor=cursor, limit=limit)


@router.get("/{service_id}", response_model=OfferedService)
def get_service(
    service_id: str,
    service: CatalogService = Depends(get_catalog_service),
) -> OfferedService:
    return service.get(service_id)


@router.delete("/{service_id}", status_code=204)
def delete_service(service_id: str) -> None:
    """
    Delete / deactivate an offered service (soft delete).

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")

