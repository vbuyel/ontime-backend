"""Shared pydantic types for domain models."""
from __future__ import annotations

import uuid
from typing import Annotated

from pydantic import AfterValidator


def _canonical_uuid(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise ValueError("Invalid UUID") from None


# A string that must be a valid UUID; normalised to the canonical lowercase form.
# Invalid input is rejected by pydantic (HTTP 422) instead of crashing later (500).
UUIDStr = Annotated[str, AfterValidator(_canonical_uuid)]
