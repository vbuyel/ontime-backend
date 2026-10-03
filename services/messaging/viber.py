"""Viber bot channel.

The Viber Bot API can only write to users who subscribed to the bot — it cannot message a
phone number (that needs the paid Business Messages API via a provider, open question
A.13). A customer therefore links their Viber account through a one-time deep link, after
which booking notifications go to Viber with e-mail as the fallback.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

import httpx

from core.config import settings
from services.exceptions import ConflictError
from services.logging import get_logger

if TYPE_CHECKING:
    from database.repositories.messaging import SqlMessagingRepository

log = get_logger(__name__)

SEND_URL = "https://chatapi.viber.com/pa/send_message"
LINK_TTL = timedelta(hours=1)


class ViberSendError(Exception):
    """Viber refused / failed to deliver; the caller falls back to e-mail."""


class ViberSender(Protocol):
    def send(self, viber_user_id: str, text: str) -> None: ...


class HttpViberSender:
    def __init__(self, auth_token: str, timeout: float = 10.0) -> None:
        self._token = auth_token
        self._http = httpx.Client(timeout=timeout)

    def send(self, viber_user_id: str, text: str) -> None:
        try:
            resp = self._http.post(
                SEND_URL,
                headers={"X-Viber-Auth-Token": self._token},
                json={
                    "receiver": viber_user_id,
                    "min_api_version": 1,
                    "sender": {"name": "OnTime"},
                    "type": "text",
                    "text": text,
                },
            )
            body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ViberSendError(str(exc)) from exc
        if resp.status_code != 200 or body.get("status") != 0:
            raise ViberSendError(f"viber status {body.get('status')}: {body.get('status_message')}")


def valid_signature(body: bytes, signature: str | None, auth_token: str) -> bool:
    """``X-Viber-Content-Signature`` = HMAC-SHA256(auth_token, raw body), hex."""
    if not signature or not auth_token:
        return False
    expected = hmac.new(auth_token.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


class ViberService:
    def __init__(self, store: SqlMessagingRepository) -> None:
        self._store = store

    def link_url(self, customer_id: str) -> dict[str, str]:
        if not settings.viber_bot_uri:
            raise ConflictError("Viber is not configured")
        token = secrets.token_urlsafe(24)
        self._store.create_link_token(token, uuid.UUID(customer_id), datetime.now(UTC) + LINK_TTL)
        return {
            "deep_link": f"viber://pa?chatURI={settings.viber_bot_uri}&context={token}",
            "expires_in": str(int(LINK_TTL.total_seconds())),
        }

    def handle_webhook(self, body: dict[str, Any]) -> None:
        event = body.get("event")
        if event == "conversation_started":
            # ``context`` carries the one-time token from the deep link.
            context, user = body.get("context"), (body.get("user") or {}).get("id")
            if context and user:
                self._store.link_viber(str(context), str(user))
        elif event == "unsubscribed" and body.get("user_id"):
            self._store.unlink_viber(str(body["user_id"]))
        # "webhook" (registration ping), "subscribed", "message": nothing to do.

    def preferences(self, customer_id: str) -> dict[str, Any]:
        contact = self._store.get_contact(uuid.UUID(customer_id))
        return {
            "email_enabled": contact["email_enabled"],
            "viber_enabled": contact["viber_enabled"],
            "viber_linked": contact["viber_user_id"] is not None,
        }

    def set_preferences(self, customer_id: str, email_enabled: bool, viber_enabled: bool) -> None:
        self._store.set_preferences(uuid.UUID(customer_id), email_enabled, viber_enabled)
