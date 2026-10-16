"""Review moderation API v1 endpoints.

Creating a review lives at ``POST /bookings/{id}/review`` and listing at
``GET /personnel/{id}/reviews``.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from api.dependencies import get_review_service
from api.guards import ADMIN, require_role, tenant_id
from services.auth.models import CurrentUser
from services.reviews.base import AbstractReviewService
from services.reviews.models import Review

router = APIRouter(prefix="/reviews", tags=["reviews"])


@router.post("/{review_id}/hide", response_model=Review)
def hide_review(
    review_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(ADMIN)),
    service: AbstractReviewService = Depends(get_review_service),
) -> Review:
    """Moderation: take a review of the organization's master off the public page.

    The master's ``rating_avg`` / ``rating_count`` are recalculated. Idempotent.
    """
    return service.hide(tenant_id(user), str(review_id))
