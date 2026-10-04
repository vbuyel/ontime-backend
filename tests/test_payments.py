"""Phase 5 (5.1, 5.2, 5.4): Stripe webhooks, Connect, online payment, the T-5h fee, refunds."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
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
    org = client.app.state.services["billing"]._store.get_organization(
        uuid.UUID(setup["organization"]["id"])
    )
    stripe_event(client, run_worker, "account.updated",
                 {"id": org["stripe_account_id"], "charges_enabled": True, "payouts_enabled": True})
    return org["stripe_account_id"]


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
    assert to_minor(Decimal("52.60")) == 5260
    # 2.60 unless 3.5% is greater.
    assert user_fee(Decimal("50.00"), Decimal("0.035"), Decimal("2.60")) == Decimal("2.60")
    assert user_fee(Decimal("74.00"), Decimal("0.035"), Decimal("2.60")) == Decimal("2.60")
    assert user_fee(Decimal("100.00"), Decimal("0.035"), Decimal("2.60")) == Decimal("3.50")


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
    resp = book(client, booking_setup, 10, "pay_now")
    assert resp.status_code == 409
    assert "online payments" in resp.json()["detail"]
    assert book(client, booking_setup, 10, "pay_later").status_code == 409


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


# ------------------------------------------------------------------ pay_now
def test_pay_now_flow_and_refund_on_cancel(client, run_worker, booking_setup, adapters, db_query):
    acct = connect(client, run_worker, booking_setup, adapters)
    resp = book(client, booking_setup, 10, "pay_now")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "held"
    assert body["payment"] == {"intent_type": "payment_intent", "client_secret": "pi_secret"}
    assert body["currency"] == "USD"
    assert Decimal(body["service_amount"]) == Decimal("50.00")
    assert Decimal(body["platform_fee_amount"]) == Decimal("2.60")
    assert Decimal(body["total_amount"]) == Decimal("52.60")

    intent = adapters.gateway.of("create_payment_intent")[0]
    assert intent["amount_minor"] == 5260
    assert intent["application_fee_minor"] == 260
    assert intent["destination_account"] == acct
    assert intent["idempotency_key"] == f"pay:{body['id']}"

    # Still held: a prepaid booking cannot be confirmed by hand.
    manual = client.post(f"/api/v1/bookings/{body['id']}/status/confirmed",
                         headers=booking_setup["tenant"]["headers"])
    assert manual.status_code == 409

    pi = {"id": "pi_1", "metadata": {"booking_id": body["id"], "kind": "full_payment"}}
    stripe_event(client, run_worker, "payment_intent.succeeded", pi)
    stripe_event(client, run_worker, "payment_intent.succeeded", pi)  # redelivery, new event id
    got = fetch(client, booking_setup, body["id"])
    assert got["status"] == "confirmed"
    assert got["payment_status"] == "paid"
    assert db_query("SELECT status, kind FROM payment_transactions WHERE booking_id = :b",
                    b=body["id"]) == [("succeeded", "full_payment")]

    # Cancelling is free (A.5): everything is refunded, the fee included.
    cancel = client.post(f"/api/v1/bookings/{body['id']}/cancel",
                         headers=booking_setup["tenant"]["headers"])
    assert cancel.status_code == 200
    run_worker()
    refunds = adapters.gateway.of("create_refund")
    assert len(refunds) == 1
    assert refunds[0]["refund_application_fee"] and refunds[0]["reverse_transfer"]
    assert fetch(client, booking_setup, body["id"])["payment_status"] == "refunded"


def test_payment_after_hold_expired_is_refunded(client, run_worker, booking_setup, adapters,
                                                expire_hold):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "pay_now").json()
    expire_hold(body["id"])
    client.app.state.services["bookings"].expire_stale_holds()
    pi = {"id": "pi_late", "metadata": {"booking_id": body["id"], "kind": "full_payment"}}
    stripe_event(client, run_worker, "payment_intent.succeeded", pi)
    assert fetch(client, booking_setup, body["id"])["status"] == "expired"
    assert len(adapters.gateway.of("create_refund")) == 1


def test_pay_now_cancelled_unpaid_cancels_intent(client, run_worker, booking_setup, adapters):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "pay_now").json()
    client.post(f"/api/v1/bookings/{body['id']}/cancel", headers=booking_setup["tenant"]["headers"])
    run_worker()
    assert len(adapters.gateway.of("cancel_payment_intent")) == 1
    assert not adapters.gateway.of("create_refund")


# ------------------------------------------------------------------ pay_later / T-5h
def pay_later_confirmed(client, run_worker, setup, adapters, payment_type="pay_later",
                        remember=False) -> dict:
    connect(client, run_worker, setup, adapters)
    body = book(client, setup, 10, payment_type, remember).json()
    assert body["payment"]["intent_type"] == "setup_intent"
    si = {"id": "seti_1", "payment_method": "pm_card",
          "metadata": {"booking_id": body["id"], "kind": "card_on_file"}}
    stripe_event(client, run_worker, "setup_intent.succeeded", si)
    return body


def move_start(db_execute, booking_id: str, delta: timedelta) -> None:
    db_execute(
        "UPDATE bookings SET starts_at = now() + :d * interval '1 second', "
        "ends_at = now() + :d * interval '1 second' + interval '1 hour' WHERE id = :id",
        d=int(delta.total_seconds()), id=booking_id,
    )


def test_pay_later_confirms_on_setup_intent(client, run_worker, booking_setup, adapters):
    body = pay_later_confirmed(client, run_worker, booking_setup, adapters)
    got = fetch(client, booking_setup, body["id"])
    assert got["status"] == "confirmed"
    assert got["payment_status"] == "authorized"
    assert not [c for c in adapters.gateway.of("create_payment_intent") if c.get("off_session")]


class _Clock(datetime):
    """``datetime`` stand-in so a 2030 visit can sit inside the five-hour window."""

    frozen = datetime(2030, 1, 7, 6, 0, tzinfo=UTC)

    @classmethod
    def now(cls, tz=None):  # noqa: ARG003
        return cls.frozen


def test_pay_later_inside_five_hours_charges_the_fee_now(
    client, run_worker, booking_setup, adapters, monkeypatch
):
    connect(client, run_worker, booking_setup, adapters)
    monkeypatch.setattr("services.payments.service.datetime", _Clock)
    resp = book(client, booking_setup, 10, "pay_later")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["payment"]["intent_type"] == "payment_intent"
    assert Decimal(body["platform_fee_amount"]) == Decimal("2.60")
    fee_calls = adapters.gateway.of("create_payment_intent")
    assert len(fee_calls) == 1
    assert fee_calls[0]["amount_minor"] == 260
    assert fee_calls[0]["metadata"]["kind"] == "platform_fee"
    assert fee_calls[0].get("off_session") is not True
    assert not adapters.gateway.of("create_setup_intent")

    pi = {"id": "pi_fee", "metadata": {"booking_id": body["id"], "kind": "platform_fee"}}
    stripe_event(client, run_worker, "payment_intent.succeeded", pi)
    got = fetch(client, booking_setup, body["id"])
    assert got["status"] == "confirmed"
    assert got["payment_status"] == "fee_paid"
    # Already collected: the T-5h job must not charge it again.
    assert client.app.state.services["payments"].charge_due_fees() == 0


def test_failed_immediate_fee_cancels_booking(
    client, run_worker, booking_setup, adapters, monkeypatch
):
    connect(client, run_worker, booking_setup, adapters)
    monkeypatch.setattr("services.payments.service.datetime", _Clock)
    body = book(client, booking_setup, 10, "cash").json()
    pi = {"id": "pi_fee_fail", "metadata": {"booking_id": body["id"], "kind": "platform_fee"}}
    stripe_event(client, run_worker, "payment_intent.payment_failed", pi)
    got = fetch(client, booking_setup, body["id"])
    assert got["status"] == "cancelled"
    assert got["cancelled_by"] == "system"
    assert got["cancellation_reason"] == "fee_payment_failed"
    assert len(adapters.gateway.of("cancel_payment_intent")) == 1


def test_fee_rule_five_hours_double_run_charges_once(client, run_worker, booking_setup, adapters,
                                                     db_execute, db_query):
    body = pay_later_confirmed(client, run_worker, booking_setup, adapters)
    payments = client.app.state.services["payments"]

    assert payments.charge_due_fees() == 0  # 2030: far away
    move_start(db_execute, body["id"], timedelta(hours=6))
    assert payments.charge_due_fees() == 0  # still outside the 5h window
    move_start(db_execute, body["id"], timedelta(hours=4, minutes=59))
    assert payments.charge_due_fees() == 1
    assert payments.charge_due_fees() == 0  # second run: nothing left to charge

    fee_calls = [c for c in adapters.gateway.of("create_payment_intent") if c.get("off_session")]
    assert len(fee_calls) == 1
    assert fee_calls[0]["amount_minor"] == 260
    assert fee_calls[0]["idempotency_key"] == f"fee:{body['id']}"
    assert fee_calls[0]["payment_method"] == "pm_card"
    got = fetch(client, booking_setup, body["id"])
    assert got["payment_status"] == "fee_paid" and got["status"] == "confirmed"
    assert db_query("SELECT status FROM payment_transactions WHERE kind = 'platform_fee'") == [
        ("succeeded",)
    ]
    # "only this service" (remember_card=False): the card is not kept
    assert len(adapters.gateway.of("detach_payment_method")) == 1


def test_remembered_card_is_not_detached(client, run_worker, booking_setup, adapters, db_execute):
    body = pay_later_confirmed(client, run_worker, booking_setup, adapters, remember=True)
    move_start(db_execute, body["id"], timedelta(hours=2))
    client.app.state.services["payments"].charge_due_fees()
    assert not adapters.gateway.of("detach_payment_method")


@pytest.mark.parametrize("outcome", ["failed", "requires_action"])
def test_failed_fee_cancels_booking(client, run_worker, booking_setup, adapters, db_execute,
                                    email_sender, outcome):
    body = pay_later_confirmed(client, run_worker, booking_setup, adapters, payment_type="cash")
    adapters.gateway.fee_outcome = outcome
    move_start(db_execute, body["id"], timedelta(hours=1))
    client.app.state.services["payments"].charge_due_fees()
    got = fetch(client, booking_setup, body["id"])
    assert got["status"] == "cancelled"
    assert got["cancelled_by"] == "system"
    assert got["cancellation_reason"] == "fee_payment_failed"
    assert "Your booking was cancelled" in [m.subject for m in email_sender.sent_messages]


def test_cancel_after_fee_paid_refunds_the_fee(client, run_worker, booking_setup, adapters,
                                               db_execute):
    body = pay_later_confirmed(client, run_worker, booking_setup, adapters)
    move_start(db_execute, body["id"], timedelta(hours=1))
    client.app.state.services["payments"].charge_due_fees()
    client.post(f"/api/v1/bookings/{body['id']}/cancel", headers=booking_setup["tenant"]["headers"])
    run_worker()
    refund = adapters.gateway.of("create_refund")
    assert len(refund) == 1
    assert refund[0]["refund_application_fee"] is False  # a plain platform charge


def test_setup_for_cancelled_booking_does_not_resurrect_it(client, run_worker, booking_setup,
                                                           adapters):
    connect(client, run_worker, booking_setup, adapters)
    body = book(client, booking_setup, 10, "pay_later").json()
    client.post(f"/api/v1/bookings/{body['id']}/cancel", headers=booking_setup["tenant"]["headers"])
    run_worker()
    si = {"id": "seti_2", "payment_method": "pm_x", "metadata": {"booking_id": body["id"]}}
    stripe_event(client, run_worker, "setup_intent.succeeded", si)
    assert fetch(client, booking_setup, body["id"])["status"] == "cancelled"


def test_stripe_outage_aborts_booking(client, run_worker, booking_setup, adapters, monkeypatch):
    from services.exceptions import ExternalServiceError

    connect(client, run_worker, booking_setup, adapters)

    def boom(**kw):
        raise ExternalServiceError("down")

    monkeypatch.setattr(adapters.gateway, "create_payment_intent", boom)
    resp = book(client, booking_setup, 10, "pay_now")
    assert resp.status_code == 502
    listed = client.get("/api/v1/bookings", headers=booking_setup["tenant"]["headers"]).json()["items"]
    assert [b["status"] for b in listed] == ["cancelled"]  # the slot is free again
    assert book(client, booking_setup, 10, "pay_later").status_code == 201
