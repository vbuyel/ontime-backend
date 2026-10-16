"""
Base SQL repository abstraction.

OOP & SOLID architecture:
- BaseSqlRepository encapsulates session lifecycle and transaction boundaries.
- Provides reusable context managers `_session()` (read) and `_transaction()` (atomic write).
- Adheres to OCP (behavior extensible by inheritance) and DIP (abstract sessionmaker injection).
"""
from __future__ import annotations

import dataclasses
from abc import ABC
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any, cast

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from services.shared.base_record import BaseRecord

SessionMaker = sessionmaker[Session]


class BaseSqlRepository(ABC):
    """
    Abstract base class for all PostgreSQL repositories.

    Subclasses inherit session factory handling and transaction lifecycle management.
    """

    def __init__(self, session_factory: SessionMaker) -> None:
        self._sf = session_factory

    @contextmanager
    def _session(self) -> Generator[Session]:
        """Provide a scoped session context for reads or manual commit management."""
        with self._sf() as session:
            yield session

    @contextmanager
    def _transaction(self) -> Generator[Session]:
        """
        Provide an atomic transaction context.

        Automatically begins a transaction, commits on successful block exit,
        or rolls back if an exception occurs.
        """
        with self._sf() as session, session.begin():
            yield session


def like_pattern(term: str) -> str:
    """``%term%`` for ``ILIKE ... ESCAPE '\\'`` with the user's wildcards neutralised."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def to_record[R: BaseRecord](cls: type[R], row: object, **overrides: Any) -> R:
    """Build *cls* from the same-named attributes of an ORM *row*; *overrides* win."""
    fields = dataclasses.fields(cast(Any, cls))
    names = [f.name for f in fields if f.name not in overrides]
    values = {name: getattr(row, name) for name in names}
    return cls(**values, **overrides)


@contextmanager
def conflicts_on(
    violation: type[Exception], error: Callable[[], Exception]
) -> Generator[None]:
    """Turn an ``IntegrityError`` caused by *violation* into the domain error *error()*."""
    try:
        yield
    except IntegrityError as exc:
        if isinstance(exc.orig, violation):
            raise error() from exc
        raise
