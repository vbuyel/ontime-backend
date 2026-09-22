"""
Base SQL repository abstraction.

OOP & SOLID architecture:
- BaseSqlRepository encapsulates session lifecycle and transaction boundaries.
- Provides reusable context managers `_session()` (read) and `_transaction()` (atomic write).
- Adheres to OCP (behavior extensible by inheritance) and DIP (abstract sessionmaker injection).
"""
from __future__ import annotations

from abc import ABC
from contextlib import contextmanager
from typing import Generator

from sqlalchemy.orm import Session, sessionmaker

SessionMaker = sessionmaker[Session]


class BaseSqlRepository(ABC):
    """
    Abstract base class for all PostgreSQL repositories.

    Subclasses inherit session factory handling and transaction lifecycle management.
    """

    def __init__(self, session_factory: SessionMaker) -> None:
        self._sf = session_factory

    @contextmanager
    def _session(self) -> Generator[Session, None, None]:
        """Provide a scoped session context for reads or manual commit management."""
        with self._sf() as session:
            yield session

    @contextmanager
    def _transaction(self) -> Generator[Session, None, None]:
        """
        Provide an atomic transaction context.

        Automatically begins a transaction, commits on successful block exit,
        or rolls back if an exception occurs.
        """
        with self._sf() as session:
            with session.begin():
                yield session
