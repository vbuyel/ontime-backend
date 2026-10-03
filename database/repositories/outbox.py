"""Transactional outbox: writing events (helper) and delivering them (relay storage)."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select

from database.models.booking import DomainOutboxRow
from services.logging import get_logger
from services.shared.events import DomainEvent
from services.shared.retry import BatchResult, truncate_error

from .base import BaseSqlRepository

log = get_logger(__name__)


def outbox_event(
    *,
    aggregate_type: str,
    aggregate_id: uuid.UUID | None,
    organization_id: uuid.UUID | None,
    event_type: str,
    payload: dict[str, Any],
) -> DomainOutboxRow:
    """Build an outbox row; add it to the SAME session as the state change it describes."""
    return DomainOutboxRow(
        id=uuid.uuid4(),
        organization_id=organization_id,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        event_type=event_type,
        payload=payload,
    )


class SqlOutboxRepository(BaseSqlRepository):
    """Relay-side storage: claim pending events, deliver, record the outcome."""

    def process_pending(
        self,
        deliver: Callable[[DomainEvent], None],
        *,
        limit: int,
        max_attempts: int,
        backoff: Callable[[int], timedelta],
    ) -> BatchResult:
        """Deliver up to *limit* due events, oldest first.

        ``FOR UPDATE SKIP LOCKED`` makes concurrent relays disjoint: a row being
        delivered by one relay is invisible to the others, so nothing is sent twice
        by two live relays. A failure never rolls back the batch — it is recorded
        on the row (back-off, then dead-letter after *max_attempts*).
        """
        done = retried = dead = 0
        with self._transaction() as s:
            rows = (
                s.execute(
                    select(DomainOutboxRow)
                    .where(
                        DomainOutboxRow.published_at.is_(None),
                        DomainOutboxRow.dead_at.is_(None),
                        DomainOutboxRow.next_attempt_at <= func.now(),
                    )
                    .order_by(DomainOutboxRow.occurred_at, DomainOutboxRow.id)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
            for row in rows:
                event = DomainEvent(
                    name=row.event_type,
                    data=dict(row.payload),
                    occurred_at=row.occurred_at,
                    id=str(row.id),
                )
                now = datetime.now(UTC)
                try:
                    deliver(event)
                except Exception as exc:
                    row.attempts += 1
                    row.last_error = truncate_error(exc)
                    if row.attempts >= max_attempts:
                        row.dead_at = now
                        dead += 1
                        # The alert hook: ship ERROR logs of this event to monitoring.
                        log.error(
                            "outbox.dead_letter",
                            outbox_id=str(row.id),
                            event_type=row.event_type,
                            attempts=row.attempts,
                            error=row.last_error,
                        )
                    else:
                        row.next_attempt_at = now + backoff(row.attempts)
                        retried += 1
                        log.warning(
                            "outbox.delivery_failed",
                            outbox_id=str(row.id),
                            event_type=row.event_type,
                            attempts=row.attempts,
                            error=row.last_error,
                        )
                else:
                    row.published_at = now
                    row.last_error = None
                    done += 1
        return BatchResult(done=done, retried=retried, dead=dead)

    def purge_published(self, older_than: timedelta) -> int:
        """Delete delivered events older than *older_than* (retention)."""
        cutoff = datetime.now(UTC) - older_than
        with self._transaction() as s:
            result = s.execute(
                delete(DomainOutboxRow).where(
                    DomainOutboxRow.published_at.is_not(None),
                    DomainOutboxRow.published_at < cutoff,
                )
            )
            return result.rowcount or 0  # type: ignore[attr-defined]
