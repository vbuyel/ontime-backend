"""Catalog (Services) repository implementation."""
from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import and_, or_, select

from database.models.catalog import ServiceRow
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository


class SqlServiceRepository(BaseSqlRepository):
    """Storage for offered services in the catalog."""

    def add(
        self,
        service_id: uuid.UUID,
        organization_id: uuid.UUID,
        name: str,
        duration_minutes: int,
        cost: Decimal | float,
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

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = select(ServiceRow)

        if organization_id is not None:
            stmt = stmt.where(ServiceRow.organization_id == organization_id)

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    ServiceRow.created_at > cursor_ts,
                    and_(
                        ServiceRow.created_at == cursor_ts,
                        ServiceRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(
            ServiceRow.created_at.asc(), ServiceRow.id.asc()
        ).limit(limit_val + 1)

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
            "created_at": r.created_at,
        }
