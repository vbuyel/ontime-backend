"""Organization repository implementation."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from database.models.organization import OrganizationRow
from .base import BaseSqlRepository


class SqlOrganizationRepository(BaseSqlRepository):
    """
    PostgreSQL repository for Organization aggregate root.

    ISP: exposes add / get / list_all — exactly what OrganizationService needs.
    """

    # --- write ---

    def add(self, organization_id: uuid.UUID, name: str, timezone_: str) -> dict:
        row = OrganizationRow(id=organization_id, name=name, timezone=timezone_)
        with self._transaction() as s:
            s.add(row)
            s.flush()
            return {"id": row.id, "name": row.name, "timezone": row.timezone}

    # --- read ---

    def get(self, item_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(OrganizationRow, item_id)
            if row is None:
                return None
            return {"id": row.id, "name": row.name, "timezone": row.timezone}

    def list_all(self) -> list[dict]:
        with self._session() as s:
            rows = s.execute(select(OrganizationRow)).scalars().all()
            return [{"id": r.id, "name": r.name, "timezone": r.timezone} for r in rows]
