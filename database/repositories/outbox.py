"""Transactional outbox: writing events (helper) and delivering them (relay storage)."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select

from database.models.booking import DomainOutboxRow
from services.logging import get_logger
from services.outbox.repository import AbstractOutboxRepository
from services.shared.events import DomainEvent
from services.shared.retry import BatchResult, RetryPolicy

from .base import BaseSqlRepository
from .retrying_delivery import RetryingDelivery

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


class OutboxDelivery(RetryingDelivery[DomainOutboxRow]):
    def mark_done(self, row: DomainOutboxRow, now: datetime) -> None:
        row.published_at = now
        row.last_error = None

    def mark_dead(self, row: DomainOutboxRow, now: datetime) -> None:
        row.dead_at = now
        # The alert hook: ship ERROR logs of this event to monitoring.
        log.error("outbox.dead_letter", **_describe(row))

    def log_retry(self, row: DomainOutboxRow) -> None:
        log.warning("outbox.delivery_failed", **_describe(row))


def _describe(row: DomainOutboxRow) -> dict[str, Any]:
    return {
        "outbox_id": str(row.id),
        "event_type": row.event_type,
        "attempts": row.attempts,
        "error": row.last_error,
    }


def _as_event(row: DomainOutboxRow) -> DomainEvent:
    return DomainEvent(
        name=row.event_type, data=dict(row.payload), occurred_at=row.occurred_at, id=str(row.id)
    )


class SqlOutboxRepository(BaseSqlRepository, AbstractOutboxRepository):
    """Relay-side storage: claim pending events, deliver, record the outcome."""

    def process_pending(
        self, deliver: Callable[[DomainEvent], None], policy: RetryPolicy
    ) -> BatchResult:
        """Deliver up to ``policy.limit`` due events, oldest first (see ``RetryingDelivery``)."""
        due = (
            select(DomainOutboxRow)
            .where(
                DomainOutboxRow.published_at.is_(None),
                DomainOutboxRow.dead_at.is_(None),
                DomainOutboxRow.next_attempt_at <= func.now(),
            )
            .order_by(DomainOutboxRow.occurred_at, DomainOutboxRow.id)
            .limit(policy.limit)
            .with_for_update(skip_locked=True)
        )
        with self._transaction() as s:
            rows = s.execute(due).scalars().all()
            return OutboxDelivery(policy).run(rows, lambda row: deliver(_as_event(row)))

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
