"""Portfolio storage. ``(personnel_id, position)`` is a DEFERRABLE unique constraint, so a
reorder may pass through duplicate positions inside one transaction."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.misc import PortfolioItemRow
from database.models.personnel import PersonnelRow
from services.portfolio.records import PortfolioItemRecord
from services.portfolio.repository import AbstractPortfolioRepository

from .base import BaseSqlRepository, to_record
from .outbox import outbox_event

MAX_ITEMS = 50


def _item(r: PortfolioItemRow) -> PortfolioItemRecord:
    return to_record(PortfolioItemRecord, r)


class SqlPortfolioRepository(BaseSqlRepository, AbstractPortfolioRepository):
    def list_items(self, personnel_id: uuid.UUID) -> list[PortfolioItemRecord]:
        with self._session() as s:
            rows = s.execute(
                select(PortfolioItemRow)
                .where(PortfolioItemRow.personnel_id == personnel_id)
                .order_by(PortfolioItemRow.position)
            ).scalars()
            return [_item(r) for r in rows]

    def get_item(self, personnel_id: uuid.UUID, item_id: uuid.UUID) -> PortfolioItemRecord | None:
        with self._session() as s:
            row = s.get(PortfolioItemRow, item_id)
            return _item(row) if row and row.personnel_id == personnel_id else None

    def add_item(
        self, personnel_id: uuid.UUID, storage_key: str, description: str
    ) -> PortfolioItemRecord | None:
        """Append; ``None`` when the master already has ``MAX_ITEMS``."""
        with self._transaction() as s:
            # Serialise writers of the same master so positions stay gapless.
            _lock_master(s, personnel_id)
            items = _ordered(s, personnel_id)
            if len(items) >= MAX_ITEMS:
                return None
            position = items[-1].position + 1 if items else 0
            row = PortfolioItemRow(
                id=uuid.uuid4(),
                personnel_id=personnel_id,
                storage_key=storage_key,
                description=description,
                position=position,
            )
            s.add(row)
            s.flush()
            return _item(row)

    def update_item(
        self, personnel_id: uuid.UUID, item_id: uuid.UUID, changes: dict[str, Any]
    ) -> PortfolioItemRecord | None:
        with self._transaction() as s:
            _lock_master(s, personnel_id)
            items = _ordered(s, personnel_id)
            target = next((r for r in items if r.id == item_id), None)
            if target is None:
                return None
            if "description" in changes:
                target.description = changes["description"]
            if changes.get("position") is not None:
                items.remove(target)
                items.insert(min(max(changes["position"], 0), len(items)), target)
                _renumber(items)
            s.flush()
            return _item(target)

    def delete_item(
        self, personnel_id: uuid.UUID, item_id: uuid.UUID, organization_id: uuid.UUID
    ) -> bool:
        """Delete, close the gap and queue the S3 object removal (outbox)."""
        with self._transaction() as s:
            _lock_master(s, personnel_id)
            row = s.get(PortfolioItemRow, item_id)
            if row is None or row.personnel_id != personnel_id:
                return False
            s.delete(row)
            s.flush()
            _renumber(_ordered(s, personnel_id))
            s.add(_object_deleted(item_id, organization_id, row.storage_key))
            return True


def _lock_master(s: Session, personnel_id: uuid.UUID) -> None:
    s.execute(select(PersonnelRow.id).where(PersonnelRow.id == personnel_id).with_for_update())


def _ordered(s: Session, personnel_id: uuid.UUID) -> list[PortfolioItemRow]:
    stmt = (
        select(PortfolioItemRow)
        .where(PortfolioItemRow.personnel_id == personnel_id)
        .order_by(PortfolioItemRow.position)
    )
    return list(s.execute(stmt).scalars())


def _renumber(items: list[PortfolioItemRow]) -> None:
    for index, row in enumerate(items):
        row.position = index


def _object_deleted(item_id: uuid.UUID, organization_id: uuid.UUID, key: str) -> Any:
    return outbox_event(
        aggregate_type="portfolio_item",
        aggregate_id=item_id,
        organization_id=organization_id,
        event_type="storage.object_deleted",
        payload={"storage_key": key},
    )
