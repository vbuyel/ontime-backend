"""Root of the domain-service hierarchy.

Every domain service inherits ``BaseService`` through its own abstract contract
(``services/<domain>/base.py``), e.g.::

    BaseService
    └── AbstractBookingService      (services/bookings/base.py)
        └── BookingService          (services/bookings/service.py)

Collaborators are typed against the abstract contracts, never the concrete classes
(DIP), so any implementation — production or test double — can be substituted (LSP).
"""
from __future__ import annotations

from abc import ABC


class BaseService(ABC):
    """Marker root for all domain services; holds no state and no behaviour."""
