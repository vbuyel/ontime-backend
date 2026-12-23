from operator import attrgetter

from fastapi import APIRouter, status
from sqlalchemy import Column, any_, delete, insert, select
from sqlalchemy.exc import IntegrityError

from app.api.cabinet_schemas import (
    Id,
    LocationIn,
    LocationOut,
    LocationPatch,
    LocationsIn,
    ManagerIn,
    ManagerListOut,
    ManagerLocationsIn,
    ManagerOut,
    ManagerPatch,
    ManagerStatistics,
)
from app.api.deps import Access, AnalyticsDep, Director
from app.domain import _assignments
from app.domain.entities import Location, Staff, User, manager_locations, staff_locations
from app.domain.errors import Conflict, Forbidden, NotFound
from app.domain.services.analytics import report_range
from app.domain.services.auth import EMAIL_TAKEN, AuthService
from app.domain.services.cabinet_access import CabinetAccess, visible_locations
from app.domain.services.cabinet_analytics import groups, report_rows, totals

router = APIRouter()


def own_location(location_id: int, access: CabinetAccess) -> Location:
    query = select(Location).where(Location.id == location_id, Location.organization_id == access.organization.id)
    location = access.session.scalar(query.with_for_update())
    if location is None:
        raise NotFound("Точка не найдена")
    return location


def own_manager(manager_id: int, access: CabinetAccess) -> User:
    query = select(User).where(
        User.id == manager_id, User.role == "manager", User.member_organization_id == access.organization.id
    )
    manager = access.session.scalar(query.with_for_update())
    if manager is None:
        raise NotFound("Менеджер не найден")
    return manager


def manager_out(manager: User, access: CabinetAccess, location_ids: list[int] | None = None) -> ManagerOut:
    if location_ids is None:
        location_ids = [row.id for row in access.session.scalars(visible_locations(manager, access.organization))]
    return ManagerOut(
        id=manager.id,
        email=manager.email,
        first_name=manager.first_name,
        last_name=manager.last_name,
        is_active=manager.is_active,
        location_ids=location_ids,
    )


def save_manager(access: CabinetAccess) -> None:
    try:
        access.session.flush()
    except IntegrityError as error:
        if getattr(getattr(error.orig, "diag", None), "constraint_name", None) != "uq_users_email":
            raise
        access.session.rollback()
        raise Conflict(EMAIL_TAKEN) from error


def assignment_plan(
    access: CabinetAccess, key: Column[int], member_id: int | None, requested: set[int]
) -> _assignments.Change:
    current = set()
    if member_id is not None:
        current = set(access.session.scalars(select(key.table.c.location_id).where(key == member_id)))
    try:
        return _assignments.plan_change(
            current, requested, set(access.location_ids()), restricted=access.user.role == "manager"
        )
    except _assignments.LocationDenied as error:
        raise Forbidden("Нет доступа к этой точке") from error
    except _assignments.StaffDenied as error:
        raise Forbidden("Нет доступа к этому мастеру") from error


def apply_assignments(access: CabinetAccess, key: Column[int], member_id: int, plan: _assignments.Change) -> None:
    table = key.table
    if removed := plan.remove:
        access.session.execute(delete(table).where(key == member_id, table.c.location_id == any_(removed)))
    if added := plan.add:
        access.session.execute(insert(table), [{key.name: member_id, "location_id": site} for site in added])


@router.get("/locations", response_model=list[LocationOut])
def list_locations(access: Access) -> list[Location]:
    return access.locations()


@router.post("/locations", response_model=LocationOut, status_code=status.HTTP_201_CREATED)
def create_location(body: LocationIn, access: Director) -> Location:
    location = Location(organization_id=access.organization.id, **body.model_dump())
    access.session.add(location)
    access.session.commit()
    return location


@router.patch("/locations/{location_id}", response_model=LocationOut)
def update_location(location_id: Id, body: LocationPatch, access: Director) -> Location:
    location = own_location(location_id, access)
    if not location.is_active:
        raise NotFound("Точка не найдена")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(location, field, value)
    access.session.commit()
    return location


@router.delete("/locations/{location_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_location(location_id: Id, access: Director) -> None:
    location = own_location(location_id, access)
    location.is_active = False
    access.session.commit()


@router.get("/managers")
def list_managers(access: Director, analytics: AnalyticsDep) -> list[ManagerListOut]:
    query = select(User).where(User.member_organization_id == access.organization.id, User.role == "manager")
    links = (
        select(manager_locations.c.manager_id, Location.id)
        .join_from(manager_locations, Location)
        .where(
            manager_locations.c.manager_id.in_(query.with_only_columns(User.id)),
            Location.organization_id == access.organization.id,
            Location.is_active,
        )
    )
    index = _assignments.LocationIndex(access.session.execute(links).all())
    managers = [
        manager_out(manager, access, index.locations_for(manager.id))
        for manager in access.session.scalars(query.order_by(User.id))
    ]
    ids = index.locations()
    dates = report_range("month", analytics.now())
    by_location = groups(report_rows(analytics, access.organization, dates, ids), attrgetter("location_id"))
    result = []
    for manager in managers:
        stats = totals(row for id_ in manager.location_ids for row in by_location.get(id_, ()))
        result.append(
            ManagerListOut(
                **manager.model_dump(),
                statistics=ManagerStatistics(records_month=stats.records, revenue_month=stats.revenue),
            )
        )
    return result


@router.post("/managers", status_code=status.HTTP_201_CREATED)
def create_manager(body: ManagerIn, access: Director) -> ManagerOut:
    key = manager_locations.c.manager_id
    plan = assignment_plan(access, key, None, body.location_ids)
    manager = User(
        email=body.email,
        first_name=body.first_name,
        last_name=body.last_name,
        password_hash=AuthService.hash_password(body.password),
        role="manager",
        member_organization_id=access.organization.id,
    )
    access.session.add(manager)
    save_manager(access)
    apply_assignments(access, key, manager.id, plan)
    access.session.commit()
    return manager_out(manager, access)


@router.patch("/managers/{manager_id}")
def update_manager(manager_id: Id, body: ManagerPatch, access: Director) -> ManagerOut:
    manager = own_manager(manager_id, access)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("is_active", manager.is_active) != manager.is_active or (
        "email" in changes and changes["email"] != manager.email
    ):
        manager.token_version += 1
    for field, value in changes.items():
        setattr(manager, field, value)
    save_manager(access)
    access.session.commit()
    return manager_out(manager, access)


@router.put("/managers/{manager_id}/locations")
def assign_manager(manager_id: Id, body: ManagerLocationsIn, access: Director) -> ManagerOut:
    manager = own_manager(manager_id, access)
    key = manager_locations.c.manager_id
    plan = assignment_plan(access, key, manager.id, body.location_ids)
    apply_assignments(access, key, manager.id, plan)
    access.session.commit()
    return manager_out(manager, access)


@router.delete("/managers/{manager_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_manager(manager_id: Id, access: Director) -> None:
    manager = own_manager(manager_id, access)
    if manager.is_active:
        manager.is_active = False
        manager.token_version += 1
    access.session.commit()


@router.put("/staff/{staff_id}/locations")
def assign_staff(staff_id: Id, body: LocationsIn, access: Access) -> LocationsIn:
    if access.user.role not in ("director", "manager"):
        raise Forbidden()
    staff = access.session.scalar(
        select(Staff.id).where(Staff.id == staff_id, Staff.organization_id == access.organization.id).with_for_update()
    )
    if staff is None:
        raise NotFound("Мастер не найден")
    key = staff_locations.c.staff_id
    plan = assignment_plan(access, key, staff_id, body.location_ids)
    apply_assignments(access, key, staff_id, plan)
    access.session.commit()
    return body
