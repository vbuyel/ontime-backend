"""Customer repository implementation."""
from __future__ import annotations

import uuid

from psycopg.errors import UniqueViolation
from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from database.models.customer import CustomerRow, OrganizationCustomerRow
from services.exceptions import ConflictError
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository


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
        with self._session() as s:
            row = s.get(CustomerRow, item_id)
            if row is None:
                return None
            return self._to_dict(row)

    def get_by_phone(self, phone: str) -> dict | None:
        with self._session() as s:
            row = s.execute(select(CustomerRow).where(CustomerRow.phone == phone)).scalars().first()
            return self._to_dict(row) if row is not None else None

    def link_to_organization(self, organization_id: uuid.UUID, customer_id: uuid.UUID) -> bool:
        """Add the customer to the organization's client base. False if already linked."""
        stmt = (
            pg_insert(OrganizationCustomerRow)
            .values(organization_id=organization_id, customer_id=customer_id)
            .on_conflict_do_nothing()
            .returning(OrganizationCustomerRow.customer_id)
        )
        with self._transaction() as s:
            return s.execute(stmt).first() is not None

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
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = (
            select(CustomerRow)
            .join(
                OrganizationCustomerRow,
                OrganizationCustomerRow.customer_id == CustomerRow.id,
            )
            .where(OrganizationCustomerRow.organization_id == organization_id)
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
            rows = list(s.execute(stmt).scalars().all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                next_cursor = encode_cursor(items[-1].created_at, items[-1].id)
            else:
                items = rows

            return [self._to_dict(r) for r in items], next_cursor

    @staticmethod
    def _to_dict(r: CustomerRow) -> dict:
        return {
            "id": r.id,
            "first_name": r.first_name,
            "last_name": r.last_name,
            "phone": r.phone,
            "email": r.email,
            "created_at": r.created_at,
        }
