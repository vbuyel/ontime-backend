"""In-memory stand-ins for every third-party edge (Stripe, S3, Google, Telegram, AI)."""
from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from services.ai.ports import GeneratedImage, ImageProvider
from services.ai.provider import PromptRejected
from services.email.ports import EmailSender
from services.integrations.ports import GoogleApiError, GoogleCalendarApi, InvalidGrant, TokenSet
from services.messaging.ports import TelegramApi
from services.messaging.telegram import TelegramSendError
from services.payments.ports import (
    Intent,
    InvalidSignature,
    InvoiceInfo,
    PaymentGateway,
    PaymentIntentRequest,
    SubscriptionInfo,
)
from services.storage.ports import ObjectStorage

VALID_SIGNATURE = "valid-signature"

# Legal details every business registration must carry.
BUSINESS_DETAILS: dict[str, Any] = {
    "legal_form": "legal_entity",
    "unp": "190000001",
    "legal_address": {"country": "BY", "city": "Минск", "street": "пр. Независимости", "building": "1"},
    "registration_date": "2020-01-15",
    "address": {"country": "BY", "city": "Минск", "street": "ул. Немига", "building": "5"},
}


class FakeGateway(PaymentGateway):
    configured = True

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fee_outcome = "succeeded"  # succeeded | failed | requires_action
        self._idem: dict[str, Any] = {}

    def _record(self, _op: str, **kw: Any) -> None:
        self.calls.append((_op, kw))

    def of(self, op: str) -> list[dict[str, Any]]:
        return [kw for n, kw in self.calls if n == op]

    def _once(self, key: str, make: Any) -> Any:
        if key not in self._idem:
            self._idem[key] = make()
        return self._idem[key]

    # customers / connect
    def create_customer(self, **kw: Any) -> str:
        self._record("create_customer", **kw)
        return self._once(kw["idempotency_key"], lambda: f"cus_{uuid.uuid4().hex[:8]}")

    def create_connect_account(self, **kw: Any) -> str:
        self._record("create_connect_account", **kw)
        return self._once(kw["idempotency_key"], lambda: f"acct_{uuid.uuid4().hex[:8]}")

    def create_account_link(self, **kw: Any) -> str:
        self._record("create_account_link", **kw)
        return f"https://connect.stripe.test/{kw['account_id']}"

    # intents
    def create_payment_intent(self, request: PaymentIntentRequest) -> Intent:
        kw = dataclasses.asdict(request)
        self._record("create_payment_intent", **kw)
        if kw.get("off_session"):
            return self._once(
                kw["idempotency_key"],
                lambda: Intent(
                    id=f"pi_{uuid.uuid4().hex[:8]}",
                    status=self.fee_outcome,
                    error=None if self.fee_outcome == "succeeded" else "card_declined",
                ),
            )
        return self._once(
            kw["idempotency_key"],
            lambda: Intent(id=f"pi_{uuid.uuid4().hex[:8]}", status="requires_payment_method", client_secret="pi_secret"),
        )

    def create_setup_intent(self, **kw: Any) -> Intent:
        self._record("create_setup_intent", **kw)
        return self._once(
            kw["idempotency_key"],
            lambda: Intent(id=f"seti_{uuid.uuid4().hex[:8]}", status="requires_payment_method", client_secret="seti_secret"),
        )

    def cancel_payment_intent(self, intent_id: str) -> None:
        self._record("cancel_payment_intent", intent_id=intent_id)

    def create_refund(self, **kw: Any) -> str:
        self._record("create_refund", **kw)
        return self._once(kw["idempotency_key"], lambda: f"re_{uuid.uuid4().hex[:8]}")

    def detach_payment_method(self, payment_method_id: str) -> None:
        self._record("detach_payment_method", payment_method_id=payment_method_id)

    # subscriptions / invoices
    def create_subscription(self, **kw: Any) -> SubscriptionInfo:
        self._record("create_subscription", **kw)
        return self._once(
            kw["idempotency_key"],
            lambda: SubscriptionInfo(
                id=f"sub_{uuid.uuid4().hex[:8]}",
                status="trialing",
                current_period_end=datetime.now(UTC) + timedelta(days=14),
                trial_end=datetime.now(UTC) + timedelta(days=14),
            ),
        )

    def sync_subscription_items(self, **kw: Any) -> None:
        self._record("sync_subscription_items", **kw)

    def create_invoice_item(self, **kw: Any) -> str:
        self._record("create_invoice_item", **kw)
        return self._once(kw["idempotency_key"], lambda: f"ii_{uuid.uuid4().hex[:8]}")

    def pay_invoice(self, invoice_id: str, *, payment_method: str | None = None) -> InvoiceInfo:
        self._record("pay_invoice", invoice_id=invoice_id)
        return InvoiceInfo(id=invoice_id, status="paid")

    def create_setup_checkout(self, **kw: Any) -> str:
        self._record("create_setup_checkout", **kw)
        return "https://checkout.stripe.test/setup"

    def create_subscription_checkout(self, **kw: Any) -> str:
        self._record("create_subscription_checkout", **kw)
        return "https://checkout.stripe.test/subscribe"

    def set_default_from_setup_intent(self, customer_id: str, setup_intent_id: str) -> None:
        self._record("set_default", customer_id=customer_id, setup_intent_id=setup_intent_id)

    def cancel_subscription(self, subscription_id: str) -> None:
        self._record("cancel_subscription", subscription_id=subscription_id)

    def verify_event(self, payload: bytes, signature: str | None) -> dict[str, Any]:
        if signature != VALID_SIGNATURE:
            raise InvalidSignature("bad signature")
        return json.loads(payload)


class FakeStorage(ObjectStorage):
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.deleted: list[str] = []

    def presign_upload(self, key: str, content_type: str, max_bytes: int) -> dict[str, Any]:
        return {"url": "https://s3.test/bucket", "fields": {"key": key, "Content-Type": content_type}}

    def exists(self, key: str) -> bool:
        return key in self.objects

    def get(self, key: str) -> bytes:
        return self.objects[key]

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = data

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)
        self.deleted.append(key)

    def url(self, key: str, private: bool = False) -> str:
        return f"https://cdn.test/{key}"


class FakeGoogleApi(GoogleCalendarApi):
    def __init__(self) -> None:
        self.events: dict[str, dict[str, Any]] = {}
        self.log: list[tuple[str, str, str]] = []  # (op, access_token, event_id)
        self.notified: list[tuple[str, bool]] = []  # (op, guests told)
        self.valid_access = "access-1"
        self.refresh_result: Any = TokenSet("access-2", None, 3600)
        self.invalid_grant = False
        self.calendar_events: list[dict[str, Any]] = []
        self.calendar_down = False

    def exchange_code(self, code: str) -> TokenSet:
        if code == "bad":
            raise InvalidGrant()
        return TokenSet("access-1", "refresh-1", 3600, "calendar.events")

    def refresh(self, refresh_token: str) -> TokenSet:
        if self.invalid_grant:
            raise InvalidGrant()
        self.valid_access = self.refresh_result.access_token
        return self.refresh_result

    def _check(self, token: str) -> None:
        if token != self.valid_access:
            raise PermissionError("expired")

    def insert_event(self, access_token: str, body: dict[str, Any], notify: bool = False) -> bool:
        self._check(access_token)
        self.log.append(("insert", access_token, body["id"]))
        self.notified.append(("insert", notify))
        if body["id"] in self.events:
            return False
        self.events[body["id"]] = body
        return True

    def patch_event(
        self, access_token: str, event_id: str, body: dict[str, Any], notify: bool = False
    ) -> bool:
        self._check(access_token)
        self.log.append(("patch", access_token, event_id))
        self.notified.append(("patch", notify))
        if event_id not in self.events:
            return False
        self.events[event_id].update(body)
        return True

    def delete_event(self, access_token: str, event_id: str, notify: bool = False) -> None:
        self._check(access_token)
        self.log.append(("delete", access_token, event_id))
        self.notified.append(("delete", notify))
        self.events.pop(event_id, None)

    def list_events(self, access_token: str, time_min: datetime, time_max: datetime) -> list[dict[str, Any]]:
        self._check(access_token)
        if self.calendar_down:
            raise GoogleApiError("down")
        return list(self.calendar_events)


class FakeTelegram(TelegramApi):
    def __init__(self) -> None:
        self.forwarded: list[tuple[str, int, int]] = []
        self.sent: list[tuple[Any, str]] = []
        self.keyboards: list[tuple[Any, str, Any]] = []  # (chat, text, buttons) of keyboards sent
        self.answers: list[tuple[str, str | None]] = []  # answered callback queries
        self.edits: list[tuple[int, int, str, Any]] = []  # (chat, message, text, buttons)
        self._next = 5000
        self.fail = False  # a transient Bot API outage
        self.blocked: set[int] = set()  # chats whose user blocked the bot (HTTP 403)

    def forward_message(self, to_chat: str, from_chat: int, message_id: int) -> int:
        if self.fail:
            raise TelegramSendError("forwardMessage: 502 Bad Gateway")
        self._next += 1
        self.forwarded.append((to_chat, from_chat, message_id))
        return self._next

    def send_message(self, chat_id: Any, text: str, buttons: Any = None) -> None:
        if int(chat_id) in self.blocked:
            raise TelegramSendError(
                "sendMessage: 403 Forbidden: bot was blocked by the user", permanent=True
            )
        if self.fail:
            raise TelegramSendError("sendMessage: 502 Bad Gateway")
        self.sent.append((chat_id, text))
        if buttons:
            self.keyboards.append((chat_id, text, buttons))

    def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        self.answers.append((callback_id, text))

    def edit_message(self, chat_id: int, message_id: int, text: str, buttons: Any = None) -> None:
        self.edits.append((chat_id, message_id, text, buttons))


class FakeImageProvider(ImageProvider):
    def __init__(self) -> None:
        self.calls: list[tuple[str, bool]] = []
        self.references: list[int] = []
        self.reject = False

    def generate(
        self, prompt: str, source_image: bytes | None, references: Sequence[bytes] = ()
    ) -> GeneratedImage:
        self.calls.append((prompt, source_image is not None))
        self.references.append(len(references))
        if self.reject:
            raise PromptRejected("safety")
        return GeneratedImage(b"\x89PNG\r\n\x1a\nresult", Decimal("0.04"))


class FakeEmailSender(EmailSender):
    """Collects outgoing e-mails instead of talking to SMTP.

    E-mails are queued by the API and sent by the worker. Reading ``sent_messages``
    first lets the worker catch up (``pump``), so tests assert on what a real worker
    would already have delivered.
    """

    def __init__(self) -> None:
        self._sent: list[Any] = []
        self.pump: Any = None  # set by the ``client`` fixture
        self.fail = False  # simulate an unreachable SMTP server
        self.attempts = 0  # every send() call, successful or not

    @property
    def sent_messages(self) -> list[Any]:
        if self.pump is not None:
            self.pump()
        return self._sent

    def send(self, message: Any) -> bool:
        self.attempts += 1
        if self.fail:
            return False
        self._sent.append(message)
        return True
