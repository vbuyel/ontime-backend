"""Review service contract (abstract base class)."""
from __future__ import annotations

from abc import abstractmethod

from services.bookings.models import Booking
from services.pagination import DEFAULT_LIMIT, Page
from services.reviews.models import PublicReview, Review, ReviewCreate
from services.shared.base_service import BaseService


class AbstractReviewService(BaseService):
    """Review use cases. Implemented by ``services.reviews.service.ReviewService``."""

    @abstractmethod
    def create(self, booking: Booking, data: ReviewCreate) -> Review:
        """Review *booking* (the caller has already proven it is theirs)."""

    @abstractmethod
    def get(self, review_id: str) -> Review:
        ...

    @abstractmethod
    def get_for_organization(self, organization_id: str, review_id: str) -> Review:
        """Tenant-scoped lookup: another organization's review is a 404."""

    @abstractmethod
    def hide(self, organization_id: str, review_id: str) -> Review:
        """Moderation: hide a review; the master's rating is recalculated."""

    @abstractmethod
    def list_for_personnel(
        self, personnel_id: str, cursor: str | None = None, limit: int = DEFAULT_LIMIT
    ) -> Page[PublicReview]:
        ...
