"""Personnel API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_personnel_service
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


@router.delete("/{personnel_id}", status_code=204)
def delete_personnel(personnel_id: str) -> None:
    """
    Delete / deactivate a personnel member (soft delete).

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.delete("/{personnel_id}/working-hours/{working_hour_id}", status_code=204)
def delete_working_hours(personnel_id: str, working_hour_id: str) -> None:
    """
    Delete a working hours schedule entry for personnel.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.delete("/{personnel_id}/schedule-exceptions/{exception_id}", status_code=204)
def delete_schedule_exception(personnel_id: str, exception_id: str) -> None:
    """
    Delete a schedule exception (vacation / day-off override) for personnel.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.delete("/{personnel_id}/services/{service_id}", status_code=204)
def unassign_service_from_personnel(personnel_id: str, service_id: str) -> None:
    """
    Unassign an offered service from personnel.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")

