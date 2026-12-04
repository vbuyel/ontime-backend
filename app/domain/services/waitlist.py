from datetime import date, datetime, time

from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy.orm import Session

from app.domain.booking import ClientData, RecordData
from app.domain.clock import MINSK
from app.domain.entities import Client, WaitlistEntry
from app.domain.errors import DomainError
from app.domain.services.clients import ClientService


class WaitlistService:
    """Clients waiting for a time that is taken. A freed record notifies its matches; only the first of them gets it."""

    def __init__(self, session: Session, clients: ClientService) -> None:
        self.session = session
        self.clients = clients

    def join(
        self,
        org_id: int,
        service_id: int,
        staff_id: int | None,
        day: date,
        time_from: time,
        time_to: time,
        data: ClientData,
        today: date,
    ) -> Client:
        if day < today:
            raise DomainError("Эта дата уже прошла")
        if time_from >= time_to:
            raise DomainError("Время «с» должно быть раньше времени «до»")
        client = self.clients.upsert(org_id, data, reject_blocked=True)
        self.clients.ensure_not_blocked(org_id, data.phone)
        client = self.clients.upsert(org_id, data)
        self.session.add(
            WaitlistEntry(
                client_id=client.id,
                service_id=service_id,
                staff_id=staff_id,
                date=day,
                time_from=time_from,
                time_to=time_to,
            )
        )
        self.session.commit()
        return client

    def matches(self, org_id: int, service_id: int, staff_id: int, starts_at: datetime) -> list[WaitlistEntry]:
        """The open entries a freed time suits: its service, its master (or any), its day and start time."""
        local = starts_at.astimezone(MINSK)
        return list(
            self.session.scalars(
                select(WaitlistEntry)
                .join(Client)
                .where(
                    Client.organization_id == org_id,
                    Client.blocked_at.is_(None),
                    Client.deleted_at.is_(None),
                    WaitlistEntry.closed_at.is_(None),
                    WaitlistEntry.service_id == service_id,
                    or_(WaitlistEntry.staff_id.is_(None), WaitlistEntry.staff_id == staff_id),
                    WaitlistEntry.date == local.date(),
                    WaitlistEntry.time_from <= local.time(),
                    WaitlistEntry.time_to > local.time(),
                )
                .order_by(WaitlistEntry.created_at)
            )
        )

    def close_for(self, org_id: int, record: RecordData) -> None:
        """The client booked: their entries for that service and day are done."""
        clients = select(Client.id).filter_by(organization_id=org_id, phone=record.client.phone)
        self._close(
            WaitlistEntry.client_id.in_(clients),
            WaitlistEntry.service_id == record.service_id,
            WaitlistEntry.date == record.starts_at.astimezone(MINSK).date(),
        )

    def close_past(self, today: date) -> None:
        self._close(WaitlistEntry.date < today)

    def _close(self, *where: ColumnElement[bool]) -> None:
        self.session.execute(
            update(WaitlistEntry).where(WaitlistEntry.closed_at.is_(None), *where).values(closed_at=func.now())
        )
        self.session.commit()
