"""Review repository: reviews of masters and their denormalised rating."""
from __future__ import annotations

import uuid
from decimal import ROUND_HALF_UP, Decimal

from psycopg.errors import UniqueViolation
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models.customer import CustomerRow
from database.models.personnel import PersonnelRow
from database.models.review import ReviewRow
from services.exceptions import ConflictError
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor

from .base import BaseSqlRepository


class SqlReviewRepository(BaseSqlRepository):
    """Every write recomputes ``personnel.rating_avg`` / ``rating_count`` in the same transaction.

    The master's row is locked first, so two reviews arriving together cannot both
    aggregate a stale set.
    """

    def add(
        self,
        review_id: uuid.UUID,
        organization_id: uuid.UUID,
        booking_id: uuid.UUID,
        customer_id: uuid.UUID,
        personnel_id: uuid.UUID,
        rating: int,
        comment: str | None,
    ) -> dict:
        row = ReviewRow(
            id=review_id,
            organization_id=organization_id,
            booking_id=booking_id,
            customer_id=customer_id,
            personnel_id=personnel_id,
            rating=rating,
            comment=comment,
            status="published",
        )
        try:
            with self._transaction() as s:
                s.get(PersonnelRow, personnel_id, with_for_update=True)
                s.add(row)
                s.flush()
                self._recalculate(s, personnel_id)
                s.refresh(row)
                return self._to_dict(row)
        except IntegrityError as exc:
            if isinstance(exc.orig, UniqueViolation):
                raise ConflictError("This visit has already been reviewed") from exc
            raise

    def get(self, review_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.get(ReviewRow, review_id)
            return self._to_dict(row) if row is not None else None

    def get_for_booking(self, booking_id: uuid.UUID) -> dict | None:
        with self._session() as s:
            row = s.execute(
                select(ReviewRow).where(ReviewRow.booking_id == booking_id)
            ).scalar_one_or_none()
            return self._to_dict(row) if row is not None else None

    def set_status(self, review_id: uuid.UUID, status: str) -> dict | None:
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
                self._recalculate(s, row.personnel_id)
            s.refresh(row)
            return self._to_dict(row)

    def list_for_personnel(
        self,
        personnel_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]:
        """Published reviews, newest first (``ix_reviews_personnel_created``)."""
        limit_val = clamp_limit(limit)
        stmt = (
            select(ReviewRow, CustomerRow.first_name)
            .join(CustomerRow, CustomerRow.id == ReviewRow.customer_id)
            .where(ReviewRow.personnel_id == personnel_id, ReviewRow.status == "published")
        )
        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    ReviewRow.created_at < cursor_ts,
                    and_(ReviewRow.created_at == cursor_ts, ReviewRow.id < cursor_id),
                )
            )
        stmt = stmt.order_by(ReviewRow.created_at.desc(), ReviewRow.id.desc()).limit(limit_val + 1)

        with self._session() as s:
            rows = list(s.execute(stmt).all())
            next_cursor = None
            if len(rows) > limit_val:
                rows = rows[:limit_val]
                next_cursor = encode_cursor(rows[-1][0].created_at, rows[-1][0].id)
            return [self._to_dict(r, author=first_name) for r, first_name in rows], next_cursor

    # ------------------------------------------------------------------
    @staticmethod
    def _recalculate(s: Session, personnel_id: uuid.UUID) -> None:
        count, avg = s.execute(
            select(func.count(ReviewRow.id), func.avg(ReviewRow.rating)).where(
                ReviewRow.personnel_id == personnel_id, ReviewRow.status == "published"
            )
        ).one()
        rating = (
            Decimal(str(avg)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if avg is not None
            else Decimal("0.00")
        )
        s.execute(
            update(PersonnelRow)
            .where(PersonnelRow.id == personnel_id)
            .values(rating_avg=rating, rating_count=count)
        )

    @staticmethod
    def _to_dict(r: ReviewRow, author: str | None = None) -> dict:
        return {
            "id": r.id,
            "organization_id": r.organization_id,
            "booking_id": r.booking_id,
            "customer_id": r.customer_id,
            "personnel_id": r.personnel_id,
            "rating": r.rating,
            "comment": r.comment,
            "status": r.status,
            "author": author,
            "created_at": r.created_at,
        }
