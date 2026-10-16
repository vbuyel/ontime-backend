"""Review domain models."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ReviewStatus(StrEnum):
    PUBLISHED = "published"
    HIDDEN = "hidden"


class ReviewCreate(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)


class Review(BaseModel):
    """A review as the business / its author sees it."""

    id: str
    booking_id: str
    personnel_id: str
    rating: int
    comment: str | None = None
    status: ReviewStatus
    created_at: datetime


class PublicReview(BaseModel):
    """A published review on a master's public page (author = first name only)."""

    id: str
    rating: int
    comment: str | None = None
    author: str | None = None
    created_at: datetime
