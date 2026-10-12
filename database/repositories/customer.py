"""Customer repository implementation."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from psycopg.errors import UniqueViolation
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from database.models.booking import BookingRow
from database.models.customer import CustomerRow, OrganizationCustomerRow
from database.models.user import UserRow
from services.exceptions import ConflictError
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository, like_pattern
from .erasure import anonymize_customers, orphaned_customers


class SqlCustomerRepository(BaseSqlRepository):
    """Storage for customer profiles."""

    def add(
        self,
        customer_id: uuid.UUID,
        first_name: str,
        last_name: str,
        phone: str,
        email: str | None,
    ) -> dict:
        row = CustomerRow(
            id=customer_id,
            first_name=first_name,
            last_name=last_name,
            phone=phone,
            email=email,
        )
        try:
            with self._transaction() as s:
                s.add(row)
                s.flush()
                return self._to_dict(row)
        except IntegrityError as exc:
            if isinstance(exc.orig, UniqueViolation):
                raise ConflictError("A customer with this phone already exists") from exc
            raise

    def get(self, item_id: uuid.UUID) -> dict | None:
        """A live profile; an erased (anonymised) one reads as missing."""
        with self._session() as s:
            row = s.get(CustomerRow, item_id)
            if row is None or row.deleted_at is not None:
                return None
            return self._to_dict(row)

    def get_by_phone(self, phone: str) -> dict | None:
        with self._session() as s:
            row = (
                s.execute(
                    select(CustomerRow).where(
                        CustomerRow.phone == phone, CustomerRow.deleted_at.is_(None)
                    )
                )
                .scalars()
                .first()
            )
            return self._to_dict(row) if row is not None else None

    def update(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID, changes: dict[str, Any]
    ) -> dict | None:
        """Edit a client of the organization; ``None`` when it is not in its base.

        A profile is global (one person, many businesses). It may only be edited from
        here while it belongs to nobody else: not to a customer account, not to another
        organization — otherwise one tenant could rewrite what the others (and the
        person) see.
        """
        try:
            with self._transaction() as s:
                link = s.get(OrganizationCustomerRow, (organization_id, customer_id))
                row = s.get(CustomerRow, customer_id, with_for_update=True)
                if link is None or row is None or row.deleted_at is not None:
                    return None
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
                if has_account or other_org:
                    raise ConflictError(
                        "This client has their own account or is shared with another "
                        "business; only the client can change their data"
                    )
                for field in ("first_name", "last_name", "phone", "email"):
                    if field in changes:
                        setattr(row, field, changes[field])
                s.flush()
                return self._to_dict(row)
        except IntegrityError as exc:
            if isinstance(exc.orig, UniqueViolation):
                raise ConflictError("A customer with this phone already exists") from exc
            raise

    def update_own_profile(self, customer_id: uuid.UUID, changes: dict[str, Any]) -> dict | None:
        """The person edits their own name; ``None`` for a missing / erased profile."""
        with self._transaction() as s:
            row = s.get(CustomerRow, customer_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return None
            for field in ("first_name", "last_name"):
                if field in changes:
                    setattr(row, field, changes[field])
            s.flush()
            return self._to_dict(row)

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
            upcoming = s.execute(
                select(BookingRow.id)
                .where(
                    BookingRow.organization_id == organization_id,
                    BookingRow.customer_id == customer_id,
                    or_(
                        BookingRow.status == "confirmed",
                        and_(BookingRow.status == "held", BookingRow.held_until >= func.now()),
                    ),
                    BookingRow.ends_at > func.now(),
                )
                .limit(1)
            ).first()
            if upcoming:
                raise ConflictError(
                    "The client has active bookings; cancel them before deleting the client"
                )
            s.execute(
                delete(OrganizationCustomerRow).where(
                    OrganizationCustomerRow.organization_id == organization_id,
                    OrganizationCustomerRow.customer_id == customer_id,
                )
            )
            anonymize_customers(s, orphaned_customers(s, [customer_id]), now)
            return True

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
        if contact_visible:
            stmt = stmt.on_conflict_do_update(
                index_elements=["organization_id", "customer_id"],
                set_={"contact_visible": True},
            )
        else:
            stmt = stmt.on_conflict_do_nothing()
        stmt = stmt.returning(OrganizationCustomerRow.customer_id)
        with self._transaction() as s:
            return s.execute(stmt).first() is not None

    def get_for_organization(
        self, organization_id: uuid.UUID, customer_id: uuid.UUID
    ) -> dict | None:
        """A live profile of the organization's base, e-mail hidden when not visible."""
        with self._session() as s:
            row = s.execute(
                select(CustomerRow, OrganizationCustomerRow.contact_visible)
                .join(
                    OrganizationCustomerRow,
                    OrganizationCustomerRow.customer_id == CustomerRow.id,
                )
                .where(
                    OrganizationCustomerRow.organization_id == organization_id,
                    CustomerRow.id == customer_id,
                    CustomerRow.deleted_at.is_(None),
                )
            ).first()
            if row is None:
                return None
            return self._to_dict(row[0], contact_visible=row[1])

    def is_linked(self, organization_id: uuid.UUID, customer_id: uuid.UUID) -> bool:
        with self._session() as s:
            return (
                s.get(OrganizationCustomerRow, (organization_id, customer_id)) is not None
            )

    def list_for_organization(
        self,
        organization_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        phone: str | None = None,
        q: str | None = None,
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = (
            select(CustomerRow, OrganizationCustomerRow.contact_visible)
            .join(
                OrganizationCustomerRow,
                OrganizationCustomerRow.customer_id == CustomerRow.id,
            )
            .where(
                OrganizationCustomerRow.organization_id == organization_id,
                CustomerRow.deleted_at.is_(None),
            )
        )
        if phone is not None:
            stmt = stmt.where(CustomerRow.phone == phone)
        # Every word of ``q`` must hit the first name, last name or e-mail
        # ("ada love" finds Ada Lovelace); the GIN trigram indexes serve each ILIKE.
        for word in (q or "").split():
            pattern = like_pattern(word)
            stmt = stmt.where(
                or_(
                    CustomerRow.first_name.ilike(pattern, escape="\\"),
                    CustomerRow.last_name.ilike(pattern, escape="\\"),
                    # A hidden e-mail must not be searchable either (guess-and-check).
                    and_(
                        OrganizationCustomerRow.contact_visible.is_(True),
                        CustomerRow.email.ilike(pattern, escape="\\"),
                    ),
                )
            )

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    CustomerRow.created_at > cursor_ts,
                    and_(
                        CustomerRow.created_at == cursor_ts,
                        CustomerRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(CustomerRow.created_at.asc(), CustomerRow.id.asc()).limit(
            limit_val + 1
        )

        with self._session() as s:
            rows = list(s.execute(stmt).all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                last = items[-1][0]
                next_cursor = encode_cursor(last.created_at, last.id)
            else:
                items = rows

            return [self._to_dict(r, contact_visible=v) for r, v in items], next_cursor

    @staticmethod
    def _to_dict(r: CustomerRow, contact_visible: bool = True) -> dict:
        return {
            "id": r.id,
            "first_name": r.first_name,
            "last_name": r.last_name,
            "phone": r.phone,
            "email": r.email if contact_visible else None,
            "created_at": r.created_at,
        }
