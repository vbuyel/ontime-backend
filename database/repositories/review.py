"""Review repository: reviews of masters and their denormalised rating.

Every write recomputes ``personnel.rating_avg`` / ``rating_count`` in the same
transaction. The master's row is locked first, so two reviews arriving together
cannot both aggregate a stale set.
"""
from __future__ import annotations

import dataclasses
import uuid
from decimal import ROUND_HALF_UP, Decimal

from psycopg.errors import UniqueViolation
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from database.models.customer import CustomerRow
from database.models.personnel import PersonnelRow
from database.models.review import ReviewRow
from services.exceptions import ConflictError
from services.pagination import DEFAULT_LIMIT
from services.reviews.records import NewReview, ReviewRecord
from services.reviews.repository import AbstractReviewRepository

from .base import BaseSqlRepository, conflicts_on, to_record
from .paging import Keyset

_NEWEST_FIRST = Keyset(ReviewRow.created_at, ReviewRow.id, descending=True)


def _record(row: ReviewRow, author: str | None = None) -> ReviewRecord:
    return to_record(ReviewRecord, row, author=author)


class SqlReviewRepository(BaseSqlRepository, AbstractReviewRepository):
    def add(self, new: NewReview) -> ReviewRecord:
        row = ReviewRow(**dataclasses.asdict(new), status="published")
        already = conflicts_on(
            UniqueViolation, lambda: ConflictError("This visit has already been reviewed")
        )
        with already, self._transaction() as s:
            s.get(PersonnelRow, new.personnel_id, with_for_update=True)
            s.add(row)
            s.flush()
            _recalculate(s, new.personnel_id)
            s.refresh(row)
            return _record(row)

    def get(self, review_id: uuid.UUID) -> ReviewRecord | None:
        with self._session() as s:
            row = s.get(ReviewRow, review_id)
            return _record(row) if row is not None else None

    def get_for_booking(self, booking_id: uuid.UUID) -> ReviewRecord | None:
        stmt = select(ReviewRow).where(ReviewRow.booking_id == booking_id)
        with self._session() as s:
            row = s.execute(stmt).scalar_one_or_none()
            return _record(row) if row is not None else None

    def set_status(self, review_id: uuid.UUID, status: str) -> ReviewRecord | None:
        """Publish / hide a review (moderation); the master's rating follows."""
        with self._transaction() as s:
            row = s.get(ReviewRow, review_id)
            if row is None:
                return None
            s.get(PersonnelRow, row.personnel_id, with_for_update=True)
            s.refresh(row, with_for_update=True)
            if row.status != status:
                row.status = status
                s.flush()
                _recalculate(s, row.personnel_id)
            s.refresh(row)
            return _record(row)

    def list_for_personnel(
        self,
        personnel_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[ReviewRecord], str | None]:
        """Published reviews, newest first (``ix_reviews_personnel_created``)."""
        stmt = (
            select(ReviewRow, CustomerRow.first_name)
            .join(CustomerRow, CustomerRow.id == ReviewRow.customer_id)
            .where(ReviewRow.personnel_id == personnel_id, ReviewRow.status == "published")
        )
        with self._session() as s:
            rows, next_cursor = _NEWEST_FIRST.page(s, stmt, cursor, limit, entities=False)
            return [_record(r, author=first_name) for r, first_name in rows], next_cursor


def _recalculate(s: Session, personnel_id: uuid.UUID) -> None:
    count, avg = s.execute(
        select(func.count(ReviewRow.id), func.avg(ReviewRow.rating)).where(
            ReviewRow.personnel_id == personnel_id, ReviewRow.status == "published"
        )
    ).one()
    rating = Decimal("0.00")
    if avg is not None:
        rating = Decimal(str(avg)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    s.execute(
        update(PersonnelRow)
        .where(PersonnelRow.id == personnel_id)
        .values(rating_avg=rating, rating_count=count)
    )
