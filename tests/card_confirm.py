"""Confirm a held booking the way Stripe does: the saved card webhook."""
from __future__ import annotations

import json
import uuid
from typing import Any

from fakes import VALID_SIGNATURE


def confirm_saved_card(client: Any, booking_id: str, headers: dict | None = None) -> None:
    """Save the card, then confirm as admin: that request is the one charge."""
    from workers.runtime import make_pump

    body = {
        "id": f"evt_{uuid.uuid4().hex[:12]}",
        "type": "setup_intent.succeeded",
        "data": {
            "object": {
                "id": f"seti_{uuid.uuid4().hex[:8]}",
                "payment_method": "pm_card",
                "metadata": {"booking_id": booking_id, "kind": "card_on_file"},
            }
        },
    }
    resp = client.post(
        "/api/v1/webhooks/stripe",
        content=json.dumps(body),
        headers={"stripe-signature": VALID_SIGNATURE, "content-type": "application/json"},
    )
    assert resp.status_code == 200, resp.text
    make_pump(client.app.state.services)()
    kwargs: dict[str, Any] = {}
    if headers is not None:
        kwargs["headers"] = headers
    confirmed = client.post(f"/api/v1/bookings/{booking_id}/status/confirmed", **kwargs)
    assert confirmed.status_code == 200, confirmed.text
