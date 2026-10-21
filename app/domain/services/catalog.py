from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.entities import Organization, Service, Staff
from app.domain.errors import NotFound


class CatalogService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def service(self, org: Organization, service_id: int) -> Service:
        service = self.session.get(Service, service_id)
        if service is None or service.organization_id != org.id or not service.is_active:
            raise NotFound("Услуга не найдена")
        return service

    def services(self, org: Organization) -> list[Service]:
        return list(self.session.scalars(select(Service).filter_by(organization_id=org.id, is_active=True)))

    def staff(self, org: Organization, staff_id: int) -> Staff:
        staff = self.session.get(Staff, staff_id)
        if staff is None or staff.organization_id != org.id:
            raise NotFound("Мастер не найден")
        return staff

    def performers(self, org: Organization, service_id: int, staff_id: int | None = None) -> list[Staff]:
        """Active masters who perform the service, optionally only that one."""
        query = select(Staff).where(
            Staff.organization_id == org.id, Staff.is_active, Staff.services.any(Service.id == service_id)
        )
        if staff_id is not None:
            query = query.where(Staff.id == staff_id)
        return list(self.session.scalars(query.order_by(Staff.id)))

    def set_services(self, org: Organization, staff_id: int, service_ids: set[int]) -> Staff:
        staff = self.staff(org, staff_id)
        services = list(
            self.session.scalars(select(Service).where(Service.id.in_(service_ids), Service.organization_id == org.id))
        )
        if len(services) != len(service_ids):
            raise NotFound("Услуга не найдена")
        staff.services = services
        self.session.commit()
        return staff
