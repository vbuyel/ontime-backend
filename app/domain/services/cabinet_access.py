from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.domain.entities import Location, Organization, Staff, User, manager_locations, staff_locations
from app.domain.errors import Forbidden


def user_organization(user: User) -> Organization:
    organization = user.organization
    if organization is None:
        raise Forbidden("Пользователь не привязан к организации")
    return organization


def visible_locations(user: User, organization: Organization) -> Select[tuple[Location]]:
    query = select(Location).where(Location.organization_id == organization.id, Location.is_active)
    if user.role == "manager":
        query = query.join(manager_locations).where(manager_locations.c.manager_id == user.id)
    if user.role == "master":
        query = query.join(staff_locations).join(Staff).where(Staff.user_id == user.id, Staff.is_active)
    return query.order_by(Location.id)


class CabinetAccess:
    def __init__(self, user: User, session: Session) -> None:
        self.user = user
        self.session = session
        self.organization = user_organization(user)

    def require_director(self) -> None:
        if self.user.role != "director":
            raise Forbidden()

    def locations(self) -> list[Location]:
        return list(self.session.scalars(visible_locations(self.user, self.organization)))

    def location_ids(self) -> list[int]:
        return [location.id for location in self.locations()]

    def scoped_location_ids(self, location_id: int | None = None) -> list[int]:
        location_ids = self.location_ids()
        if location_id is None:
            return location_ids
        if location_id not in location_ids:
            raise Forbidden("Нет доступа к этой точке")
        return [location_id]
