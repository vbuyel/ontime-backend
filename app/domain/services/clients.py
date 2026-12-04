from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from datetime import UTC, datetime
from typing import Any

from psycopg.errors import UniqueViolation
from sqlalchemy import Select, and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.booking import ClientData
from app.domain.entities import Client, ClientTag, Credential, Organization, Record, Service, Staff
from app.domain.errors import Conflict, DomainError, NotFound
from app.domain.entities import Client, Credential, Record
from app.domain.errors import ClientBlocked, NotFound

OWN_BOTS = select(Credential.organization_id).filter_by(kind="telegram_bot")
MAX_TAGS = 10
MAX_INACTIVE_DAYS = 3650
DELETED_CLIENT_NAME = "Удалённый клиент"

RecordStatus = Literal["pending", "confirmed", "done"]


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True)
class ClientRecordItem:
    id: int
    starts_at: datetime
    ends_at: datetime
    service_id: int
    service: str
    staff_id: int
    staff: str
    price: Decimal
    status: RecordStatus
    confirmed_at: datetime | None
    confirm_by: datetime | None


@dataclass(frozen=True)
class ClientSummary:
    id: int
    name: str
    phone: str | None
    email: str | None
    telegram_connected: bool
    marketing_consent_at: datetime | None
    unsubscribed_at: datetime | None
    blocked_at: datetime | None
    deleted_at: datetime | None
    tags: list[str]
    visits_count: int
    revenue: Decimal
    last_visit_at: datetime | None
    created_at: datetime


@dataclass(frozen=True)
class ClientCard(ClientSummary):
    notes: str
    records: list[ClientRecordItem]


class ClientService:
    """The organization's CRM clients: contacts, cards, tags, notes, blocking, erasure and marketing consent."""

    def __init__(self, session: Session, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.session = session
        self.now = now

    def upsert(self, org_id: int, data: ClientData, *, reject_blocked: bool = False) -> Client:
    def list_clients(self, org_id: int, blocked: bool | None = None) -> list[Client]:
        query = select(Client).filter_by(organization_id=org_id).order_by(Client.created_at.desc(), Client.id.desc())
        if blocked is True:
            query = query.where(Client.blocked_at.is_not(None))
        elif blocked is False:
            query = query.where(Client.blocked_at.is_(None))
        return list(self.session.scalars(query))

    def get(self, org_id: int, client_id: int) -> Client:
        client = self.session.get(Client, client_id)
        if client is None or client.organization_id != org_id:
            raise NotFound("Клиент не найден")
        return client

    def is_blocked(self, org_id: int, phone: str) -> bool:
        return (
            self.session.scalar(
                select(Client.id).where(
                    Client.organization_id == org_id,
                    Client.phone == phone,
                    Client.blocked_at.is_not(None),
                )
            )
            is not None
        )

    def ensure_not_blocked(self, org_id: int, phone: str) -> None:
        if self.is_blocked(org_id, phone):
            raise ClientBlocked

    def block(self, org_id: int, client_id: int, reason: str | None = None) -> Client:
        client = self.get(org_id, client_id)
        normalized = reason.strip() if reason is not None else None
        if client.blocked_at is None:
            client.blocked_at = datetime.now(UTC)
        client.block_reason = normalized or None
        self.session.commit()
        return client

    def unblock(self, org_id: int, client_id: int) -> Client:
        client = self.get(org_id, client_id)
        client.blocked_at = None
        client.block_reason = None
        self.session.commit()
        return client

    def upsert(self, org_id: int, data: ClientData) -> Client:
        """Adds the client or refreshes their name; a known email is kept when none is given."""
        if reject_blocked:
            existing = self.session.scalar(
                select(Client)
                .where(Client.organization_id == org_id, Client.phone == data.phone, Client.deleted_at.is_(None))
                .with_for_update()
            )
            if existing is not None and existing.blocked_at is not None:
                raise Conflict("Запись недоступна. Свяжитесь с бизнесом")
        new = insert(Client).values(organization_id=org_id, phone=data.phone, name=data.name, email=data.email)
        client = self.session.scalars(
            new.on_conflict_do_update(
                index_elements=["organization_id", "phone"],
                set_={"name": new.excluded.name, "email": func.coalesce(new.excluded.email, Client.email)},
            ).returning(Client),
            execution_options={"populate_existing": True},
        ).one()
        self.session.commit()
        return client

    def is_blocked(self, org_id: int, phone: str) -> bool:
        return (
            self.session.scalar(
                select(Client.id).where(
                    Client.organization_id == org_id,
                    Client.phone == phone,
                    Client.deleted_at.is_(None),
                    Client.blocked_at.is_not(None),
                )
            )
            is not None
        )
    def get(self, org_id: int, client_id: int) -> Client:
        client = self.session.get(Client, client_id)
        if client is None or client.organization_id != org_id:
            raise NotFound("Клиент не найден")
        return client

    def link_telegram_by_id(self, client_id: int, chat_id: int, org_id: int | None = None) -> Client | None:
        """Binds a chat to a client from a signed deep link; own-bot webhooks only link clients of that org."""
        client = self.session.get(Client, client_id)
        if client is None or (org_id is not None and client.organization_id != org_id):
            return None
        client.telegram_chat_id = chat_id
        self.session.commit()
        return client

    def unlink_telegram(self, org_id: int, client_id: int) -> None:
        client = self.get(org_id, client_id)
        client.telegram_chat_id = None
        self.session.commit()

    def link_telegram(self, org_id: int | None, phone: str, name: str, chat_id: int) -> int:
        """A contact the client shared with a bot. A business's own bot (`org_id`) adds the client if they are new;
        the shared bot links the client in every organization without its own bot. Returns the number linked."""
        if org_id is not None:
            self.session.execute(
                insert(Client)
                .values(organization_id=org_id, phone=phone, name=name, telegram_chat_id=chat_id)
                .on_conflict_do_update(index_elements=["organization_id", "phone"], set_={"telegram_chat_id": chat_id})
            )
            linked = 1
        else:
            linked = self.session.execute(
                update(Client)
                .where(Client.phone == phone, Client.deleted_at.is_(None), Client.organization_id.not_in(OWN_BOTS))
                .values(telegram_chat_id=chat_id)
            ).rowcount
        self.session.commit()
        return linked

    def by_chat(self, org_id: int | None, chat_id: int) -> Client | None:
        """The contact a chat is linked to: in the organization of its own bot (`org_id`), or for the shared bot the
        most recently added one among organizations without their own bot."""
        query = (
            select(Client)
            .filter_by(telegram_chat_id=chat_id)
            .where(Client.deleted_at.is_(None))
            .order_by(Client.id.desc())
            .limit(1)
        )
        if org_id is None:
            return self.session.scalar(query.where(Client.organization_id.not_in(OWN_BOTS)))
        return self.session.scalar(query.filter_by(organization_id=org_id))

    def audience(self, org_id: int) -> list[Client]:
        """Active, non-blocked clients who agreed to marketing messages and have not unsubscribed."""
        return list(self.session.scalars(self._audience(org_id)))

    def inactive(self, org_id: int, since: datetime) -> list[tuple[Client, datetime]]:
        """The audience whose latest record started before `since` (a future record counts), with that time."""
        last = func.max(Record.starts_at)
        query = self._audience(org_id).add_columns(last).join(Record).group_by(Client.id).having(last < since)
        return [(client, last_visit) for client, last_visit in self.session.execute(query)]

    def _audience(self, org_id: int) -> Select[tuple[Client]]:
        return (
            select(Client)
            .filter_by(organization_id=org_id, unsubscribed_at=None, blocked_at=None, deleted_at=None)
            .filter_by(organization_id=org_id, unsubscribed_at=None, blocked_at=None)
            .where(Client.marketing_consent_at.is_not(None))
        )

    def consent(self, **match: Any) -> None:
        """Marketing messages to the matching clients from now on; consenting again after unsubscribing resubscribes."""
        self.session.execute(
            update(Client)
            .filter_by(deleted_at=None, **match)
            .values(marketing_consent_at=func.now(), unsubscribed_at=None),
            execution_options={"synchronize_session": "fetch"},
        )
        self.session.commit()

    def unsubscribe(self, **match: Any) -> None:
        """Stops marketing messages to the matching clients; the first unsubscribe time is kept."""
        self.session.execute(
            update(Client).filter_by(unsubscribed_at=None, deleted_at=None, **match).values(unsubscribed_at=func.now()),
            execution_options={"synchronize_session": "fetch"},
        )
        self.session.commit()

    def list_clients(
        self,
        org: Organization,
        *,
        q: str | None = None,
        tag: str | None = None,
        has_consent: bool | None = None,
        inactive_days: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ClientSummary]:
        """Active clients of the organization with computed visit stats, sorted by latest completed visit."""
        current = self.now()
        visits = func.count(Record.id)
        revenue = func.coalesce(func.sum(Service.price), Decimal(0))
        last_visit = func.max(Record.ends_at)

        query = (
            select(Client, visits, revenue, last_visit)
            .outerjoin(
                Record,
                and_(Record.client_id == Client.id, Record.confirmed_at.is_not(None), Record.ends_at <= current),
            )
            .outerjoin(Service, Record.service_id == Service.id)
            .where(Client.organization_id == org.id, Client.deleted_at.is_(None))
            .group_by(Client.id)
            .order_by(last_visit.desc().nulls_last(), Client.created_at.desc(), Client.id.desc())
            .limit(limit)
            .offset(offset)
        )

        if q is not None and (term := q.strip()):
            escaped = _escape_like(term)
            query = query.where(
                or_(
                    Client.name.ilike(f"%{escaped}%", escape="\\"),
                    Client.phone.like(f"{escaped}%", escape="\\"),
                )
            )
        if tag is not None and (normalized := tag.strip().lower()):
            query = query.where(Client.tags.any(ClientTag.tag == normalized))
        if has_consent is True:
            query = query.where(Client.marketing_consent_at.is_not(None), Client.unsubscribed_at.is_(None))
        elif has_consent is False:
            query = query.where(or_(Client.marketing_consent_at.is_(None), Client.unsubscribed_at.is_not(None)))
        if inactive_days is not None:
            if not 1 <= inactive_days <= MAX_INACTIVE_DAYS:
                raise DomainError(f"Период неактивности должен быть от 1 до {MAX_INACTIVE_DAYS} дней")
            cutoff = current - timedelta(days=inactive_days)
            query = query.having(or_(last_visit.is_(None), last_visit < cutoff))

        return [
            self._summary(client, count, total, latest)
            for client, count, total, latest in self.session.execute(query).all()
        ]

    def get_card(self, org: Organization, client_id: int) -> ClientCard:
        return self._card(self._owned(org, client_id))

    def update(self, org: Organization, client_id: int, fields: dict[str, Any]) -> ClientCard:
        client = self._lock_active(org, client_id)
        for field, value in fields.items():
            setattr(client, field, value)
        try:
            self.session.commit()
        except IntegrityError as error:
            self.session.rollback()
            if isinstance(error.orig, UniqueViolation):
                raise Conflict("Клиент с таким телефоном уже существует") from None
            raise
        self.session.refresh(client)
        return self._card(client)

    def add_tag(self, org: Organization, client_id: int, tag: str) -> list[str]:
        client = self._lock_active(org, client_id)
        normalized = tag.strip().lower()
        if not 1 <= len(normalized) <= 20:
            raise DomainError("Тег должен быть от 1 до 20 символов")
        if normalized in client.tag_names:
            return client.tag_names
        if len(client.tags) >= MAX_TAGS:
            raise DomainError(f"Нельзя добавить больше {MAX_TAGS} тегов")
        self.session.execute(insert(ClientTag).values(client_id=client.id, tag=normalized).on_conflict_do_nothing())
        self.session.commit()
        self.session.refresh(client, attribute_names=["tags"])
        return client.tag_names

    def remove_tag(self, org: Organization, client_id: int, tag: str) -> list[str]:
        client = self._lock_active(org, client_id)
        normalized = tag.strip().lower()
        self.session.execute(delete(ClientTag).where(ClientTag.client_id == client.id, ClientTag.tag == normalized))
        self.session.commit()
        self.session.refresh(client, attribute_names=["tags"])
        return client.tag_names

    def block(self, org: Organization, client_id: int) -> ClientCard:
        client = self._lock_active(org, client_id)
        if client.blocked_at is None:
            client.blocked_at = self.now()
            self.session.commit()
        return self._card(client)

    def unblock(self, org: Organization, client_id: int) -> ClientCard:
        client = self._lock_active(org, client_id)
        if client.blocked_at is not None:
            client.blocked_at = None
            self.session.commit()
        return self._card(client)

    def delete(self, org: Organization, client_id: int) -> None:
        """Anonymizes the client's personal data while preserving historical records for analytics."""
        client = self._lock_active(org, client_id)
        client.name = DELETED_CLIENT_NAME
        client.phone = None
        client.email = None
        client.telegram_chat_id = None
        client.notes = ""
        client.marketing_consent_at = None
        client.unsubscribed_at = None
        client.blocked_at = None
        client.deleted_at = self.now()
        self.session.execute(delete(ClientTag).where(ClientTag.client_id == client.id))
        self.session.commit()

    def _owned(self, org: Organization, client_id: int) -> Client:
        client = self.session.get(Client, client_id)
        if client is None or client.organization_id != org.id:
            raise NotFound("Клиент не найден")
        return client

    def _lock_active(self, org: Organization, client_id: int) -> Client:
        client = self.session.scalar(
            select(Client).where(Client.id == client_id, Client.organization_id == org.id).with_for_update()
        )
        if client is None:
            raise NotFound("Клиент не найден")
        if client.deleted_at is not None:
            raise Conflict("Клиент удалён")
        return client

    def _summary(
        self, client: Client, visits_count: int, revenue: Decimal, last_visit_at: datetime | None
    ) -> ClientSummary:
        return ClientSummary(
            id=client.id,
            name=client.name,
            phone=client.phone,
            email=client.email,
            telegram_connected=client.telegram_connected,
            marketing_consent_at=client.marketing_consent_at,
            unsubscribed_at=client.unsubscribed_at,
            blocked_at=client.blocked_at,
            deleted_at=client.deleted_at,
            tags=client.tag_names,
            visits_count=visits_count,
            revenue=revenue,
            last_visit_at=last_visit_at,
            created_at=client.created_at,
        )

    def _card(self, client: Client) -> ClientCard:
        current = self.now()
        rows = self.session.execute(
            select(Record, Service.title, Service.price, Staff.name)
            .join(Service, Record.service_id == Service.id)
            .join(Staff, Record.staff_id == Staff.id)
            .where(Record.client_id == client.id)
            .order_by(Record.starts_at.desc(), Record.id.desc())
        ).all()
        records: list[ClientRecordItem] = []
        visits_count = 0
        revenue = Decimal(0)
        last_visit_at: datetime | None = None

        for record, service_title, service_price, staff_name in rows:
            if record.confirmed_at is None:
                status: RecordStatus = "pending"
            elif record.ends_at <= current:
                status = "done"
                visits_count += 1
                revenue += service_price
                if last_visit_at is None or record.ends_at > last_visit_at:
                    last_visit_at = record.ends_at
            else:
                status = "confirmed"

            records.append(
                ClientRecordItem(
                    id=record.id,
                    starts_at=record.starts_at,
                    ends_at=record.ends_at,
                    service_id=record.service_id,
                    service=service_title,
                    staff_id=record.staff_id,
                    staff=staff_name,
                    price=service_price,
                    status=status,
                    confirmed_at=record.confirmed_at,
                    confirm_by=None if record.confirmed_at else record.confirm_by,
                )
            )

        return ClientCard(
            id=client.id,
            name=client.name,
            phone=client.phone,
            email=client.email,
            telegram_connected=client.telegram_connected,
            marketing_consent_at=client.marketing_consent_at,
            unsubscribed_at=client.unsubscribed_at,
            blocked_at=client.blocked_at,
            deleted_at=client.deleted_at,
            tags=client.tag_names,
            visits_count=visits_count,
            revenue=revenue,
            last_visit_at=last_visit_at,
            created_at=client.created_at,
            notes=client.notes,
            records=records,
        )
