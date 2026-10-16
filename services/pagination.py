"""
Cursor-based (keyset) pagination helpers.

Why keyset instead of offset?
  - OFFSET n scans and discards n rows on every page — O(n) cost.
  - Keyset uses WHERE (created_at, id) > (ts, id) with an index — O(log n).
  - Keyset is stable: inserting rows doesn't shift pages.

Cursor format: base64( ISO-8601-ts|uuid )
  Example: "2024-01-15T10:30:00+00:00|3fa85f64-..."

SOLID / SRP: this module owns cursor encoding/decoding only; repositories
             apply the cursor as a filter predicate.
"""
from __future__ import annotations

import base64
import uuid
from datetime import datetime
from typing import Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")

# Default and maximum page sizes.
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


class Page(BaseModel, Generic[T]):
    """
    Generic paginated response wrapper.

    Attributes:
        items:       The current page of results.
        next_cursor: Opaque token to fetch the next page.
                     None when this is the last page.
        limit:       The page size used for this request.
    """

    items: list[T]
    next_cursor: str | None
    limit: int


def encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    """Encode a (created_at, id) pair into an opaque cursor string."""
    raw = f"{created_at.isoformat()}|{row_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """
    Decode a cursor back to (created_at, id).

    Raises ValueError if the cursor is malformed.
    """
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        ts_str, id_str = raw.split("|", 1)
        return datetime.fromisoformat(ts_str), uuid.UUID(id_str)
    except Exception as exc:
        raise ValueError(f"Invalid pagination cursor: {cursor!r}") from exc


def clamp_limit(limit: int) -> int:
    """Clamp the requested page size to [1, MAX_LIMIT]."""
    return max(1, min(limit, MAX_LIMIT))
