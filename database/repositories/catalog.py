"""Catalog (Services) repository implementation."""
from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select

from database.models.catalog import ServiceRow
from .base import BaseSqlRepository


class SqlServiceRepository(BaseSqlRepository):
    """Storage for offered services in the catalog."""

    def add(
        self,
        service_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        duration_minutes: int,
        cost: Decimal,
        currency: str,
    ) -> dict:
        row = ServiceRow(
            id=service_id,
            organization_id=organization_id,
            name=name,
            duration_minutes=duration_minutes,
            cost=cost,
            currency=currency,
            version=1,
            active=True,
        )
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return self._to_dict(row)

    def get(self, item_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(ServiceRow, item_id)
            if row is None:
                return None
            return self._to_dict(row)

    def list_all(self) -> list[dict]:
        with self._session() as s:
            rows = s.execute(select(ServiceRow)).scalars().all()
            return [self._to_dict(r) for r in rows]

    @staticmethod
    def _to_dict(r: ServiceRow) -> dict:
        return {
            "id": r.id,
            "organization_id": r.organization_id,
            "name": r.name,
            "duration_minutes": r.duration_minutes,
            "cost": float(r.cost),
            "currency": r.currency,
            "version": r.version,
            "active": r.active,
        }
