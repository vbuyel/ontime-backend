"""Stripe subscription status -> our status, and Stripe timestamps."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from services.exceptions import NotFoundError

STRIPE_STATUS = {
    "trialing": "trialing",
    "active": "active",
    "past_due": "past_due",
    "unpaid": "unpaid",
    "canceled": "canceled",
    "incomplete": "past_due",
    "incomplete_expired": "canceled",
    "paused": "unpaid",
}


def from_ts(value: int | None) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if value else None


def parse_uuid(value: str, message: str = "Organization not found") -> uuid.UUID:
    """A path / tenant id; a malformed one is simply not found."""
    try:
        return uuid.UUID(value)
    except ValueError:
        raise NotFoundError(message) from None
