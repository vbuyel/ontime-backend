"""Notification repository implementation."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from core.privacy import scrub_emails
from database.models.notification import NotificationRow
from services.logging import get_logger
from services.pagination import DEFAULT_LIMIT, clamp_limit, decode_cursor, encode_cursor
from services.shared.retry import BatchResult, PermanentDeliveryError, truncate_error

from .base import BaseSqlRepository

log = get_logger(__name__)


class SqlNotificationRepository(BaseSqlRepository):
    """In-app notification log and the outgoing e-mail / Telegram queues."""

    def add(
        self,
        notification_id: uuid.UUID,
        organization_id: uuid.UUID | None,
        booking_id: uuid.UUID | None,
        kind: str,
        *,
        channel: str = "internal",
        status: str = "sent",
        recipient: str | None = None,
        template: str | None = None,
        payload: dict | None = None,
        dedupe_key: str | None = None,
    ) -> dict | None:
        """Insert a row; ``None`` when ``dedupe_key`` already exists (idempotent enqueue)."""
        now = datetime.now(UTC)
        with self._transaction() as s:
            inserted = s.execute(
                pg_insert(NotificationRow)
                .values(
                    id=notification_id,
                    organization_id=organization_id,
                    booking_id=booking_id,
                    kind=kind,
                    channel=channel,
                    status=status,
                    recipient=recipient,
                    template=template,
                    payload=payload,
                    dedupe_key=dedupe_key,
                    sent_at=now if status == "sent" else None,
                )
                .on_conflict_do_nothing()
                .returning(NotificationRow.id)
            ).first()
        if inserted is None:
            return None
        return {
            "id": notification_id,
            "booking_id": booking_id,
            "organization_id": organization_id,
            "kind": kind,
            "channel": channel,
            "status": status,
        }

    def exists_dedupe_key(self, dedupe_key: str) -> bool:
        with self._session() as s:
            return (
                s.execute(
                    select(NotificationRow.id).where(NotificationRow.dedupe_key == dedupe_key)
                ).first()
                is not None
            )

    def dispatch_queued(
        self,
        send: Callable[[dict], None],
        *,
        limit: int,
        max_attempts: int,
        backoff: Callable[[int], timedelta],
        channel: str = "email",
    ) -> BatchResult:
        """Send up to *limit* due messages of *channel*; ``send`` raises to signal a failure.

        ``SKIP LOCKED``: concurrent workers never pick the same message. A failed
        message is retried with back-off and ends as ``failed`` after *max_attempts*
        (at once for a ``PermanentDeliveryError``). Once final, the payload (possibly
        a one-time link) is erased.
        """
        done = retried = dead = 0
        with self._transaction() as s:
            rows = (
                s.execute(
                    select(NotificationRow)
                    .where(
                        NotificationRow.channel == channel,
                        NotificationRow.status == "queued",
                        NotificationRow.next_attempt_at <= func.now(),
                    )
                    .order_by(NotificationRow.next_attempt_at, NotificationRow.id)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
            for row in rows:
                now = datetime.now(UTC)
                try:
                    send(
                        {
                            "id": row.id,
                            "channel": row.channel,
                            "kind": row.kind,
                            "recipient": row.recipient,
                            "template": row.template,
                            "payload": dict(row.payload or {}),
                        }
                    )
                except Exception as exc:
                    row.attempts += 1
                    row.last_error = scrub_emails(truncate_error(exc))
                    if row.attempts >= max_attempts or isinstance(exc, PermanentDeliveryError):
                        row.status = "failed"
                        row.payload = None
                        dead += 1
                        log.error(
                            "notification.delivery_failed_permanently",
                            channel=row.channel,
                            notification_id=str(row.id),
                            kind=row.kind,
                            attempts=row.attempts,
                            error=row.last_error,
                        )
                    else:
                        row.next_attempt_at = now + backoff(row.attempts)
                        retried += 1
                        log.warning(
                            "notification.delivery_retry",
                            channel=row.channel,
                            notification_id=str(row.id),
                            kind=row.kind,
                            attempts=row.attempts,
                            error=row.last_error,
                        )
                else:
                    row.status = "sent"
                    row.sent_at = now
                    row.payload = None
                    row.last_error = None
                    done += 1
        return BatchResult(done=done, retried=retried, dead=dead)

    def list_all(
        self,
        organization_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[dict], str | None]:
        limit_val = clamp_limit(limit)
        stmt = select(NotificationRow)

        if organization_id is not None:
            stmt = stmt.where(NotificationRow.organization_id == organization_id)

        if cursor:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    NotificationRow.created_at > cursor_ts,
                    and_(
                        NotificationRow.created_at == cursor_ts,
                        NotificationRow.id > cursor_id,
                    ),
                )
            )

        stmt = stmt.order_by(
            NotificationRow.created_at.asc(), NotificationRow.id.asc()
        ).limit(limit_val + 1)

        with self._session() as s:
            rows = list(s.execute(stmt).scalars().all())

            next_cursor = None
            if len(rows) > limit_val:
                items = rows[:limit_val]
                next_cursor = encode_cursor(items[-1].created_at, items[-1].id)
            else:
                items = rows

            return [
                {
                    "id": r.id,
                    "booking_id": r.booking_id,
                    "organization_id": r.organization_id,
                    "kind": r.kind,
                    "channel": r.channel,
                    "status": r.status,
                    "created_at": r.created_at,
                }
                for r in items
            ], next_cursor
