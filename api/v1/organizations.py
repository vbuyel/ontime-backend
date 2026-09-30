"""Organization API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_organization_service
from services.organizations.models import Organization, OrganizationCreate
from services.organizations.service import OrganizationService
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.post("", response_model=Organization, status_code=201)
def create_organization(
    data: OrganizationCreate,
    service: OrganizationService = Depends(get_organization_service),
) -> Organization:
    return service.create(data)


@router.get("", response_model=Page[Organization])
def list_organizations(
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: OrganizationService = Depends(get_organization_service),
) -> Page[Organization]:
    return service.list_all(cursor=cursor, limit=limit)


@router.get("/{organization_id}", response_model=Organization)
def get_organization(
    organization_id: str,
    service: OrganizationService = Depends(get_organization_service),
) -> Organization:
    return service.get(organization_id)


@router.delete("/{organization_id}", status_code=204)
def delete_organization(organization_id: str) -> None:
    """
    Delete an organization and cascade delete all its associated data (personnel, services, bookings).

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")

