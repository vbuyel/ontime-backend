"""
SQLAlchemy engine and session factory.

ACID note: READ COMMITTED isolation is the PostgreSQL default and is
sufficient here because the EXCLUDE USING gist constraint on `bookings`
enforces non-overlapping slots atomically at the storage level —
regardless of what the application sees between its read and write steps.
"""
from __future__ import annotations

import os

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

load_dotenv()


def _build_engine() -> Engine:
    url = os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://localhost/market_view",
    )
    return create_engine(
        url,
        # Keep a small pool — each sync worker thread reuses one connection.
        pool_size=5,
        max_overflow=10,
        # Drop and re-establish stale connections transparently.
        pool_pre_ping=True,
        isolation_level="READ COMMITTED",
    )


engine: Engine = _build_engine()

# expire_on_commit=False keeps ORM instances readable after session.commit()
# without triggering extra SELECT statements.
SessionFactory: sessionmaker[Session] = sessionmaker(
    bind=engine,
    expire_on_commit=False,
)
