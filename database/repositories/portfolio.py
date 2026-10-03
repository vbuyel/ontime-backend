"""Portfolio storage. ``(personnel_id, position)`` is a DEFERRABLE unique constraint, so a
reorder may pass through duplicate positions inside one transaction."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select

from database.models.misc import PortfolioItemRow
from database.models.personnel import PersonnelRow

from .base import BaseSqlRepository
from .outbox import outbox_event

MAX_ITEMS = 50


def _item(r: PortfolioItemRow) -> dict:
    return {
        "id": r.id,
        "personnel_id": r.personnel_id,
        "storage_key": r.storage_key,
        "description": r.description,
        "position": r.position,
    }


class SqlPortfolioRepository(BaseSqlRepository):
    def list_items(self, personnel_id: uuid.UUID) -> list[dict]:
        with self._session() as s:
            rows = s.execute(
                select(PortfolioItemRow)
                .where(PortfolioItemRow.personnel_id == personnel_id)
                .order_by(PortfolioItemRow.position)
            ).scalars()
            return [_item(r) for r in rows]

    def get_item(self, personnel_id: uuid.UUID, item_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(PortfolioItemRow, item_id)
            return _item(row) if row and row.personnel_id == personnel_id else None

    def add_item(self, personnel_id: uuid.UUID, storage_key: str, description: str) -> dict | None:
        """Append; ``None`` when the master already has ``MAX_ITEMS``."""
        with self._transaction() as s:
            # Serialise appenders of the same master so positions stay gapless.
            s.execute(
                select(PersonnelRow.id).where(PersonnelRow.id == personnel_id).with_for_update()
            )
            count, last = s.execute(
                select(func.count(), func.coalesce(func.max(PortfolioItemRow.position), -1)).where(
                    PortfolioItemRow.personnel_id == personnel_id
                )
            ).one()
            if count >= MAX_ITEMS:
                return None
            row = PortfolioItemRow(
                id=uuid.uuid4(),
                personnel_id=personnel_id,
                storage_key=storage_key,
                description=description,
                position=last + 1,
            )
            s.add(row)
            s.flush()
            return _item(row)

    def update_item(
        self, personnel_id: uuid.UUID, item_id: uuid.UUID, changes: dict[str, Any]
    ) -> dict | None:
        with self._transaction() as s:
            s.execute(
                select(PersonnelRow.id).where(PersonnelRow.id == personnel_id).with_for_update()
            )
            rows = list(
                s.execute(
                    select(PortfolioItemRow)
                    .where(PortfolioItemRow.personnel_id == personnel_id)
                    .order_by(PortfolioItemRow.position)
                ).scalars()
            )
            target = next((r for r in rows if r.id == item_id), None)
            if target is None:
                return None
            if "description" in changes:
                target.description = changes["description"]
            if changes.get("position") is not None:
                rows.remove(target)
                rows.insert(min(max(changes["position"], 0), len(rows)), target)
                for index, row in enumerate(rows):
                    row.position = index
            s.flush()
            return _item(target)

    def delete_item(self, personnel_id: uuid.UUID, item_id: uuid.UUID, organization_id: uuid.UUID) -> bool:
        """Delete, close the gap and queue the S3 object removal (outbox)."""
        with self._transaction() as s:
            s.execute(
                select(PersonnelRow.id).where(PersonnelRow.id == personnel_id).with_for_update()
            )
            row = s.get(PortfolioItemRow, item_id)
            if row is None or row.personnel_id != personnel_id:
                return False
            key = row.storage_key
            s.delete(row)
            s.flush()
            rest = s.execute(
                select(PortfolioItemRow)
                .where(PortfolioItemRow.personnel_id == personnel_id)
                .order_by(PortfolioItemRow.position)
            ).scalars()
            for index, other in enumerate(rest):
                other.position = index
            s.add(
                outbox_event(
                    aggregate_type="portfolio_item",
                    aggregate_id=item_id,
                    organization_id=organization_id,
                    event_type="storage.object_deleted",
                    payload={"storage_key": key},
                )
            )
            return True
