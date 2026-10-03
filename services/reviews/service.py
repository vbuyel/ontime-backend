"""Review domain service.

Rules (open question A.9): only the client of a ``completed`` visit may review it,
once, within ``REVIEW_WINDOW`` after the visit ended; a review cannot be edited
(only hidden by the business). The master's ``rating_avg`` / ``rating_count`` are
kept in step by the store, in the same transaction.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from services.bookings.models import Booking, BookingStatus
from services.exceptions import NotFoundError, ValidationError
from services.pagination import DEFAULT_LIMIT, Page

from .models import PublicReview, Review, ReviewCreate, ReviewStatus
from .protocols import ReviewStore

REVIEW_WINDOW = timedelta(days=2)


class ReviewService:
    def __init__(self, store: ReviewStore) -> None:
        self._store = store

    def create(self, booking: Booking, data: ReviewCreate) -> Review:
        """Review *booking* (the caller has already proven it is theirs)."""
        if booking.status != BookingStatus.COMPLETED:
            raise ValidationError("Only a completed visit can be reviewed")
        if datetime.now(UTC) > booking.end.astimezone(UTC) + REVIEW_WINDOW:
            raise ValidationError(
                f"Reviews are accepted for {REVIEW_WINDOW.days} days after the visit"
            )
        raw = self._store.add(
            review_id=uuid.uuid4(),
            organization_id=uuid.UUID(booking.organization_id),
            booking_id=uuid.UUID(booking.id),
            customer_id=uuid.UUID(booking.customer_id),
            personnel_id=uuid.UUID(booking.personnel_id),
            rating=data.rating,
            comment=(data.comment or "").strip() or None,
        )
        return self._to_domain(raw)

    def get(self, review_id: str) -> Review:
        try:
            pk = uuid.UUID(review_id)
        except ValueError:
            raise NotFoundError("Review not found") from None
        raw = self._store.get(pk)
        if raw is None:
            raise NotFoundError("Review not found")
        return self._to_domain(raw)

    def get_for_organization(self, organization_id: str, review_id: str) -> Review:
        """Tenant-scoped lookup: another organization's review is a 404."""
        pk = self._parse(review_id)
        raw = self._store.get(pk) if pk else None
        if raw is None or str(raw["organization_id"]) != organization_id:
            raise NotFoundError("Review not found")
        return self._to_domain(raw)

    def hide(self, organization_id: str, review_id: str) -> Review:
        """Moderation: hide a review; the master's rating is recalculated."""
        self.get_for_organization(organization_id, review_id)
        raw = self._store.set_status(uuid.UUID(review_id), ReviewStatus.HIDDEN.value)
        if raw is None:
            raise NotFoundError("Review not found")
        return self._to_domain(raw)

    def list_for_personnel(
        self, personnel_id: str, cursor: str | None = None, limit: int = DEFAULT_LIMIT
    ) -> Page[PublicReview]:
        pk = self._parse(personnel_id)
        if pk is None:
            raise NotFoundError("Personnel not found")
        items, next_cursor = self._store.list_for_personnel(pk, cursor=cursor, limit=limit)
        return Page(
            items=[
                PublicReview(
                    id=str(r["id"]),
                    rating=r["rating"],
                    comment=r["comment"],
                    author=r.get("author"),
                    created_at=r["created_at"],
                )
                for r in items
            ],
            next_cursor=next_cursor,
            limit=limit,
        )

    @staticmethod
    def _parse(value: str) -> uuid.UUID | None:
        try:
            return uuid.UUID(value)
        except ValueError:
            return None

    @staticmethod
    def _to_domain(raw: dict) -> Review:
        return Review(
            id=str(raw["id"]),
            booking_id=str(raw["booking_id"]),
            personnel_id=str(raw["personnel_id"]),
            rating=raw["rating"],
            comment=raw["comment"],
            status=ReviewStatus(raw["status"]),
            created_at=raw["created_at"],
        )
