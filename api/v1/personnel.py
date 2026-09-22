"""Personnel API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.v1.dependencies import get_personnel_service
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page
from services.personnel.models import Personnel, PersonnelCreate
from services.personnel.service import PersonnelService

router = APIRouter(prefix="/personnel", tags=["personnel"])


@router.post("", response_model=Personnel, status_code=201)
def create_personnel(
    data: PersonnelCreate,
    service: PersonnelService = Depends(get_personnel_service),
) -> Personnel:
    return service.create(data)


@router.get("", response_model=Page[Personnel])
def list_personnel(
    organization_id: str | None = None,
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: PersonnelService = Depends(get_personnel_service),
) -> Page[Personnel]:
    return service.list_all(organization_id=organization_id, cursor=cursor, limit=limit)


@router.get("/{personnel_id}", response_model=Personnel)
def get_personnel(
    personnel_id: str,
    service: PersonnelService = Depends(get_personnel_service),
) -> Personnel:
    return service.get(personnel_id)
