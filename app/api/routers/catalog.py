from collections.abc import Callable

from fastapi import APIRouter, status

from app.api.crud import Scope, crud_router
from app.api.deps import CalendarSyncDep, CatalogDep, CurrentOrg
from app.api.schemas import ServiceIn, ServiceOut, ShareIn, StaffIn, StaffOut
from app.domain.entities import Service, Staff


def org_scope(org: CurrentOrg) -> Scope:
    return {"organization_id": org.id}


def add_calendars(calendars: CalendarSyncDep) -> Callable[[Staff], None]:
    """A new master gets Google calendars right away when Google is connected."""
    return lambda staff: calendars.setup(staff.organization_id)


router = APIRouter()
router.include_router(crud_router(Service, ServiceIn, ServiceOut, "/services", org_scope))
router.include_router(crud_router(Staff, StaffIn, StaffOut, "/staff", org_scope, add_calendars))


@router.put("/staff/{staff_id}/services")
def set_services(staff_id: int, service_ids: set[int], org: CurrentOrg, catalog: CatalogDep) -> StaffOut:
    return StaffOut.model_validate(catalog.set_services(org, staff_id, service_ids))


@router.post("/staff/{staff_id}/share", status_code=status.HTTP_204_NO_CONTENT)
def share_calendars(
    staff_id: int, body: ShareIn, org: CurrentOrg, catalog: CatalogDep, calendars: CalendarSyncDep
) -> None:
    calendars.share(org, catalog.staff(org, staff_id), body.email)
