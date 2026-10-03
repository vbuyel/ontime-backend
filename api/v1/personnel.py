"""Personnel API v1 endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_optional_user, get_personnel_service
from api.guards import ADMIN, ensure_same_organization, require_role
from services.auth.models import CurrentUser
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page
from services.personnel.models import Personnel, PersonnelCreate
from services.personnel.service import PersonnelService

router = APIRouter(prefix="/personnel", tags=["personnel"])


@router.post("", response_model=Personnel, status_code=201)
def create_personnel(
    data: PersonnelCreate,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: PersonnelService = Depends(get_personnel_service),
) -> Personnel:
    ensure_same_organization(user, data.organization_id)
    return service.create(data)


@router.get("", response_model=Page[Personnel])
def list_personnel(
    organization_id: str | None = None,
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser | None = Depends(get_optional_user),
    service: PersonnelService = Depends(get_personnel_service),
) -> Page[Personnel]:
    """Public storefront listing. Signed-in admin/staff are pinned to their own organization."""
    if user is not None and user.organization_id is not None:
        organization_id = user.organization_id
    return service.list_all(organization_id=organization_id, cursor=cursor, limit=limit)


@router.get("/{personnel_id}", response_model=Personnel)
def get_personnel(
    personnel_id: str,
    service: PersonnelService = Depends(get_personnel_service),
) -> Personnel:
    return service.get(personnel_id)


@router.delete("/{personnel_id}", status_code=204)
def delete_personnel(
    personnel_id: str,
    user: CurrentUser = Depends(require_role(ADMIN)),
) -> None:
    """
    Delete / deactivate a personnel member (soft delete).

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.delete("/{personnel_id}/working-hours/{working_hour_id}", status_code=204)
def delete_working_hours(
    personnel_id: str,
    working_hour_id: str,
    user: CurrentUser = Depends(require_role(ADMIN)),
) -> None:
    """
    Delete a working hours schedule entry for personnel.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.delete("/{personnel_id}/schedule-exceptions/{exception_id}", status_code=204)
def delete_schedule_exception(
    personnel_id: str,
    exception_id: str,
    user: CurrentUser = Depends(require_role(ADMIN)),
) -> None:
    """
    Delete a schedule exception (vacation / day-off override) for personnel.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")


@router.delete("/{personnel_id}/services/{service_id}", status_code=204)
def unassign_service_from_personnel(
    personnel_id: str,
    service_id: str,
    user: CurrentUser = Depends(require_role(ADMIN)),
) -> None:
    """
    Unassign an offered service from personnel.

    NOTE: This endpoint has no realization yet.
    """
    raise HTTPException(status_code=501, detail="Endpoint has no realization yet")

