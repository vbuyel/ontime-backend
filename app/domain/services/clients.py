from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.domain.booking import ClientData
from app.domain.entities import Client, Credential, Record
from app.domain.errors import ClientBlocked, NotFound

OWN_BOTS = select(Credential.organization_id).filter_by(kind="telegram_bot")


class ClientService:
    """The organization's client contacts: booking, Telegram linking, marketing consent and unsubscribing."""

    def __init__(self, session: Session) -> None:
        self.session = session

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
                .where(Client.phone == phone, Client.organization_id.not_in(OWN_BOTS))
                .values(telegram_chat_id=chat_id)
            ).rowcount
        self.session.commit()
        return linked

    def by_chat(self, org_id: int | None, chat_id: int) -> Client | None:
        """The contact a chat is linked to: in the organization of its own bot (`org_id`), or for the shared bot the
        most recently added one among organizations without their own bot."""
        query = select(Client).filter_by(telegram_chat_id=chat_id).order_by(Client.id.desc()).limit(1)
        if org_id is None:
            return self.session.scalar(query.where(Client.organization_id.not_in(OWN_BOTS)))
        return self.session.scalar(query.filter_by(organization_id=org_id))

    def audience(self, org_id: int) -> list[Client]:
        """Clients who agreed to marketing messages and have not unsubscribed."""
        return list(self.session.scalars(self._audience(org_id)))

    def inactive(self, org_id: int, since: datetime) -> list[tuple[Client, datetime]]:
        """The audience whose latest record started before `since` (a future record counts), with that time."""
        last = func.max(Record.starts_at)
        query = self._audience(org_id).add_columns(last).join(Record).group_by(Client.id).having(last < since)
        return [(client, last_visit) for client, last_visit in self.session.execute(query)]

    def _audience(self, org_id: int) -> Select[tuple[Client]]:
        return (
            select(Client)
            .filter_by(organization_id=org_id, unsubscribed_at=None, blocked_at=None)
            .where(Client.marketing_consent_at.is_not(None))
        )

    def consent(self, **match: Any) -> None:
        """Marketing messages to the matching clients from now on; consenting again after unsubscribing resubscribes."""
        self.session.execute(
            update(Client).filter_by(**match).values(marketing_consent_at=func.now(), unsubscribed_at=None),
            execution_options={"synchronize_session": "fetch"},
        )
        self.session.commit()

    def unsubscribe(self, **match: Any) -> None:
        """Stops marketing messages to the matching clients; the first unsubscribe time is kept."""
        self.session.execute(
            update(Client).filter_by(unsubscribed_at=None, **match).values(unsubscribed_at=func.now()),
            execution_options={"synchronize_session": "fetch"},
        )
        self.session.commit()
