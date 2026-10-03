"""Messenger links (Viber), notification preferences, Telegram support routing."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.models.customer import CustomerRow
from database.models.features import (
    NotificationPreferenceRow,
    TelegramMessageRow,
    ViberLinkTokenRow,
)

from .base import BaseSqlRepository


class SqlMessagingRepository(BaseSqlRepository):
    # --- Viber -------------------------------------------------------------
    def create_link_token(self, token: str, customer_id: uuid.UUID, expires_at: datetime) -> None:
        with self._transaction() as s:
            s.execute(delete(ViberLinkTokenRow).where(ViberLinkTokenRow.expires_at < datetime.now(UTC)))
            s.add(ViberLinkTokenRow(token=token, customer_id=customer_id, expires_at=expires_at))

    def link_viber(self, token: str, viber_user_id: str) -> bool:
        """Consume a one-time token and bind the Viber user to its customer."""
        with self._transaction() as s:
            row = s.get(ViberLinkTokenRow, token, with_for_update=True)
            if row is None:
                return False
            customer_id, expires_at = row.customer_id, row.expires_at
            s.delete(row)
            if expires_at <= datetime.now(UTC):
                return False
            customer = s.get(CustomerRow, customer_id)
            if customer is None or customer.deleted_at is not None:
                return False
            customer.viber_user_id = viber_user_id
            return True

    def unlink_viber(self, viber_user_id: str) -> None:
        with self._transaction() as s:
            for customer in s.execute(
                select(CustomerRow).where(CustomerRow.viber_user_id == viber_user_id)
            ).scalars():
                customer.viber_user_id = None

    def get_contact(self, customer_id: uuid.UUID) -> dict[str, Any]:
        with self._session() as s:
            customer = s.get(CustomerRow, customer_id)
            prefs = s.get(NotificationPreferenceRow, customer_id)
            return {
                "viber_user_id": customer.viber_user_id if customer else None,
                "email_enabled": prefs.email_enabled if prefs else True,
                "viber_enabled": prefs.viber_enabled if prefs else True,
            }

    def set_preferences(
        self, customer_id: uuid.UUID, email_enabled: bool, viber_enabled: bool
    ) -> None:
        with self._transaction() as s:
            s.execute(
                pg_insert(NotificationPreferenceRow)
                .values(
                    customer_id=customer_id,
                    email_enabled=email_enabled,
                    viber_enabled=viber_enabled,
                )
                .on_conflict_do_update(
                    index_elements=["customer_id"],
                    set_={"email_enabled": email_enabled, "viber_enabled": viber_enabled},
                )
            )

    # --- Telegram ----------------------------------------------------------
    def remember_message(self, admin_message_id: int, user_chat_id: int) -> None:
        with self._transaction() as s:
            s.execute(
                pg_insert(TelegramMessageRow)
                .values(admin_message_id=admin_message_id, user_chat_id=user_chat_id)
                .on_conflict_do_nothing(index_elements=["admin_message_id"])
            )

    def user_chat_for(self, admin_message_id: int) -> int | None:
        with self._session() as s:
            row = s.get(TelegramMessageRow, admin_message_id)
            return row.user_chat_id if row else None
