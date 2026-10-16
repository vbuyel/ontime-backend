"""Stripe webhooks, Connect, and the single charge taken when an admin confirms."""
from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from fakes import VALID_SIGNATURE

from services.payments.money import money, platform_fee, to_minor, user_fee

DAY = "2030-01-07"


def at(hour: int) -> str:
    return f"{DAY}T{hour:02d}:00:00+00:00"


def stripe_event(client, run_worker, event_type: str, obj: dict, event_id: str | None = None,
                 signature: str = VALID_SIGNATURE):
    body = {"id": event_id or f"evt_{uuid.uuid4().hex[:10]}", "type": event_type,
            "data": {"object": obj}}
    resp = client.post(
        "/api/v1/webhooks/stripe",
        content=json.dumps(body),
        headers={"stripe-signature": signature, "content-type": "application/json"},
    )
    run_worker()
    return resp, body


def connect(client, run_worker, setup, adapters) -> str:
    """Onboard the tenant to Stripe Connect and fire account.updated."""
    resp = client.post("/api/v1/billing/connect/onboarding-link", headers=setup["tenant"]["headers"])
    assert resp.status_code == 200, resp.text
    org = client.app.state.services.billing._store.get_organization(
        uuid.UUID(setup["organization"]["id"])
    )
    stripe_event(client, run_worker, "account.updated",
                 {"id": org.stripe_account_id, "charges_enabled": True, "payouts_enabled": True})
    return org.stripe_account_id


def book(client, setup, hour: int, payment_type: str, remember: bool = False):
    return client.post(
        "/api/v1/bookings",
        json={
            "customer_id": setup["customer"]["id"],
            "service_id": setup["service"]["id"],
            "personnel_id": setup["personnel"]["id"],
            "start": at(hour),
            "payment_type": payment_type,
            "remember_card": remember,
        },
        headers=setup["tenant"]["headers"],
    )


def fetch(client, setup, booking_id: str) -> dict:
    return client.get(f"/api/v1/bookings/{booking_id}", headers=setup["tenant"]["headers"]).json()


# ------------------------------------------------------------------ money
def test_fee_is_decimal_half_up():
    assert platform_fee(Decimal("50.00"), Decimal("0.025")) == Decimal("1.25")
    assert platform_fee(Decimal("10.10"), Decimal("0.025")) == Decimal("0.25")  # 0.2525
    assert platform_fee(Decimal("19.99"), Decimal("0.025")) == Decimal("0.50")  # 0.49975
    assert platform_fee(Decimal("0.50"), Decimal("0.025")) == Decimal("0.01")  # 0.0125
    assert platform_fee(Decimal("0.60"), Decimal("0.025")) == Decimal("0.02")  # 0.015 half-up
    assert money(0.1 + 0.2) == Decimal("0.30")
    assert to_minor(Decimal("51.75")) == 5175
    # 0.99 unless 3.5% is greater.
    assert user_fee(Decimal("20.00"), Decimal("0.035"), Decimal("0.99")) == Decimal("0.99")
    assert user_fee(Decimal("28.00"), Decimal("0.035"), Decimal("0.99")) == Decimal("0.99")  # 0.98
    assert user_fee(Decimal("50.00"), Decimal("0.035"), Decimal("0.99")) == Decimal("1.75")
    assert user_fee(Decimal("100.00"), Decimal("0.035"), Decimal("0.99")) == Decimal("3.50")


# ------------------------------------------------------------------ webhooks
def test_webhook_rejects_bad_signature(client, run_worker):
    resp, _ = stripe_event(client, run_worker, "account.updated", {"id": "acct_x"}, signature="nope")
    assert resp.status_code == 400
    assert client.post("/api/v1/webhooks/stripe", content="{}").status_code == 400


def test_webhook_event_is_processed_once(client, run_worker, booking_setup, adapters, db_query):
    acct = connect(client, run_worker, booking_setup, adapters)
    obj = {"id": acct, "charges_enabled": False, "payouts_enabled": False}
    first, _ = stripe_event(client, run_worker, "account.updated", obj, event_id="evt_same")
    again, _ = stripe_event(client, run_worker, "account.updated", obj, event_id="evt_same")
    assert first.json()["duplicate"] is False
    assert again.json() == {"received": True, "duplicate": True}
    assert db_query("SELECT count(*) FROM stripe_events WHERE id = 'evt_same'")[0][0] == 1
    assert db_query("SELECT processed_at IS NOT NULL FROM stripe_events WHERE id='evt_same'")[0][0]
    status = client.get("/api/v1/billing/connect/status", headers=booking_setup["tenant"]["headers"])
    assert status.json()["charges_enabled"] is False


# ------------------------------------------------------------------ Connect
def test_online_payment_requires_connect(client, booking_setup, db_execute):
    db_execute(
        "UPDATE organizations SET stripe_account_id = NULL, stripe_charges_enabled = false "
        "WHERE id = :id",
        id=booking_setup["organization"]["id"],
    )
    resp = book(client, booking_setup, 10, "prepaid")
    assert resp.status_code == 409
    assert "online payments" in resp.json()["detail"]
    assert book(client, booking_setup, 10, "on_site").status_code == 409


def test_onboarding_link_creates_one_account(client, booking_setup, adapters, db_execute):
    db_execute(
        "UPDATE organizations SET stripe_account_id = NULL WHERE id = :id",
        id=booking_setup["organization"]["id"],
    )
    headers = booking_setup["tenant"]["headers"]
    for _ in range(2):
        resp = client.post("/api/v1/billing/connect/onboarding-link", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["url"].startswith("https://connect.stripe.test/")
    assert len({c["idempotency_key"] for c in adapters.gateway.of("create_connect_account")}) == 1


def save_card(client, run_worker, booking_id: str) -> None:
    si = {"id": "seti_1", "payment_method": "pm_card",
          "metadata": {"booking_id": booking_id, "kind": "card_on_file"}}
    stripe_event(client, run_worker, "setup_intent.succeeded", si)


def confirm(client, setup, booking_id: str):
    return client.post(
        f"/api/v1/bookings/{booking_id}/status/confirmed",
        headers=setup["tenant"]["headers"],
    )


# ------------------------------------------------------------------ one charge
def test_booking_saves_a_card_and_waits_for_the_admin(client, run_worker, booking_setup, adapters):
    connect(client, run_worker, booking_setup, adapters)
    resp = book(client, booking_setup, 10, "on_site")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "held"
    assert body["payment"] == {"intent_type": "setup_intent", "client_secret": "seti_secret"}
    assert Decimal(body["service_amount"]) == Decimal("50.00")
    assert Decimal(body["platform_fee_amount"]) == Decimal("1.75")
    assert Decimal(body["total_amount"]) == Decimal("1.75")  # on site: the fee alone
    assert not adapters.gateway.of("create_payment_intent")

    # Saving the card does not confirm, and does not charge.
    save_card(client, run_worker, body["id"])
    got = fetch(client, booking_setup, body["id"])
    assert got["status"] == "held"
    assert got["payment_status"] == "authorized"
    assert not adapters.gateway.of("create_payment_intent")

    # No card yet would be 409; this one is saved, so confirm charges the fee once.
    charged = confirm(client, booking_setup, body["id"])
    assert charged.status_code == 200, charged.text
    assert charged.json()["status"] == "confirmed"
    assert charged.json()["payment_status"] == "fee_paid"
    fee_calls = adapters.gateway.of("create_payment_intent")
    assert len(fee_calls) == 1
    assert fee_calls[0]["off_session"] is True
    assert fee_calls[0]["amount_minor"] == 175
    assert fee_calls[0]["metadata"]["kind"] == "platform_fee"
    assert fee_calls[0]["payment_method"] == "pm_card"
    assert fee_calls[0]["idempotency_key"] == f"fee:{body['id']}"
    assert "destination_account" not in fee_calls[0] or fee_calls[0]["destination_account"] is None
    # remember_card is false: the card is dropped after the one charge.
    assert len(adapters.gateway.of("detach_payment_method")) == 1
    # A second confirm does not charge again.
    assert confirm(client, booking_setup, body["id"]).status_code == 409
    assert len(adapters.gateway.of("create_payment_intent")) == 1


def test_prepaid_charges_service_plus_fee_once(client, run_worker, booking_setup, adapters, db_query):
    acct = connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "prepaid").json()
    assert Decimal(body["total_amount"]) == Decimal("51.75")
    save_card(client, run_worker, body["id"])
    charged = confirm(client, booking_setup, body["id"])
    assert charged.status_code == 200, charged.text
    assert charged.json()["status"] == "confirmed"
    assert charged.json()["payment_status"] == "paid"

    intent = adapters.gateway.of("create_payment_intent")[0]
    assert intent["amount_minor"] == 5175
    assert intent["application_fee_minor"] == 175
    assert intent["destination_account"] == acct
    assert intent["idempotency_key"] == f"pay:{body['id']}"
    assert db_query("SELECT status, kind FROM payment_transactions WHERE booking_id = :b",
                    b=body["id"]) == [("succeeded", "full_payment")]

    # Cancelling is free: the service and the fee both come back.
    cancel = client.post(f"/api/v1/bookings/{body['id']}/cancel",
                         headers=booking_setup["tenant"]["headers"])
    assert cancel.status_code == 200
    run_worker()
    refunds = adapters.gateway.of("create_refund")
    assert len(refunds) == 1
    assert refunds[0]["refund_application_fee"] and refunds[0]["reverse_transfer"]
    assert fetch(client, booking_setup, body["id"])["payment_status"] == "refunded"


def test_on_site_cancel_refunds_only_the_fee(client, run_worker, booking_setup, adapters):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "on_site").json()
    save_card(client, run_worker, body["id"])
    assert confirm(client, booking_setup, body["id"]).status_code == 200
    client.post(f"/api/v1/bookings/{body['id']}/cancel", headers=booking_setup["tenant"]["headers"])
    run_worker()
    refund = adapters.gateway.of("create_refund")
    assert len(refund) == 1
    assert refund[0]["refund_application_fee"] is False


def test_confirm_without_a_card_is_409(client, run_worker, booking_setup, adapters):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "on_site").json()
    resp = confirm(client, booking_setup, body["id"])
    assert resp.status_code == 409
    assert fetch(client, booking_setup, body["id"])["status"] == "held"
    assert not adapters.gateway.of("create_payment_intent")


def test_development_mode_books_and_confirms_without_a_card(
    client, run_worker, booking_setup, adapters, monkeypatch
):
    from core.config import settings

    monkeypatch.setattr(settings, "development_mode", True)
    monkeypatch.setattr(settings, "app_env", "development")
    # No Connect onboarding: development mode skips Stripe entirely.
    resp = book(client, booking_setup, 10, "on_site")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "held"
    assert body["payment"] is None
    assert body["payment_status"] == "not_required"
    assert not adapters.gateway.of("create_setup_intent")

    charged = confirm(client, booking_setup, body["id"])
    assert charged.status_code == 200, charged.text
    assert charged.json()["status"] == "confirmed"
    assert not adapters.gateway.of("create_payment_intent")


def test_remembered_card_is_not_detached(client, run_worker, booking_setup, adapters):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "on_site", remember=True).json()
    save_card(client, run_worker, body["id"])
    assert confirm(client, booking_setup, body["id"]).status_code == 200
    assert not adapters.gateway.of("detach_payment_method")


@pytest.mark.parametrize("outcome", ["failed", "requires_action"])
def test_failed_charge_cancels_the_booking(client, run_worker, booking_setup, adapters,
                                           email_sender, outcome):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "prepaid").json()
    save_card(client, run_worker, body["id"])
    adapters.gateway.fee_outcome = outcome
    resp = confirm(client, booking_setup, body["id"])
    assert resp.status_code == 200, resp.text
    got = resp.json()
    assert got["status"] == "cancelled"
    assert got["cancelled_by"] == "system"
    assert got["cancellation_reason"] == "payment_failed"
    assert "Your booking was cancelled" in [m.subject for m in email_sender.sent_messages]


def test_charge_still_processing_stays_held_until_the_webhook(
    client, run_worker, booking_setup, adapters
):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "on_site").json()
    save_card(client, run_worker, body["id"])
    adapters.gateway.fee_outcome = "processing"
    resp = confirm(client, booking_setup, body["id"])
    assert resp.json()["status"] == "held"
    assert resp.json()["payment_status"] == "fee_pending"
    pi = {"id": "pi_later", "metadata": {"booking_id": body["id"], "kind": "platform_fee"}}
    stripe_event(client, run_worker, "payment_intent.succeeded", pi)
    stripe_event(client, run_worker, "payment_intent.succeeded", pi)  # redelivery
    got = fetch(client, booking_setup, body["id"])
    assert got["status"] == "confirmed"
    assert got["payment_status"] == "fee_paid"


def test_payment_that_lands_after_the_window_is_refunded(
    client, run_worker, booking_setup, adapters, expire_hold
):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "prepaid").json()
    save_card(client, run_worker, body["id"])
    adapters.gateway.fee_outcome = "processing"
    assert confirm(client, booking_setup, body["id"]).json()["status"] == "held"
    expire_hold(body["id"])
    client.app.state.services.bookings.expire_stale_holds()
    assert fetch(client, booking_setup, body["id"])["status"] == "cancelled"
    pi = {"id": "pi_late", "metadata": {"booking_id": body["id"], "kind": "full_payment"}}
    stripe_event(client, run_worker, "payment_intent.succeeded", pi)
    assert fetch(client, booking_setup, body["id"])["status"] == "cancelled"
    assert fetch(client, booking_setup, body["id"])["payment_status"] == "refunded"
    assert len(adapters.gateway.of("create_refund")) == 1


def test_cancel_before_the_charge_does_not_refund(client, run_worker, booking_setup, adapters):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "prepaid").json()
    client.post(f"/api/v1/bookings/{body['id']}/cancel", headers=booking_setup["tenant"]["headers"])
    run_worker()
    assert not adapters.gateway.of("cancel_payment_intent")
    assert not adapters.gateway.of("create_refund")


def test_setup_for_cancelled_booking_does_not_resurrect_it(client, run_worker, booking_setup,
                                                           adapters):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "on_site").json()
    client.post(f"/api/v1/bookings/{body['id']}/cancel", headers=booking_setup["tenant"]["headers"])
    run_worker()
    si = {"id": "seti_2", "payment_method": "pm_x", "metadata": {"booking_id": body["id"]}}
    stripe_event(client, run_worker, "setup_intent.succeeded", si)
    assert fetch(client, booking_setup, body["id"])["status"] == "cancelled"


def test_stripe_outage_aborts_booking(client, run_worker, booking_setup, adapters, monkeypatch):
    from services.exceptions import ExternalServiceError

    connect(client, run_worker, booking_setup, adapters)
    original = adapters.gateway.create_setup_intent

    def boom(**kw):
        raise ExternalServiceError("down")

    monkeypatch.setattr(adapters.gateway, "create_setup_intent", boom)
    resp = book(client, booking_setup, 10, "prepaid")
    assert resp.status_code == 502
    listed = client.get("/api/v1/bookings", headers=booking_setup["tenant"]["headers"]).json()["items"]
    assert [b["status"] for b in listed] == ["cancelled"]  # the slot is free again
    monkeypatch.setattr(adapters.gateway, "create_setup_intent", original)
    assert book(client, booking_setup, 10, "on_site").status_code == 201
