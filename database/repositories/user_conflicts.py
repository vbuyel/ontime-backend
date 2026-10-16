"""Unique violations of the account tables, as user-facing conflicts."""
from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from psycopg.errors import UniqueViolation
from sqlalchemy.exc import IntegrityError

from services.exceptions import ConflictError

_BY_CONSTRAINT = (
    ("email", "Email already registered"),
    ("phone", "A customer with this phone already exists"),
    ("personnel", "This personnel member already has an account"),
)


def conflict_from(exc: IntegrityError) -> ConflictError | None:
    """Map a unique violation to a ``ConflictError`` (else ``None``)."""
    if not isinstance(exc.orig, UniqueViolation):
        return None
    constraint = getattr(exc.orig.diag, "constraint_name", None) or ""
    for marker, message in _BY_CONSTRAINT:
        if marker in constraint:
            return ConflictError(message)
    return ConflictError("Resource already exists")


@contextmanager
def account_conflicts() -> Generator[None]:
    try:
        yield
    except IntegrityError as exc:
        conflict = conflict_from(exc)
        if conflict:
            raise conflict from exc
        raise
