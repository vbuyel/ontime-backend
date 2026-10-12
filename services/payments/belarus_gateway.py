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
from decimal import Decimal
from typing import Any

from core.config import settings
from services.exceptions import ExternalServiceError
from services.logging import get_logger

from .money import money, to_minor
from .protocols import Intent, InvalidSignature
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
    def create_hold(
        self,
        *,
        amount: Decimal,
        currency: str,
        customer_email: str | None,
        customer_name: str | None,
        description: str,
        return_url: str,
        notification_url: str,
        metadata: dict[str, str],
        idempotency_key: str,
    ) -> Intent:
        """Create a two-step payment hold (authorization) on the client's card.

        BePaid payload structure:
        {
          "request": {
            "amount": 200, // in minor units (kopecks)
            "currency": "BYN",
            "description": "Booking hold",
            "tracking_id": "booking:uuid",
            "operation_type": "authorization", // HOLD
            "customer": {"email": "...", "name": "..."},
            "return_url": "...",
            "notification_url": "...",
            "additional_data": metadata
          }
        }
        """
        amount_cents = to_minor(money(amount))
        payload = {
            "request": {
                "amount": amount_cents,
                "currency": currency.upper(),
                "description": description,
                "tracking_id": idempotency_key,
                "operation_type": "authorization",
                "customer": {
                    "email": customer_email or "",
                    "name": customer_name or "",
                },
                "return_url": return_url,
                "notification_url": notification_url,
                "additional_data": metadata,
            }
        }
        log.info(
            "bepaid.hold_created",
            amount=str(amount),
            currency=currency,
            idempotency_key=idempotency_key,
        )
        # Mock token / client URL generator for the blank
        token = f"bepaid_token_{uuid.uuid4().hex[:12]}"
        checkout_url = f"https://checkout.bepaid.by/v2/checkout?token={token}"
        return Intent(
            id=token,
            status="requires_payment_method",
            client_secret=token,
            error=None,
        )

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
        """Capture the held amount and split between receivers (Salon and Platform).

        BePaid Split Capture payload structure:
        {
          "request": {
            "parent_uid": "hold_token_123",
            "amount": 11000, // 110.00 BYN
            "currency": "BYN",
            "tracking_id": "capture:booking_id",
            "split": [
              {
                "receiver_id": "SALON_IBAN",
                "amount": 10000, // 100.00 BYN
                "fee": 0, // 0.00 BYN
                "fee_payer": false
              },
              {
                "receiver_id": "PLATFORM_IBAN",
                "amount": 1000, // 10.00 BYN
                "fee": 275, // 2.75 BYN
                "fee_payer": true
              }
            ]
          }
        }
        """
        amount_cents = to_minor(money(amount))
        split_items = []
        for r in receivers:
            if isinstance(r, SplitReceiver):
                split_items.append(r.to_bepaid_receiver())
            else:
                split_items.append(
                    {
                        "id": r.get("receiver_id"),
                        "type": r.get("receiver_type", "salon"),
                        "amount": to_minor(money(r["amount"])),
                        "fee": to_minor(money(r.get("fee", 0))),
                        "fee_payer": r.get("fee_payer", False),
                        "description": r.get("description", ""),
                    }
                )

        payload = {
            "request": {
                "parent_uid": hold_token,
                "amount": amount_cents,
                "currency": currency.upper(),
                "tracking_id": idempotency_key,
                "split": split_items,
            }
        }
        log.info(
            "bepaid.capture_split_executed",
            hold_token=hold_token,
            amount=str(amount),
            currency=currency,
            receivers_count=len(split_items),
        )
        return Intent(
            id=f"cap_{uuid.uuid4().hex[:12]}",
            status="succeeded",
            client_secret=None,
            error=None,
        )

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
