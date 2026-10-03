"""
SQLAlchemy engine and session factory.

ACID note: READ COMMITTED isolation is the PostgreSQL default and is
sufficient here because the EXCLUDE USING gist constraint on `bookings`
enforces non-overlapping slots atomically at the storage level —
regardless of what the application sees between its read and write steps.
"""
from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from core.config import settings


def _build_engine() -> Engine:
    return create_engine(
        settings.database_url,
        # Keep a small pool — each sync worker thread reuses one connection.
        pool_size=5,
        max_overflow=10,
        # Drop and re-establish stale connections transparently.
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
        # Fail fast when the database is unreachable (readiness probe, worker loop).
        connect_args={"connect_timeout": 5},
    )


engine: Engine = _build_engine()

# expire_on_commit=False keeps ORM instances readable after session.commit()
# without triggering extra SELECT statements.
SessionFactory: sessionmaker[Session] = sessionmaker(
    bind=engine,
    expire_on_commit=False,
)
