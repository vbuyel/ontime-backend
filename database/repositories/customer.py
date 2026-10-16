"""Customer repository implementation.

A profile is global (one person, many businesses); ``organization_customers`` links it
to each business's client base, with ``contact_visible`` deciding whether that business
may see the e-mail.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from psycopg.errors import UniqueViolation
from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from database.models.booking import BookingRow
from database.models.customer import CustomerRow, OrganizationCustomerRow
from database.models.user import UserRow
from services.customers.records import CustomerRecord
from services.customers.repository import AbstractCustomerRepository
from services.exceptions import ConflictError
from services.pagination import DEFAULT_LIMIT

from .base import BaseSqlRepository, conflicts_on, like_pattern, to_record
from .booking import _is_live
from .erasure import anonymize_customers, orphaned_customers
from .paging import Keyset

_KEYSET = Keyset(CustomerRow.created_at, CustomerRow.id)
_EDITABLE = ("first_name", "last_name", "phone", "email")


def _unique_phone() -> Any:
    return conflicts_on(
        UniqueViolation, lambda: ConflictError("A customer with this phone already exists")
    )


def _record(row: CustomerRow, contact_visible: bool = True) -> CustomerRecord:
    return to_record(CustomerRecord, row, email=row.email if contact_visible else None)


class SqlCustomerRepository(BaseSqlRepository, AbstractCustomerRepository):
    # --- profiles -------------------------------------------------------
    def add(
        self,
        customer_id: uuid.UUID,
        first_name: str,
        last_name: str,
        phone: str,
        email: str | None,
    ) -> CustomerRecord:
        row = CustomerRow(
            id=customer_id, first_name=first_name, last_name=last_name, phone=phone, email=email
        )
        with _unique_phone(), self._transaction() as s:
            s.add(row)
            s.flush()
            return _record(row)

    def get(self, item_id: uuid.UUID) -> CustomerRecord | None:
        """A live profile; an erased (anonymised) one reads as missing."""
        with self._session() as s:
            row = s.get(CustomerRow, item_id)
            return _record(row) if row is not None and row.deleted_at is None else None

    def get_by_phone(self, phone: str) -> CustomerRecord | None:
        stmt = select(CustomerRow).where(
            CustomerRow.phone == phone, CustomerRow.deleted_at.is_(None)
        )
        with self._session() as s:
            row = s.execute(stmt).scalars().first()
            return _record(row) if row is not None else None

    def update(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID, changes: dict[str, Any]
    ) -> CustomerRecord | None:
        """Edit a client of the organization; ``None`` when it is not in its base.

        The profile may only be edited from here while it belongs to nobody else: not to
        a customer account, not to another organization — otherwise one tenant could
        rewrite what the others (and the person) see.
        """
        with _unique_phone(), self._transaction() as s:
            link = s.get(OrganizationCustomerRow, (organization_id, customer_id))
            row = s.get(CustomerRow, customer_id, with_for_update=True)
            if link is None or row is None or row.deleted_at is not None:
                return None
            if _shared(s, organization_id, customer_id):
                raise ConflictError(
                    "This client has their own account or is shared with another "
                    "business; only the client can change their data"
                )
            _apply(row, changes, _EDITABLE)
            s.flush()
            return _record(row)

    def update_own_profile(
        self, customer_id: uuid.UUID, changes: dict[str, Any]
    ) -> CustomerRecord | None:
        """The person edits their own name; ``None`` for a missing / erased profile."""
        with self._transaction() as s:
            row = s.get(CustomerRow, customer_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return None
            _apply(row, changes, ("first_name", "last_name"))
            s.flush()
            return _record(row)

    # --- the organization's client base ----------------------------------
    def link_to_organization(
        self,
        organization_id: uuid.UUID,
        customer_id: uuid.UUID,
        contact_visible: bool = True,
    ) -> bool:
        """Add the customer to the organization's client base. False if already linked.

        ``contact_visible=True`` (the person booked, or the business created the profile)
        also upgrades an existing link, so a hidden e-mail is revealed once the person
        books with that business.
        """
        stmt = pg_insert(OrganizationCustomerRow).values(
            organization_id=organization_id,
            customer_id=customer_id,
            contact_visible=contact_visible,
        )
        key = ["organization_id", "customer_id"]
        if contact_visible:
            stmt = stmt.on_conflict_do_update(index_elements=key, set_={"contact_visible": True})
        else:
            stmt = stmt.on_conflict_do_nothing()
        with self._transaction() as s:
            return (
                s.execute(stmt.returning(OrganizationCustomerRow.customer_id)).first() is not None
            )

    def is_linked(self, organization_id: uuid.UUID, customer_id: uuid.UUID) -> bool:
        with self._session() as s:
            return s.get(OrganizationCustomerRow, (organization_id, customer_id)) is not None

    def get_for_organization(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID
    ) -> CustomerRecord | None:
        """A live profile of the organization's base, e-mail hidden when not visible."""
        stmt = _client_base(organization_id).where(CustomerRow.id == customer_id)
        with self._session() as s:
            row = s.execute(stmt).first()
            return None if row is None else _record(row[0], contact_visible=row[1])

    def list_for_organization(
        self,
        organization_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        phone: str | None = None,
        q: str | None = None,
    ) -> tuple[list[CustomerRecord], str | None]:
        stmt = _client_base(organization_id)
        if phone is not None:
            stmt = stmt.where(CustomerRow.phone == phone)
        stmt = _search(stmt, q)
        with self._session() as s:
            rows, next_cursor = _KEYSET.page(s, stmt, cursor, limit, entities=False)
            return [_record(r, contact_visible=v) for r, v in rows], next_cursor

    def remove_from_organization(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID, now: datetime
    ) -> bool:
        """Drop a client from the organization's base; ``False`` if they were not in it.

        409 while the client has live future bookings there. A profile that nobody else
        uses (no account, no other business) is erased too (GDPR); otherwise only the
        link goes — the person keeps existing for their other businesses.
        """
        with self._transaction() as s:
            link = s.get(OrganizationCustomerRow, (organization_id, customer_id))
            if link is None:
                return False
            if _has_upcoming_bookings(s, organization_id, customer_id):
                raise ConflictError(
                    "The client has active bookings; cancel them before deleting the client"
                )
            s.delete(link)
            s.flush()
            anonymize_customers(s, orphaned_customers(s, [customer_id]), now)
            return True


def _apply(row: CustomerRow, changes: dict[str, Any], fields: tuple[str, ...]) -> None:
    for field in fields:
        if field in changes:
            setattr(row, field, changes[field])


def _client_base(organization_id: uuid.UUID) -> Select:
    """Live profiles of the organization's base, with their ``contact_visible`` flag."""
    return (
        select(CustomerRow, OrganizationCustomerRow.contact_visible)
        .join(OrganizationCustomerRow, OrganizationCustomerRow.customer_id == CustomerRow.id)
        .where(
            OrganizationCustomerRow.organization_id == organization_id,
            CustomerRow.deleted_at.is_(None),
        )
    )


def _search(stmt: Select, q: str | None) -> Select:
    """Every word of *q* must hit the first name, last name or e-mail ("ada love" finds
    Ada Lovelace); the GIN trigram indexes serve each ILIKE."""
    for word in (q or "").split():
        pattern = like_pattern(word)
        # A hidden e-mail must not be searchable either (guess-and-check).
        visible_email = and_(
            OrganizationCustomerRow.contact_visible.is_(True),
            CustomerRow.email.ilike(pattern, escape="\\"),
        )
        stmt = stmt.where(
            or_(
                CustomerRow.first_name.ilike(pattern, escape="\\"),
                CustomerRow.last_name.ilike(pattern, escape="\\"),
                visible_email,
            )
        )
    return stmt


def _shared(s: Session, organization_id: uuid.UUID, customer_id: uuid.UUID) -> bool:
    """The profile belongs to a customer account or to another business too."""
    has_account = s.execute(
        select(UserRow.id).where(UserRow.customer_id == customer_id).limit(1)
    ).first()
    other_org = s.execute(
        select(OrganizationCustomerRow.organization_id)
        .where(
            OrganizationCustomerRow.customer_id == customer_id,
            OrganizationCustomerRow.organization_id != organization_id,
        )
        .limit(1)
    ).first()
    return bool(has_account or other_org)


def _has_upcoming_bookings(s: Session, organization_id: uuid.UUID, customer_id: uuid.UUID) -> bool:
    stmt = select(BookingRow.id).where(
        BookingRow.organization_id == organization_id,
        BookingRow.customer_id == customer_id,
        _is_live(),
        BookingRow.ends_at > func.now(),
    )
    return s.execute(stmt.limit(1)).first() is not None
