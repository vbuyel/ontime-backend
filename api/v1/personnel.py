"""Personnel API v1 endpoints."""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query

from api.dependencies import (
    get_optional_user,
    get_personnel_service,
    get_portfolio_service,
    get_review_service,
)
from api.guards import ADMIN, STAFF, ensure_same_organization, require_role, tenant_id
from services.auth.models import CurrentUser
from services.exceptions import NotFoundError
from services.pagination import DEFAULT_LIMIT, MAX_LIMIT, Page
from services.personnel.base import AbstractPersonnelService
from services.personnel.models import (
    Personnel,
    PersonnelCreate,
    PersonnelServicesReplace,
    PersonnelUpdate,
    ScheduleException,
    ScheduleExceptionCreate,
    WorkingHours,
    WorkingHoursReplace,
)
from services.portfolio.base import AbstractPortfolioService
from services.portfolio.models import (
    PortfolioConfirm,
    PortfolioItem,
    PortfolioPatch,
    UploadRequest,
)
from services.reviews.base import AbstractReviewService
from services.reviews.models import PublicReview

router = APIRouter(prefix="/personnel", tags=["personnel"])


def _own_personnel(
    service: AbstractPersonnelService, user: CurrentUser, personnel_id: uuid.UUID
) -> str:
    """404 unless the master belongs to the caller's organization."""
    member = service.get(str(personnel_id))
    if member.organization_id != tenant_id(user):
        raise NotFoundError("Personnel not found")
    return member.id


def _as_seen_by(person: Personnel, user: CurrentUser | None) -> Personnel:
    """The master's e-mail is for the organization's admin only (the listing is public)."""
    if user is not None and user.role == ADMIN and user.organization_id == person.organization_id:
        return person
    return person.model_copy(update={"email": None})


@router.post("", response_model=Personnel, status_code=201)
def create_personnel(
    data: PersonnelCreate,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> Personnel:
    ensure_same_organization(user, data.organization_id)
    return service.create(data)


@router.get("", response_model=Page[Personnel])
def list_personnel(
    organization_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: CurrentUser | None = Depends(get_optional_user),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> Page[Personnel]:
    """Public storefront listing. Signed-in admin/staff are pinned to their own organization."""
    org = str(organization_id) if organization_id else None
    if user is not None and user.organization_id is not None:
        org = user.organization_id
    page = service.list_all(organization_id=org, cursor=cursor, limit=limit)
    return page.model_copy(update={"items": [_as_seen_by(p, user) for p in page.items]})


@router.get("/{personnel_id}", response_model=Personnel)
def get_personnel(
    personnel_id: uuid.UUID,
    user: CurrentUser | None = Depends(get_optional_user),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> Personnel:
    return _as_seen_by(service.get(str(personnel_id)), user)


@router.patch("/{personnel_id}", response_model=Personnel)
def update_personnel(
    personnel_id: uuid.UUID,
    data: PersonnelUpdate,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> Personnel:
    """Partial update of the master's name / bio / e-mail (``null`` removes the e-mail)."""
    pid = _own_personnel(service, user, personnel_id)
    return service.update(pid, data.changes())


@router.delete("/{personnel_id}", status_code=204)
def delete_personnel(
    personnel_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> None:
    """Retire a master (soft delete); their staff account is disabled.

    409 (listing the bookings) while the master has active future bookings — reschedule
    or cancel them first (open question A.3).
    """
    pid = _own_personnel(service, user, personnel_id)
    service.delete(pid)


@router.put("/{personnel_id}/services", response_model=Personnel)
def replace_personnel_services(
    personnel_id: uuid.UUID,
    data: PersonnelServicesReplace,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> Personnel:
    """Replace the whole set of services the master performs.

    422 for a service outside the organization; 409 if a removed service still has
    active future bookings with this master.
    """
    pid = _own_personnel(service, user, personnel_id)
    return service.replace_services(pid, data.service_ids)


@router.delete("/{personnel_id}/services/{service_id}", status_code=204)
def unassign_service_from_personnel(
    personnel_id: uuid.UUID,
    service_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> None:
    """Stop assigning one service to the master (409 with active future bookings)."""
    pid = _own_personnel(service, user, personnel_id)
    service.remove_service(pid, str(service_id))


@router.get("/{personnel_id}/reviews", response_model=Page[PublicReview])
def list_personnel_reviews(
    personnel_id: uuid.UUID,
    cursor: str | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    personnel: AbstractPersonnelService = Depends(get_personnel_service),
    reviews: AbstractReviewService = Depends(get_review_service),
) -> Page[PublicReview]:
    """Published reviews of a master, newest first (public). The author is a first name."""
    member = personnel.get(str(personnel_id))
    return reviews.list_for_personnel(member.id, cursor=cursor, limit=limit)


# --------------------------------------------------------------- working hours
@router.get("/{personnel_id}/working-hours", response_model=list[WorkingHours])
def list_working_hours(
    personnel_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> list[WorkingHours]:
    pid = _own_personnel(service, user, personnel_id)
    return service.list_working_hours(pid)


@router.put("/{personnel_id}/working-hours", response_model=list[WorkingHours])
def replace_working_hours(
    personnel_id: uuid.UUID,
    data: WorkingHoursReplace,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> list[WorkingHours]:
    """Replace the whole weekly schedule; weekdays that are absent become days off."""
    pid = _own_personnel(service, user, personnel_id)
    return service.replace_working_hours(pid, data)


@router.delete("/{personnel_id}/working-hours/{working_hour_id}", status_code=204)
def delete_working_hours(
    personnel_id: uuid.UUID,
    working_hour_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> None:
    """Delete one weekday entry (that weekday becomes a day off)."""
    pid = _own_personnel(service, user, personnel_id)
    service.delete_working_hours(pid, str(working_hour_id))


# ----------------------------------------------------------- schedule exceptions
@router.post(
    "/{personnel_id}/schedule-exceptions", response_model=ScheduleException, status_code=201
)
def create_schedule_exception(
    personnel_id: uuid.UUID,
    data: ScheduleExceptionCreate,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> ScheduleException:
    """Day off or alternate hours for one date (replaces an existing exception of that date).

    409 when active bookings would end up outside the new schedule.
    """
    pid = _own_personnel(service, user, personnel_id)
    return service.add_schedule_exception(pid, data)


@router.get("/{personnel_id}/schedule-exceptions", response_model=list[ScheduleException])
def list_schedule_exceptions(
    personnel_id: uuid.UUID,
    from_day: date | None = None,
    to_day: date | None = None,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> list[ScheduleException]:
    pid = _own_personnel(service, user, personnel_id)
    return service.list_schedule_exceptions(pid, from_day, to_day)


@router.delete("/{personnel_id}/schedule-exceptions/{exception_id}", status_code=204)
def delete_schedule_exception(
    personnel_id: uuid.UUID,
    exception_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractPersonnelService = Depends(get_personnel_service),
) -> None:
    """Delete a schedule exception (vacation / day-off override) for personnel."""
    pid = _own_personnel(service, user, personnel_id)
    service.delete_schedule_exception(pid, str(exception_id))


# --- Portfolio (5.9) -------------------------------------------------------------------
def _portfolio_owner(
    personnel: AbstractPersonnelService, user: CurrentUser, personnel_id: uuid.UUID
) -> str:
    """Admin: any master of the organization; master: only themselves."""
    pid = _own_personnel(personnel, user, personnel_id)
    if user.role == STAFF and user.personnel_id != pid:
        raise NotFoundError("Personnel not found")
    return pid


@router.post("/{personnel_id}/portfolio/upload-url")
def portfolio_upload_url(
    personnel_id: uuid.UUID,
    data: UploadRequest | None = None,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    personnel: AbstractPersonnelService = Depends(get_personnel_service),
    portfolio: AbstractPortfolioService = Depends(get_portfolio_service),
) -> dict:
    """A presigned POST: the browser uploads straight to object storage (JPEG/PNG, size-capped)."""
    pid = _portfolio_owner(personnel, user, personnel_id)
    return portfolio.upload_url(pid, (data or UploadRequest()).content_type)


@router.post("/{personnel_id}/portfolio", response_model=PortfolioItem, status_code=201)
def portfolio_confirm(
    personnel_id: uuid.UUID,
    data: PortfolioConfirm,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    personnel: AbstractPersonnelService = Depends(get_personnel_service),
    portfolio: AbstractPortfolioService = Depends(get_portfolio_service),
) -> PortfolioItem:
    """Confirm an uploaded file: the type is verified from its bytes and EXIF is removed."""
    pid = _portfolio_owner(personnel, user, personnel_id)
    return portfolio.confirm(pid, data)


@router.get("/{personnel_id}/portfolio", response_model=list[PortfolioItem])
def portfolio_list(
    personnel_id: uuid.UUID,
    portfolio: AbstractPortfolioService = Depends(get_portfolio_service),
) -> list[PortfolioItem]:
    """Public, ordered by ``position``."""
    return portfolio.list_items(str(personnel_id))


@router.patch("/{personnel_id}/portfolio/{item_id}", response_model=PortfolioItem)
def portfolio_update(
    personnel_id: uuid.UUID,
    item_id: str,
    data: PortfolioPatch,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    personnel: AbstractPersonnelService = Depends(get_personnel_service),
    portfolio: AbstractPortfolioService = Depends(get_portfolio_service),
) -> PortfolioItem:
    pid = _portfolio_owner(personnel, user, personnel_id)
    return portfolio.update(pid, item_id, data)


@router.delete("/{personnel_id}/portfolio/{item_id}", status_code=204)
def portfolio_delete(
    personnel_id: uuid.UUID,
    item_id: str,
    user: CurrentUser = Depends(require_role(ADMIN, STAFF)),
    personnel: AbstractPersonnelService = Depends(get_personnel_service),
    portfolio: AbstractPortfolioService = Depends(get_portfolio_service),
) -> None:
    pid = _portfolio_owner(personnel, user, personnel_id)
    portfolio.delete(pid, item_id)
