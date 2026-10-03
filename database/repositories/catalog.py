"""Catalog (Services) repository implementation."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from psycopg.errors import ExclusionViolation
from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.exc import IntegrityError

from database.models.booking import BookingRow
from database.models.catalog import ServiceRow
from database.models.personnel import PersonnelServiceRow
from services.exceptions import ConflictError
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository, like_pattern
from .booking import _is_live, _outbox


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

    def get(self, item_id: uuid.UUID, include_deleted: bool = False) -> dict | None:
        with self._session() as s:
            row = s.get(ServiceRow, item_id)
            if row is None or (row.deleted_at is not None and not include_deleted):
                return None
            return self._to_dict(row)

    def update(self, item_id: uuid.UUID, changes: dict[str, Any]) -> dict | None:
        """Apply a partial update; ``None`` when the service does not exist (or is deleted).

        A price or duration change bumps ``version``. A new duration also reaches the
        client's *future* bookings of this service (open question A.8 -> yes): their
        ``ends_at`` is recomputed, the price snapshot stays. If a longer duration would
        collide with the next booking of the same master the whole change is refused.
        """
        moved: list[tuple[uuid.UUID, uuid.UUID]] = []
        try:
            with self._transaction() as s:
                row = s.get(ServiceRow, item_id, with_for_update=True)
                if row is None or row.deleted_at is not None:
                    return None

                versioned = False
                for field in ("name", "active"):
                    if field in changes:
                        setattr(row, field, changes[field])
                if "cost" in changes and Decimal(str(changes["cost"])) != row.cost:
                    row.cost = Decimal(str(changes["cost"]))
                    versioned = True
                duration_changed = (
                    "duration_minutes" in changes
                    and changes["duration_minutes"] != row.duration_minutes
                )
                if duration_changed:
                    row.duration_minutes = changes["duration_minutes"]
                    versioned = True
                if versioned:
                    row.version += 1
                s.flush()

                if duration_changed:
                    moved = list(
                        s.execute(
                            update(BookingRow)
                            .where(
                                BookingRow.service_id == item_id,
                                _is_live(),
                                BookingRow.starts_at > datetime.now(UTC),
                            )
                            .values(
                                ends_at=BookingRow.starts_at
                                + timedelta(minutes=row.duration_minutes)
                            )
                            .returning(BookingRow.id, BookingRow.organization_id)
                            .execution_options(synchronize_session=False)
                        ).all()
                    )
                    for booking_id, organization_id in moved:
                        s.add(_outbox(booking_id, organization_id, "booking.rescheduled"))
                s.refresh(row)
                return self._to_dict(row)
        except IntegrityError as exc:
            if isinstance(exc.orig, ExclusionViolation):
                raise ConflictError(
                    "The new duration overlaps other bookings of the same master"
                ) from exc
            raise

    def soft_delete(self, item_id: uuid.UUID) -> dict | None:
        """Retire a service: hidden from lists, no new bookings; existing ones are kept."""
        with self._transaction() as s:
            row = s.get(ServiceRow, item_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return None
            row.deleted_at = datetime.now(UTC)
            row.active = False
            s.execute(
                delete(PersonnelServiceRow).where(PersonnelServiceRow.service_id == item_id)
            )
            s.flush()
            return self._to_dict(row)

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
        active: bool | None = None,
        q: str | None = None,
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = select(ServiceRow).where(ServiceRow.deleted_at.is_(None))

        if organization_id is not None:
            stmt = stmt.where(ServiceRow.organization_id == organization_id)
        if active is not None:
            stmt = stmt.where(ServiceRow.active.is_(active))
        if q:
            stmt = stmt.where(ServiceRow.name.ilike(like_pattern(q), escape="\\"))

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
