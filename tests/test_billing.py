"""Organization subscription: $20 + $5 per master + $1 per service, and the overdue scale."""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from test_payments import stripe_event

from services.billing.penalty import penalty_percentage
from services.billing.pricing import organization_quote

DAY = "2030-01-07"


def test_organization_quote():
    quote = organization_quote(0, 0)
    assert quote["monthly_amount"] == Decimal("15.00")
    quote = organization_quote(2, 3)
    assert quote["personnel_amount"] == Decimal("6.00")
    assert quote["service_amount"] == Decimal("1.50")
    assert quote["monthly_amount"] == Decimal("22.50")
    assert quote["currency"] == "USD"


@pytest.mark.parametrize(
    ("days", "expected"),
    [(0, 20), (6, 20), (7, 40), (13, 40), (14, 60), (20, 60), (21, 60), (24, 60), (27, 60), (28, 60)],
)
def test_penalty_scale_boundaries(days, expected):
    # A.10: the 21..27 gap of the old scale stays at 60 %.
    assert penalty_percentage(days) == expected


def org_id(setup) -> uuid.UUID:
    return uuid.UUID(setup["organization"]["id"])


def make_billable(client, db_execute, setup) -> None:
    db_execute(
        "UPDATE subscriptions SET stripe_customer_id = 'cus_biz', stripe_subscription_id = 'sub_biz' "
        "WHERE organization_id = :o",
        o=str(org_id(setup)),
    )


def fail_invoice(client, run_worker, amount_due: int = 5000):
    return stripe_event(
        client, run_worker, "invoice.payment_failed",
        {"id": "in_1", "customer": "cus_biz", "amount_due": amount_due, "currency": "usd",
         "status": "open"},
    )


def subscription(client, setup) -> dict:
    resp = client.get("/api/v1/billing/subscription", headers=setup["tenant"]["headers"])
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_registration_starts_a_trial(client, run_worker, booking_setup):
    run_worker()
    sub = subscription(client, booking_setup)
    assert sub["status"] == "trialing"
    assert sub["trial_end"] is not None
    assert sub["currency"] == "USD"
    assert Decimal(sub["base_amount"]) == Decimal("15.00")
    assert sub["personnel_count"] == 1
    assert Decimal(sub["personnel_unit_amount"]) == Decimal("3.00")
    assert sub["service_count"] == 1
    assert Decimal(sub["service_unit_amount"]) == Decimal("0.50")
    assert Decimal(sub["monthly_amount"]) == Decimal("18.50")
    assert sub["is_overdue"] is False
    assert sub["penalty_percentage"] == 0


def test_provisioning_with_stripe_creates_customer_and_subscription(
    client, run_worker, adapters, make_tenant, monkeypatch
):
    from core.config import settings

    monkeypatch.setattr(settings, "stripe_org_base_price_id", "price_base")
    monkeypatch.setattr(settings, "stripe_org_personnel_price_id", "price_master")
    monkeypatch.setattr(settings, "stripe_org_service_price_id", "price_service")
    tenant = make_tenant()
    run_worker()
    sub_call = adapters.gateway.of("create_subscription")[0]
    assert sub_call["trial_days"] == 14
    # A brand-new business has the administrator only: $20, no masters or services yet.
    assert sub_call["items"] == [{"price_id": "price_base", "quantity": 1}]
    sub = subscription(client, {"tenant": tenant, "organization": tenant["organization"]})
    assert sub["status"] == "trialing"
    assert Decimal(sub["monthly_amount"]) == Decimal("15.00")


def test_adding_a_master_raises_the_bill_and_syncs_stripe(
    client, run_worker, booking_setup, adapters, monkeypatch, db_execute, db_query
):
    from core.config import settings

    run_worker()
    monkeypatch.setattr(settings, "stripe_org_base_price_id", "price_base")
    monkeypatch.setattr(settings, "stripe_org_personnel_price_id", "price_master")
    monkeypatch.setattr(settings, "stripe_org_service_price_id", "price_service")
    make_billable(client, db_execute, booking_setup)
    before = subscription(client, booking_setup)
    assert Decimal(before["monthly_amount"]) == Decimal("18.50")

    shared = client.post(
        "/api/v1/personnel",
        json={"organization_id": booking_setup["organization"]["id"], "name": "Taken",
              "service_ids": [booking_setup["service"]["id"]]},
        headers=booking_setup["tenant"]["headers"],
    )
    assert shared.status_code == 409

    resp = client.post(
        "/api/v1/personnel",
        json={"organization_id": booking_setup["organization"]["id"], "name": "Extra",
              "service_ids": []},
        headers=booking_setup["tenant"]["headers"],
    )
    assert resp.status_code == 201, resp.text
    after = subscription(client, booking_setup)
    assert after["personnel_count"] == 2
    assert Decimal(after["personnel_amount"]) == Decimal("6.00")
    assert Decimal(after["monthly_amount"]) == Decimal("21.50")
    synced = adapters.gateway.of("sync_subscription_items")
    assert synced[-1]["items"] == [
        {"price_id": "price_base", "quantity": 1},
        {"price_id": "price_master", "quantity": 2},
        {"price_id": "price_service", "quantity": 1},
    ]

    # Two more masters are both allowed: there is no seat cap.
    payload = {"organization_id": booking_setup["organization"]["id"], "name": "Racer",
               "service_ids": []}

    def create(_):
        return client.post("/api/v1/personnel", json=payload,
                           headers=booking_setup["tenant"]["headers"]).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(create, range(2)))
    assert codes == [201, 201]
    assert db_query("SELECT count(*) FROM personnel WHERE organization_id = :o AND deleted_at IS NULL",
                    o=str(org_id(booking_setup)))[0][0] == 4


def test_invoice_lifecycle_from_webhooks(client, run_worker, booking_setup, db_execute):
    run_worker()
    make_billable(client, db_execute, booking_setup)
    fail_invoice(client, run_worker)

    sub = subscription(client, booking_setup)
    assert sub["status"] == "past_due" and sub["is_overdue"]
    assert sub["days_overdue"] == 0
    assert sub["penalty_percentage"] == 20
    assert Decimal(sub["penalty_amount"]) == Decimal("10.00")
    assert Decimal(sub["total_due_amount"]) == Decimal("60.00")
    assert sub["days_until_data_deletion"] == 28

    invoices = client.get("/api/v1/billing/invoices", headers=booking_setup["tenant"]["headers"]).json()
    assert len(invoices) == 1 and invoices[0]["status"] == "open"
    assert Decimal(invoices[0]["base_amount"]) == Decimal("50.00")


def test_overdue_subscription_blocks_bookings_and_masters(client, run_worker, booking_setup,
                                                          db_execute):
    run_worker()
    make_billable(client, db_execute, booking_setup)
    headers = booking_setup["tenant"]["headers"]
    booking = {"customer_id": booking_setup["customer"]["id"],
               "service_id": booking_setup["service"]["id"],
               "personnel_id": booking_setup["personnel"]["id"],
               "payment_type": "on_site",
               "start": f"{DAY}T10:00:00+00:00"}
    assert client.post("/api/v1/bookings", json=booking, headers=headers).status_code == 201

    fail_invoice(client, run_worker)
    blocked = client.post("/api/v1/bookings", json={**booking, "start": f"{DAY}T12:00:00+00:00"},
                          headers=headers)
    assert blocked.status_code == 402
    hire = client.post("/api/v1/personnel", headers=headers,
                       json={"organization_id": booking_setup["organization"]["id"], "name": "X",
                             "service_ids": [booking_setup["service"]["id"]]})
    assert hire.status_code == 402

    stripe_event(client, run_worker, "invoice.paid",
                 {"id": "in_1", "customer": "cus_biz", "amount_due": 5000, "currency": "usd",
                  "status": "paid"})
    assert subscription(client, booking_setup)["status"] == "active"
    assert client.post("/api/v1/bookings", json={**booking, "start": f"{DAY}T12:00:00+00:00"},
                       headers=headers).status_code == 201


def test_status_is_set_by_webhooks_only(client, run_worker, booking_setup, db_execute):
    run_worker()
    make_billable(client, db_execute, booking_setup)
    stripe_event(client, run_worker, "customer.subscription.updated",
                 {"id": "sub_biz", "customer": "cus_biz", "status": "active",
                  "current_period_end": 1900000000})
    assert subscription(client, booking_setup)["status"] == "active"
    stripe_event(client, run_worker, "customer.subscription.updated",
                 {"id": "sub_biz", "customer": "cus_biz", "status": "past_due"})
    assert subscription(client, booking_setup)["status"] == "past_due"


def test_overdue_job_applies_each_step_of_the_scale(client, run_worker, booking_setup, adapters,
                                                    db_execute, email_sender, db_query):
    run_worker()
    make_billable(client, db_execute, booking_setup)
    fail_invoice(client, run_worker)
    billing = client.app.state.services.overdue
    since = billing._store.get_subscription(org_id(booking_setup)).past_due_since

    def run(day: int) -> None:
        billing.process_overdue(now=since + timedelta(days=day, minutes=1))

    def pct() -> int:
        return client.get("/api/v1/billing/invoices",
                          headers=booking_setup["tenant"]["headers"]).json()[0]["penalty_percentage"]

    run(0)
    assert pct() == 20
    run(6)
    assert pct() == 20
    run(7)
    assert pct() == 40
    run(13)
    assert pct() == 40
    run(14)
    assert pct() == 60
    for day in (20, 21, 24, 27):  # the old gap: still 60 %
        run(day)
        assert pct() == 60
    run(27)  # idempotent: re-running a day changes nothing
    items = adapters.gateway.of("create_invoice_item")
    assert [i["amount_minor"] for i in items] == [1000, 1000, 1000]  # 20% of 50.00, +20, +20
    assert all(i["customer_id"] == "cus_biz" for i in items)

    status = client.app.state.services.billing.subscription_status
    assert status(booking_setup["organization"]["id"],
                                       now=since + timedelta(days=27, hours=1))[
        "days_until_data_deletion"] == 1

    # warnings 7 / 3 / 1 day before deletion (days 21, 25, 27) go to the admin
    run(25)
    subjects = [m.subject for m in email_sender.sent_messages]
    assert subjects.count("Your account will be deleted soon") == 3  # days 21, 25, 27


def test_overdue_job_deletes_the_organization_at_28_days(client, run_worker, booking_setup,
                                                         adapters, db_execute, email_sender):
    run_worker()
    make_billable(client, db_execute, booking_setup)
    fail_invoice(client, run_worker)
    billing = client.app.state.services.overdue
    since = billing._store.get_subscription(org_id(booking_setup)).past_due_since

    billing.process_overdue(now=since + timedelta(days=27, hours=23))
    assert client.get(f"/api/v1/organizations/{booking_setup['organization']['id']}").status_code == 200

    billing.process_overdue(now=since + timedelta(days=28, minutes=1))
    assert client.get(f"/api/v1/organizations/{booking_setup['organization']['id']}").status_code == 404
    assert adapters.gateway.of("cancel_subscription") == [{"subscription_id": "sub_biz"}]
    assert "Your account was deleted" in [m.subject for m in email_sender.sent_messages]


def test_pay_invoice_and_payment_method(client, run_worker, booking_setup, adapters, db_execute):
    run_worker()
    make_billable(client, db_execute, booking_setup)
    fail_invoice(client, run_worker)
    headers = booking_setup["tenant"]["headers"]
    invoice = client.get("/api/v1/billing/invoices", headers=headers).json()[0]

    paid = client.post(f"/api/v1/billing/invoices/{invoice['id']}/pay", headers=headers)
    assert paid.status_code == 200 and paid.json()["status"] == "paid"
    assert adapters.gateway.of("pay_invoice") == [{"invoice_id": "in_1"}]
    again = client.post(f"/api/v1/billing/invoices/{invoice['id']}/pay", headers=headers)
    assert again.status_code == 409
    assert client.post("/api/v1/billing/invoices/not-a-uuid/pay", headers=headers).status_code == 404

    method = client.post("/api/v1/billing/payment-method", headers=headers)
    assert method.status_code == 201
    assert method.json()["url"].startswith("https://checkout.stripe.test")
    # raw tokens are not accepted any more: no body at all
    session = adapters.gateway.of("create_setup_checkout")[0]
    assert session["customer_id"] == "cus_biz"

    stripe_event(client, run_worker, "checkout.session.completed",
                 {"customer": "cus_biz", "setup_intent": "seti_9", "mode": "setup",
                  "metadata": {"kind": "business_payment_method"}})
    assert adapters.gateway.of("set_default")[0]["setup_intent_id"] == "seti_9"


def test_billing_is_admin_only_and_tenant_scoped(client, make_tenant, make_customer_user,
                                                 run_worker):
    other = make_tenant()
    run_worker()
    customer = make_customer_user()
    assert client.get("/api/v1/billing/subscription", headers=customer["headers"]).status_code == 403
    assert client.get("/api/v1/billing/subscription").status_code == 401
    mine = client.get("/api/v1/billing/subscription", headers=other["headers"]).json()
    assert mine["organization_id"] == other["organization"]["id"]
