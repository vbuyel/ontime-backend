"""Booking ports: policies that may veto a new booking."""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod


class AbstractBookingPolicy(ABC):
    """A rule a new booking must pass; raises a ``DomainError`` to veto it."""

    @abstractmethod
    def check(self, organization_id: uuid.UUID, payment_type: str) -> None: ...
