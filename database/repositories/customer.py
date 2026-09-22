"""Customer repository implementation."""
from __future__ import annotations

import uuid

from fastapi import HTTPException
from psycopg.errors import UniqueViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from database.models.customer import CustomerRow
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
                raise HTTPException(409, "A customer with this phone already exists")
            raise

    def get(self, item_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(CustomerRow, item_id)
            if row is None:
                return None
            return self._to_dict(row)

    def list_all(self) -> list[dict]:
        with self._session() as s:
            rows = s.execute(select(CustomerRow)).scalars().all()
            return [self._to_dict(r) for r in rows]

    @staticmethod
    def _to_dict(r: CustomerRow) -> dict:
        return {
            "id": r.id,
            "first_name": r.first_name,
            "last_name": r.last_name,
            "phone": r.phone,
            "email": r.email,
        }
