"""Review storage contract (abstract repository)."""
from __future__ import annotations

import uuid
from abc import abstractmethod

from services.pagination import DEFAULT_LIMIT
from services.reviews.records import NewReview, ReviewRecord
from services.shared.base_repository import BaseRepository


class AbstractReviewRepository(BaseRepository):
    """Review storage. Implemented by ``database.repositories.review.SqlReviewRepository``."""

    @abstractmethod
    def add(self, new: NewReview) -> ReviewRecord:
        ...

    @abstractmethod
    def get(self, review_id: uuid.UUID) -> ReviewRecord | None:
        ...

    @abstractmethod
    def get_for_booking(self, booking_id: uuid.UUID) -> ReviewRecord | None:
        ...

    @abstractmethod
    def set_status(self, review_id: uuid.UUID, status: str) -> ReviewRecord | None:
        """Publish / hide a review (moderation); the master's rating follows."""

    @abstractmethod
    def list_for_personnel(
        self,
        personnel_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[ReviewRecord], str | None]:
        """Published reviews, newest first (``ix_reviews_personnel_created``)."""
