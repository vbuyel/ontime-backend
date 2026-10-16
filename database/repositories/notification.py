"""Notification repository: the in-app log and the outgoing e-mail / Telegram queues."""
from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from core.privacy import scrub_emails
from database.models.notification import NotificationRow
from services.logging import get_logger
from services.notifications.records import (
    NewNotification,
    NotificationRecord,
    QueuedMessageRecord,
)
from services.notifications.repository import AbstractNotificationRepository
from services.pagination import DEFAULT_LIMIT
from services.shared.retry import BatchResult, PermanentDeliveryError, RetryPolicy, truncate_error

from .base import BaseSqlRepository, to_record
from .paging import Keyset
from .retrying_delivery import RetryingDelivery

log = get_logger(__name__)
_KEYSET = Keyset(NotificationRow.created_at, NotificationRow.id)


class MessageDelivery(RetryingDelivery[NotificationRow]):
    """A failed message ends as ``failed`` after the last attempt — at once for a
    ``PermanentDeliveryError``. Once final, the payload (possibly a one-time link) is erased."""

    def describe(self, exc: Exception) -> str:
        return scrub_emails(truncate_error(exc))

    def is_final(self, row: NotificationRow, exc: Exception) -> bool:
        return super().is_final(row, exc) or isinstance(exc, PermanentDeliveryError)

    def mark_done(self, row: NotificationRow, now: datetime) -> None:
        row.status = "sent"
        row.sent_at = now
        row.payload = None
        row.last_error = None

    def mark_dead(self, row: NotificationRow, now: datetime) -> None:
        row.status = "failed"
        row.payload = None
        log.error("notification.delivery_failed_permanently", **_describe(row))

    def log_retry(self, row: NotificationRow) -> None:
        log.warning("notification.delivery_retry", **_describe(row))


def _describe(row: NotificationRow) -> dict[str, Any]:
    return {
        "channel": row.channel,
        "notification_id": str(row.id),
        "kind": row.kind,
        "attempts": row.attempts,
        "error": row.last_error,
    }


def _queued(row: NotificationRow) -> QueuedMessageRecord:
    return to_record(QueuedMessageRecord, row, payload=dict(row.payload or {}))


class SqlNotificationRepository(BaseSqlRepository, AbstractNotificationRepository):
    def add(self, new: NewNotification) -> NotificationRecord | None:
        """Insert a row; ``None`` when ``dedupe_key`` already exists (idempotent enqueue)."""
        now = datetime.now(UTC)
        values = dataclasses.asdict(new) | {"sent_at": now if new.status == "sent" else None}
        insert = pg_insert(NotificationRow).values(**values).on_conflict_do_nothing()
        with self._transaction() as s:
            inserted = s.execute(insert.returning(NotificationRow.id)).first()
        if inserted is None:
            return None
        return NotificationRecord(
            id=new.id,
            booking_id=new.booking_id,
            organization_id=new.organization_id,
            kind=new.kind,
            channel=new.channel,
            status=new.status,
            created_at=now,
        )

    def exists_dedupe_key(self, dedupe_key: str) -> bool:
        stmt = select(NotificationRow.id).where(NotificationRow.dedupe_key == dedupe_key)
        with self._session() as s:
            return s.execute(stmt).first() is not None

    def dispatch_queued(
        self,
        send: Callable[[QueuedMessageRecord], None],
        policy: RetryPolicy,
        channel: str = "email",
    ) -> BatchResult:
        """Send up to ``policy.limit`` due messages of *channel*; ``send`` raises on failure."""
        due = (
            select(NotificationRow)
            .where(
                NotificationRow.channel == channel,
                NotificationRow.status == "queued",
                NotificationRow.next_attempt_at <= func.now(),
            )
            .order_by(NotificationRow.next_attempt_at, NotificationRow.id)
            .limit(policy.limit)
            .with_for_update(skip_locked=True)
        )
        with self._transaction() as s:
            rows = s.execute(due).scalars().all()
            return MessageDelivery(policy).run(rows, lambda row: send(_queued(row)))

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[NotificationRecord], str | None]:
        stmt = select(NotificationRow)
        if organization_id is not None:
            stmt = stmt.where(NotificationRow.organization_id == organization_id)
        with self._session() as s:
            rows, next_cursor = _KEYSET.page(s, stmt, cursor, limit)
            return [to_record(NotificationRecord, r) for r in rows], next_cursor
