"""PostgreSQL advisory locks: cluster-wide mutual exclusion for scheduled jobs."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, text

from services.logging import get_logger

log = get_logger(__name__)

# Keeps our keys out of the way of any other advisory-lock user of this database.
LOCK_NAMESPACE = 0x4F4E_0000


@contextmanager
def advisory_lock(engine: Engine, job_id: int) -> Iterator[bool]:
    """Try to take the lock for *job_id*; yields whether this caller got it.

    The lock is session-level, so it is held on a dedicated connection for as long as
    the ``with`` body runs (the body itself uses other pooled connections). It is
    released explicitly: a pooled connection stays open after ``close()``, and an
    unreleased lock would block the job forever. If the release fails the connection
    is invalidated, which makes PostgreSQL drop the lock with the session.
    """
    key = LOCK_NAMESPACE + job_id
    conn = engine.connect()
    acquired = False
    try:
        acquired = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar())
        conn.commit()
        yield acquired
    finally:
        if acquired:
            try:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                conn.commit()
            except Exception:
                log.error("worker.advisory_unlock_failed", job_id=job_id)
                conn.invalidate()
        conn.close()
