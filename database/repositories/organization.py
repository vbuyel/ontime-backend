"""Organization repository implementation."""
from __future__ import annotations

import uuid

from sqlalchemy import and_, or_, select

from database.models.organization import OrganizationRow
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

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
            return {
                "id": row.id,
                "name": row.name,
                "timezone": row.timezone,
                "created_at": row.created_at,
            }

    # --- read ---

    def get(self, item_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(OrganizationRow, item_id)
            if row is None:
                return None
            return {
                "id": row.id,
                "name": row.name,
                "timezone": row.timezone,
                "created_at": row.created_at,
            }

    def list_all(
        self,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = select(OrganizationRow)

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    OrganizationRow.created_at > cursor_ts,
                    and_(
                        OrganizationRow.created_at == cursor_ts,
                        OrganizationRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(
            OrganizationRow.created_at.asc(), OrganizationRow.id.asc()
        ).limit(limit_val + 1)

        with self._session() as s:
            rows = list(s.execute(stmt).scalars().all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                next_cursor = encode_cursor(items[-1].created_at, items[-1].id)
            else:
                items = rows

            return [
                {
                    "id": r.id,
                    "name": r.name,
                    "timezone": r.timezone,
                    "created_at": r.created_at,
                }
                for r in items
            ], next_cursor
