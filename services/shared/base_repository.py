"""Root of the repository (storage port) hierarchy.

Each domain declares its storage contract as an abstract class inheriting
``BaseRepository`` (``services/<domain>/repository.py``). The PostgreSQL
implementations in ``database/repositories`` inherit both that contract and
``BaseSqlRepository`` (session / transaction handling)::

    BaseRepository                         BaseSqlRepository
    └── AbstractBookingRepository          │
        └──────────── SqlBookingRepository ┘
"""
from __future__ import annotations

from abc import ABC


class BaseRepository(ABC):
    """Marker root for all storage contracts; the domain layer depends only on these."""
