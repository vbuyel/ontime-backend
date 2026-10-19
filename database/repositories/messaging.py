"""Telegram: account bindings, link tokens, support routing, notification preferences,
and the contact directory the notification fan-out reads."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models.features import (
    NotificationPreferenceRow,
    TelegramBindingRow,
    TelegramLinkTokenRow,
    TelegramMessageRow,
    TelegramUpdateRow,
)
from database.models.user import UserRow
from services.messaging.records import (
    DEFAULT_REMINDER_LEADS,
    NO_CONTACT,
    ContactRecord,
    PreferencesRecord,
)
from services.messaging.repository import AbstractMessagingRepository
from services.messaging.telegram import LinkResult

from .base import BaseSqlRepository
from .outbox import outbox_event

# A customer profile without an account (a walk-in client): e-mail only, via the profile.


class SqlMessagingRepository(BaseSqlRepository, AbstractMessagingRepository):
    # --- Preferences -------------------------------------------------------
    def get_preferences(self, user_id: uuid.UUID) -> PreferencesRecord:
        with self._session() as s:
            prefs = s.get(NotificationPreferenceRow, user_id)
            return PreferencesRecord(
                email_enabled=prefs.email_enabled if prefs else True,
                telegram_enabled=prefs.telegram_enabled if prefs else True,
                reminder_leads=_leads(prefs),
            )

    def set_preferences(
        self,
        user_id: uuid.UUID,
        email_enabled: bool,
        telegram_enabled: bool,
        reminder_leads: tuple[int, ...] | None = None,
    ) -> None:
        values: dict[str, Any] = {
            "email_enabled": email_enabled,
            "telegram_enabled": telegram_enabled,
        }
        if reminder_leads is not None:
            values["reminder_leads"] = list(reminder_leads)
        with self._transaction() as s:
            s.execute(
                pg_insert(NotificationPreferenceRow)
                .values(user_id=user_id, **values)
                .on_conflict_do_update(index_elements=["user_id"], set_=values)
            )

    # --- Bindings ----------------------------------------------------------
    def chat_for_user(self, user_id: uuid.UUID) -> int | None:
        with self._session() as s:
            row = s.get(TelegramBindingRow, user_id)
            return row.chat_id if row else None

    def customer_for_user(self, user_id: uuid.UUID) -> uuid.UUID | None:
        with self._session() as s:
            return s.execute(
                select(UserRow.customer_id).where(UserRow.id == user_id)
            ).scalar_one_or_none()

    def user_for_chat(self, chat_id: int) -> uuid.UUID | None:
        with self._session() as s:
            return s.execute(
                select(TelegramBindingRow.user_id).where(TelegramBindingRow.chat_id == chat_id)
            ).scalar_one_or_none()

    def unlink_user(self, user_id: uuid.UUID) -> bool:
        with self._transaction() as s:
            result = s.execute(
                delete(TelegramBindingRow).where(TelegramBindingRow.user_id == user_id)
            )
            return bool(result.rowcount)  # type: ignore[attr-defined]

    def unlink_chat(self, chat_id: int) -> bool:
        with self._transaction() as s:
            result = s.execute(
                delete(TelegramBindingRow).where(TelegramBindingRow.chat_id == chat_id)
            )
            return bool(result.rowcount)  # type: ignore[attr-defined]

    # --- Link tokens -------------------------------------------------------
    def create_link_token(
        self, token_hash: str, user_id: uuid.UUID, expires_at: datetime
    ) -> None:
        """Mint a token. A user has one pending link at a time: older ones are dropped."""
        with self._transaction() as s:
            s.execute(
                delete(TelegramLinkTokenRow).where(
                    or_(
                        TelegramLinkTokenRow.expires_at < datetime.now(UTC),
                        TelegramLinkTokenRow.user_id == user_id,
                    )
                )
            )
            s.add(TelegramLinkTokenRow(token=token_hash, user_id=user_id, expires_at=expires_at))

    def consume_link_token(self, token_hash: str, chat_id: int) -> LinkResult:
        """Single use: consume the token and bind *chat_id* to the user who minted it.

        The token is removed before anything else is checked, so a replay always fails.
        A chat that already belongs to a different user is refused, never rebound.
        """
        try:
            with self._transaction() as s:
                user_id = _take_link_token(s, token_hash)
                if user_id is None:
                    return LinkResult.INVALID
                owner = s.execute(
                    select(TelegramBindingRow.user_id)
                    .where(TelegramBindingRow.chat_id == chat_id)
                    .with_for_update()
                ).scalar_one_or_none()
                if owner is not None and owner != user_id:
                    return LinkResult.CONFLICT
                _bind_chat(s, user_id, chat_id)
                return LinkResult.LINKED
        except IntegrityError:
            # Another transaction bound this chat to a different user in between.
            return LinkResult.CONFLICT

    # --- Update intake -----------------------------------------------------
    def accept_update(self, update_id: int, event_type: str, payload: dict[str, Any]) -> bool:
        """Remember *update_id* and queue its processing, atomically.

        ``False`` when Telegram redelivered an update that was already accepted.
        """
        with self._transaction() as s:
            inserted = s.execute(
                pg_insert(TelegramUpdateRow)
                .values(update_id=update_id)
                .on_conflict_do_nothing(index_elements=["update_id"])
                .returning(TelegramUpdateRow.update_id)
            ).first()
            if inserted is None:
                return False
            s.add(
                outbox_event(
                    aggregate_type="telegram",
                    aggregate_id=None,
                    organization_id=None,
                    event_type=event_type,
                    payload=payload,
                )
            )
            return True

    # --- Support routing ---------------------------------------------------
    def remember_message(
        self, admin_chat_id: int, admin_message_id: int, user_chat_id: int
    ) -> None:
        with self._transaction() as s:
            # The newest mapping wins: a stale row must never route a reply.
            s.execute(
                pg_insert(TelegramMessageRow)
                .values(
                    admin_chat_id=admin_chat_id,
                    admin_message_id=admin_message_id,
                    user_chat_id=user_chat_id,
                )
                .on_conflict_do_update(
                    index_elements=["admin_chat_id", "admin_message_id"],
                    set_={"user_chat_id": user_chat_id, "created_at": datetime.now(UTC)},
                )
            )

    def user_chat_for(self, admin_chat_id: int, admin_message_id: int) -> int | None:
        with self._session() as s:
            row = s.get(TelegramMessageRow, (admin_chat_id, admin_message_id))
            return row.user_chat_id if row else None

    # --- Retention ---------------------------------------------------------
    def purge(self, older_than: timedelta) -> int:
        cutoff = datetime.now(UTC) - older_than
        with self._transaction() as s:
            removed = 0
            for stmt in (
                delete(TelegramMessageRow).where(TelegramMessageRow.created_at < cutoff),
                delete(TelegramUpdateRow).where(TelegramUpdateRow.received_at < cutoff),
                delete(TelegramLinkTokenRow).where(
                    TelegramLinkTokenRow.expires_at < datetime.now(UTC)
                ),
            ):
                removed += s.execute(stmt).rowcount or 0  # type: ignore[attr-defined]
            return removed

    # --- Contact directory (notification fan-out) --------------------------
    @staticmethod
    def _contact(user: UserRow, binding: TelegramBindingRow | None,
                 prefs: NotificationPreferenceRow | None) -> ContactRecord:
        return ContactRecord(
            user_id=str(user.id),
            email=user.email,
            role=user.role,
            chat_id=binding.chat_id if binding else None,
            email_enabled=prefs.email_enabled if prefs else True,
            telegram_enabled=prefs.telegram_enabled if prefs else True,
            reminder_leads=_leads(prefs),
        )

    def customer_contact(self, customer_id: uuid.UUID) -> ContactRecord:
        """Channels of the account behind a customer profile (none for a walk-in client)."""
        with self._session() as s:
            row = s.execute(
                _contacts().where(UserRow.customer_id == customer_id, UserRow.is_active.is_(True))
            ).first()
            if row is None:
                return NO_CONTACT
            return self._contact(*row)

    def staff_contacts(
        self, organization_id: uuid.UUID, personnel_id: uuid.UUID | None
    ) -> list[ContactRecord]:
        """The booking's master and every admin of the organization — one entry per user."""
        who = UserRow.role == "admin"
        if personnel_id is not None:
            who = or_(who, UserRow.personnel_id == personnel_id)
        with self._session() as s:
            rows = s.execute(
                _contacts()
                .where(
                    UserRow.organization_id == organization_id,
                    UserRow.is_active.is_(True),
                    UserRow.role.in_(("admin", "staff")),
                    who,
                )
                .order_by(UserRow.created_at, UserRow.id)
            ).all()
            return [self._contact(*r) for r in rows]


def _leads(prefs: NotificationPreferenceRow | None) -> tuple[int, ...]:
    """The reminder lead times a user chose (the default until they choose)."""
    if prefs is None or prefs.reminder_leads is None:
        return DEFAULT_REMINDER_LEADS
    return tuple(prefs.reminder_leads)


def _contacts() -> Any:
    """Users with their Telegram binding and notification preferences (both optional)."""
    return (
        select(UserRow, TelegramBindingRow, NotificationPreferenceRow)
        .outerjoin(TelegramBindingRow, TelegramBindingRow.user_id == UserRow.id)
        .outerjoin(NotificationPreferenceRow, NotificationPreferenceRow.user_id == UserRow.id)
    )


def _take_link_token(s: Session, token_hash: str) -> uuid.UUID | None:
    """Delete the token; the active user who minted it, or ``None`` (unknown / expired)."""
    row = s.get(TelegramLinkTokenRow, token_hash, with_for_update=True)
    if row is None:
        return None
    user_id, expires_at = row.user_id, row.expires_at
    s.delete(row)
    if expires_at <= datetime.now(UTC):
        return None
    user = s.get(UserRow, user_id)
    return user_id if user is not None and user.is_active else None


def _bind_chat(s: Session, user_id: uuid.UUID, chat_id: int) -> None:
    s.execute(
        pg_insert(TelegramBindingRow)
        .values(user_id=user_id, chat_id=chat_id)
        .on_conflict_do_update(
            index_elements=["user_id"],
            set_={"chat_id": chat_id, "linked_at": datetime.now(UTC)},
        )
    )
