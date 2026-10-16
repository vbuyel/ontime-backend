"""Belarusian Payment Gateway Blank (BePaid / WebPay / Bank Acquiring).

Provides support for:
1. Two-step payments (Hold / Authorization -> Capture or Void/Release)
2. Split payments (расщепление платежей на несколько счетов / IBAN)
3. Webhook verification with SHA-256 HMAC
4. Immediate void / hold cancellation without commission upon rejection
"""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from services.logging import get_logger

from .money import money, to_minor
from .ports import Intent, InvalidSignature
from .scenarios import SplitReceiver

log = get_logger(__name__)


class BePaidGateway:
    """BePaid / WebPay client adapter blank for Belarus acquiring & split payments."""

    configured = True

    def __init__(
        self,
        shop_id: str,
        # No default: a guessable built-in secret would let anyone forge webhooks.
        secret_key: str,
        api_base_url: str = "https://checkout.bepaid.by/ctp/api",
    ) -> None:
        self.shop_id = shop_id
        self.secret_key = secret_key
        self.api_base_url = api_base_url

    # --- Hold (Two-step Authorization) ---
    def create_hold(self, request: HoldRequest) -> Intent:
        """Create a two-step payment hold (authorization) on the client's card.

        BePaid payload structure (``_hold_payload``):
        {"request": {"amount": 200, "currency": "BYN", "description": "Booking hold",
                     "tracking_id": "booking:uuid", "operation_type": "authorization",
                     "customer": {"email": "...", "name": "..."}, "return_url": "...",
                     "notification_url": "...", "additional_data": metadata}}
        """
        self._submit("payments", _hold_payload(request))
        log.info(
            "bepaid.hold_created",
            amount=str(request.amount),
            currency=request.currency,
            idempotency_key=request.idempotency_key,
        )
        # Mock token for the blank (checkout URL: .../v2/checkout?token=<token>).
        token = f"bepaid_token_{uuid.uuid4().hex[:12]}"
        return Intent(id=token, status="requires_payment_method", client_secret=token, error=None)

    # --- Capture with Split Parameters ---
    def capture_split(
        self,
        *,
        hold_token: str,
        amount: Decimal,
        currency: str,
        receivers: list[SplitReceiver] | list[dict[str, Any]],
        idempotency_key: str,
    ) -> Intent:
        """Capture the held amount and split it between receivers (Salon and Platform).

        BePaid split capture payload: {"request": {"parent_uid": "<hold token>",
        "amount": 11000, "currency": "BYN", "tracking_id": "capture:<booking>",
        "split": [{"receiver_id": "SALON_IBAN", "amount": 10000, "fee": 0, "fee_payer": false},
                  {"receiver_id": "PLATFORM_IBAN", "amount": 1000, "fee": 275, "fee_payer": true}]}}
        """
        split = [_split_item(r) for r in receivers]
        self._submit(
            "captures", _capture_payload(hold_token, amount, currency, idempotency_key, split)
        )
        _log_capture(hold_token, amount, currency, len(split))
        return Intent(id=f"cap_{uuid.uuid4().hex[:12]}", status="succeeded", client_secret=None)

    def _submit(self, endpoint: str, payload: dict[str, Any]) -> None:
        """Send *payload* to ``{api_base_url}/{endpoint}``. The blank does not call BePaid yet."""
        return None

    # --- Void / Release Hold ---
    def void_hold(
        self,
        *,
        hold_token: str,
        reason: str = "Admin rejected booking",
        idempotency_key: str | None = None,
    ) -> bool:
        """Cancel the authorization / hold immediately. No funds are charged or lost to fees."""
        log.info(
            "bepaid.void_hold_executed",
            hold_token=hold_token,
            reason=reason,
            idempotency_key=idempotency_key,
        )
        return True

    # --- Refund ---
    def refund(
        self,
        *,
        transaction_id: str,
        amount: Decimal,
        currency: str,
        reason: str = "Booking cancelled",
        idempotency_key: str | None = None,
    ) -> str:
        """Refund a previously captured transaction."""
        log.info(
            "bepaid.refund_executed",
            transaction_id=transaction_id,
            amount=str(amount),
            currency=currency,
        )
        return f"ref_{uuid.uuid4().hex[:12]}"

    # --- Webhook Verification ---
    def verify_webhook(self, payload: bytes, signature: str | None) -> dict[str, Any]:
        """Verify HMAC-SHA256 signature from BePaid / WebPay callback."""
        if not signature or not self.secret_key:
            raise InvalidSignature("Missing webhook signature or secret key")
        computed = hmac.new(
            self.secret_key.encode("utf-8"),
            payload,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(computed, signature):
            raise InvalidSignature("Invalid webhook signature")
        try:
            return json.loads(payload.decode("utf-8"))
        except Exception as exc:
            raise InvalidSignature("Malformed webhook JSON") from exc


@dataclass(frozen=True, kw_only=True)
class HoldRequest:
    amount: Decimal
    currency: str
    customer_email: str | None
    customer_name: str | None
    description: str
    return_url: str
    notification_url: str
    metadata: dict[str, str]
    idempotency_key: str


def _hold_payload(request: HoldRequest) -> dict[str, Any]:
    return {
        "request": {
            "amount": to_minor(money(request.amount)),
            "currency": request.currency.upper(),
            "description": request.description,
            "tracking_id": request.idempotency_key,
            "operation_type": "authorization",
            "customer": {
                "email": request.customer_email or "",
                "name": request.customer_name or "",
            },
            "return_url": request.return_url,
            "notification_url": request.notification_url,
            "additional_data": request.metadata,
        }
    }


def _capture_payload(
    hold_token: str, amount: Decimal, currency: str, key: str, split: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "request": {
            "parent_uid": hold_token,
            "amount": to_minor(money(amount)),
            "currency": currency.upper(),
            "tracking_id": key,
            "split": split,
        }
    }


def _split_item(receiver: SplitReceiver | dict[str, Any]) -> dict[str, Any]:
    if isinstance(receiver, SplitReceiver):
        return receiver.to_bepaid_receiver()
    return {
        "id": receiver.get("receiver_id"),
        "type": receiver.get("receiver_type", "salon"),
        "amount": to_minor(money(receiver["amount"])),
        "fee": to_minor(money(receiver.get("fee", 0))),
        "fee_payer": receiver.get("fee_payer", False),
        "description": receiver.get("description", ""),
    }


def _log_capture(hold_token: str, amount: Decimal, currency: str, receivers: int) -> None:
    log.info(
        "bepaid.capture_split_executed",
        hold_token=hold_token,
        amount=str(amount),
        currency=currency,
        receivers_count=receivers,
    )
