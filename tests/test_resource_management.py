"""Phase 4: PATCH / DELETE / search / analytics / reviews."""
from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from card_confirm import confirm_saved_card
from fakes import BUSINESS_DETAILS

API = "/api/v1"
DAY = "2030-01-07"  # a Monday: the default master works Mon-Fri 09:00-17:00 UTC


def at(hour: int, minute: int = 0, day: str = DAY) -> str:
    return f"{day}T{hour:02d}:{minute:02d}:00+00:00"


def make_booking(
    client: Any, setup: dict, start: str, *, headers: dict | None = None, **overrides: Any
) -> dict:
    payload = {
        "customer_id": setup["customer"]["id"],
        "service_id": setup["service"]["id"],
        "personnel_id": setup["personnel"]["id"],
        "start": start,
        "payment_type": "on_site",
        **overrides,
    }
    resp = client.post(f"{API}/bookings", json=payload, headers=headers or {})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def confirm(client: Any, booking_id: str) -> dict:
    confirm_saved_card(client, booking_id)
    resp = client.get(f"{API}/bookings/{booking_id}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "confirmed"
    return resp.json()


# =============================================================== 4.2 PATCH
def test_patch_my_organization_is_partial(client, make_tenant):
    tenant = make_tenant()
    before = tenant["organization"]

    resp = client.patch(f"{API}/organizations/me", json={"name": "New name"}, headers=tenant["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "New name"
    assert body["timezone"] == before["timezone"]
    assert body["slot_step_minutes"] == before["slot_step_minutes"]

    resp = client.patch(
        f"{API}/organizations/me",
        json={"timezone": "Europe/Kyiv", "slot_step_minutes": 30, "min_lead_minutes": 60},
        headers=tenant["headers"],
    )
    assert resp.status_code == 200
    assert resp.json()["name"] == "New name"
    assert (resp.json()["timezone"], resp.json()["slot_step_minutes"]) == ("Europe/Kyiv", 30)


@pytest.mark.parametrize(
    "body",
    [{}, {"name": None}, {"name": ""}, {"timezone": "Mars/Base"}, {"slot_step_minutes": 7}, {"foo": 1}],
)
def test_patch_my_organization_rejects_bad_input(client, make_tenant, body):
    tenant = make_tenant()
    resp = client.patch(f"{API}/organizations/me", json=body, headers=tenant["headers"])
    assert resp.status_code == 422


def test_patch_my_organization_saves_and_clears_address(client, make_tenant):
    tenant = make_tenant()
    headers = tenant["headers"]
    org_id = tenant["organization"]["id"]
    registered = BUSINESS_DETAILS["address"]["street"]
    assert client.get(f"{API}/organizations/{org_id}").json()["address"]["street"] == registered
    listed = client.get(f"{API}/organizations", headers=headers).json()["items"][0]
    assert listed["address"]["street"] == registered

    saved = client.patch(
        f"{API}/organizations/me",
        json={
            "address": {
                "country": "by",
                "city": "Минск",
                "street": "ул. Немига",
                "building": "5",
                "postal_code": "220004",
            }
        },
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    address = saved.json()["address"]
    assert address["country"] == "BY"
    assert address["region"] is None and address["apartment"] is None
    assert address["formatted"] == "ул. Немига, 5, Минск, 220004"
    assert client.patch(
        f"{API}/organizations/{org_id}/settings",
        json={"slot_step_minutes": 30},
        headers=headers,
    ).json()["address"] == address

    cleared = client.patch(f"{API}/organizations/me", json={"address": None}, headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["address"] is None
    assert client.patch(
        f"{API}/organizations/me", json={"address": {"country": "Belarus"}}, headers=headers
    ).status_code == 422


def test_patch_my_organization_is_admin_only(client, booking_setup, make_staff, make_customer_user):
    staff = make_staff(booking_setup["tenant"], booking_setup["personnel"])
    customer = make_customer_user()
    for who in (staff, customer):
        resp = client.patch(f"{API}/organizations/me", json={"name": "x"}, headers=who["headers"])
        assert resp.status_code == 403
    assert client.patch(f"{API}/organizations/me", json={"name": "x"}, headers={"Authorization": ""}).status_code in (401, 403)


def test_patch_service_bumps_version_only_on_price_or_duration(client, booking_setup):
    service = booking_setup["service"]
    url = f"{API}/services/{service['id']}"

    renamed = client.patch(url, json={"name": "Haircut"}).json()
    assert (renamed["name"], renamed["version"]) == ("Haircut", 1)

    repriced = client.patch(url, json={"cost": 80}).json()
    assert (repriced["cost"], repriced["version"]) == (80, 2)

    same_cost = client.patch(url, json={"cost": 80}).json()
    assert same_cost["version"] == 2

    deactivated = client.patch(url, json={"active": False}).json()
    assert deactivated["active"] is False and deactivated["version"] == 2
    assert client.patch(url, json={"cost": -1}).status_code == 422
    assert client.patch(url, json={}).status_code == 422


def test_patch_service_duration_reaches_future_bookings_but_not_the_price(client, booking_setup):
    service = booking_setup["service"]
    booking = make_booking(client, booking_setup, at(10))
    assert client.patch(f"{API}/services/{service['id']}", json={"duration_minutes": 90, "cost": 99}).status_code == 200

    moved = client.get(f"{API}/bookings/{booking['id']}").json()
    assert _utc(moved["start"]) == datetime(2030, 1, 7, 10, tzinfo=UTC)
    assert _utc(moved["end"]) == datetime(2030, 1, 7, 11, 30, tzinfo=UTC)
    # The price snapshot of the booking is not rewritten.
    from sqlalchemy import text

    from database import engine

    with engine.begin() as conn:
        price = conn.execute(
            text("SELECT price_amount FROM bookings WHERE id = :i"), {"i": booking["id"]}
        ).scalar_one()
    assert float(price) == 50.0


def test_patch_service_duration_that_collides_is_refused(client, booking_setup):
    service = booking_setup["service"]
    make_booking(client, booking_setup, at(10))
    second = make_booking(client, booking_setup, at(11))

    resp = client.patch(f"{API}/services/{service['id']}", json={"duration_minutes": 120})
    assert resp.status_code == 409
    unchanged = client.get(f"{API}/services/{service['id']}").json()
    assert (unchanged["duration_minutes"], unchanged["version"]) == (60, 1)
    assert _utc(client.get(f"{API}/bookings/{second['id']}").json()["end"]) == datetime(
        2030, 1, 7, 12, tzinfo=UTC
    )


def test_patch_foreign_service_is_404(client, booking_setup, make_tenant, make_service):
    other = make_tenant()
    foreign = make_service(other)
    resp = client.patch(f"{API}/services/{foreign['id']}", json={"name": "hack"})
    assert resp.status_code == 404
    assert client.get(f"{API}/services/{foreign['id']}").json()["name"] == foreign["name"]


def test_patch_personnel_name_and_bio(client, booking_setup, make_tenant, make_service, make_personnel):
    master = booking_setup["personnel"]
    resp = client.patch(f"{API}/personnel/{master['id']}", json={"bio": "10 years"})
    assert resp.status_code == 200
    assert (resp.json()["bio"], resp.json()["name"]) == ("10 years", master["name"])
    assert client.patch(f"{API}/personnel/{master['id']}", json={"name": None}).status_code == 422

    other = make_tenant()
    foreign = make_personnel(other, [make_service(other)["id"]])
    assert client.patch(f"{API}/personnel/{foreign['id']}", json={"name": "x"}).status_code == 404


def test_replace_and_unassign_personnel_services(client, booking_setup, make_service, make_tenant):
    setup = booking_setup
    master = setup["personnel"]
    second = make_service(setup["tenant"], name="Beard")
    foreign_service = make_service(make_tenant())

    resp = client.put(f"{API}/personnel/{master['id']}/services", json={"service_ids": [second["id"]]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["service_ids"] == [second["id"]]

    # A service of another organization is refused.
    resp = client.put(
        f"{API}/personnel/{master['id']}/services", json={"service_ids": [foreign_service["id"]]}
    )
    assert resp.status_code == 422

    both = [setup["service"]["id"], second["id"]]
    assert client.put(f"{API}/personnel/{master['id']}/services", json={"service_ids": both}).status_code == 200

    # An assigned service with a live future booking cannot be taken away.
    make_booking(client, setup, at(10))
    resp = client.delete(f"{API}/personnel/{master['id']}/services/{setup['service']['id']}")
    assert resp.status_code == 409
    resp = client.put(f"{API}/personnel/{master['id']}/services", json={"service_ids": [second["id"]]})
    assert resp.status_code == 409

    assert client.delete(f"{API}/personnel/{master['id']}/services/{second['id']}").status_code == 204
    assert client.delete(f"{API}/personnel/{master['id']}/services/{second['id']}").status_code == 404
    assert client.get(f"{API}/personnel/{master['id']}").json()["service_ids"] == [setup["service"]["id"]]


def test_patch_customer_partially(client, make_tenant, make_customer):
    tenant = make_tenant()
    customer = make_customer(tenant, email="old@example.com")
    url = f"{API}/customers/{customer['id']}"

    resp = client.patch(url, json={"last_name": "Byron"}, headers=tenant["headers"])
    assert resp.status_code == 200
    assert (resp.json()["last_name"], resp.json()["first_name"]) == ("Byron", customer["first_name"])

    resp = client.patch(url, json={"phone": "380 50 111 22 33"}, headers=tenant["headers"])
    assert resp.json()["phone"] == "+380501112233"

    assert client.patch(url, json={"email": None}, headers=tenant["headers"]).json()["email"] is None
    assert client.patch(url, json={"first_name": None}, headers=tenant["headers"]).status_code == 422
    assert client.patch(url, json={"phone": "abc"}, headers=tenant["headers"]).status_code == 422


def test_patch_customer_phone_conflict_and_foreign_customer(client, make_tenant, make_customer):
    a, b = make_tenant(), make_tenant()
    first = make_customer(a)
    second = make_customer(a)
    resp = client.patch(
        f"{API}/customers/{second['id']}", json={"phone": first["phone"]}, headers=a["headers"]
    )
    assert resp.status_code == 409

    theirs = make_customer(b)
    resp = client.patch(f"{API}/customers/{theirs['id']}", json={"first_name": "x"}, headers=a["headers"])
    assert resp.status_code == 404


def test_shared_customer_profile_cannot_be_edited_by_a_business(
    client, make_tenant, make_customer, make_customer_user
):
    a, b = make_tenant(), make_tenant()
    shared = make_customer(a)
    again = client.post(  # the same person is also a client of business B
        f"{API}/customers",
        json={"first_name": shared["first_name"], "last_name": shared["last_name"], "phone": shared["phone"]},
        headers=b["headers"],
    )
    assert again.status_code == 201
    resp = client.patch(f"{API}/customers/{shared['id']}", json={"first_name": "Evil"}, headers=a["headers"])
    assert resp.status_code == 409

    account = make_customer_user()
    mine = client.post(
        f"{API}/customers",
        json={"first_name": "Grace", "last_name": "Hopper", "phone": account["user"]["customer_id"] and _phone_of(client, account)},
        headers=a["headers"],
    )
    assert mine.status_code == 201
    resp = client.patch(f"{API}/customers/{mine.json()['id']}", json={"first_name": "Evil"}, headers=a["headers"])
    assert resp.status_code == 409


def test_logout_everywhere_kills_access_tokens_too(client, make_tenant):
    tenant = make_tenant()
    assert client.get(f"{API}/auth/me", headers=tenant["headers"]).status_code == 200
    assert client.post(f"{API}/auth/sessions/revoke-all", headers=tenant["headers"]).status_code == 204
    assert client.get(f"{API}/auth/me", headers=tenant["headers"]).status_code == 401
    # A fresh sign-in works straight away.
    login = client.post(f"{API}/auth/login", json={"email": tenant["email"], "password": tenant["password"]})
    assert login.status_code == 200
    fresh = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get(f"{API}/auth/me", headers=fresh).status_code == 200


def test_known_name_and_phone_do_not_reveal_the_email(client, make_tenant, make_customer_user):
    account = make_customer_user(first_name="Grace", last_name="Hopper")
    phone = _phone_of(client, account)
    business = make_tenant()
    h = business["headers"]

    linked = client.post(
        f"{API}/customers",
        json={"first_name": "grace", "last_name": "HOPPER", "phone": phone},
        headers=h,
    )
    assert linked.status_code == 201, linked.text
    body = linked.json()
    assert body["email"] is None
    assert account["email"] not in linked.text

    got = client.get(f"{API}/customers/{body['id']}", headers=h)
    assert got.status_code == 200 and got.json()["email"] is None
    listed = client.get(f"{API}/customers", headers=h).json()["items"]
    assert [c["email"] for c in listed] == [None]
    # The hidden address cannot be probed through the search either.
    probe = client.get(f"{API}/customers", params={"q": account["email"]}, headers=h).json()
    assert probe["items"] == []

    # Once the person books with this business, the address becomes visible to it.
    client.app.state.services["customers"].ensure_linked(
        business["organization"]["id"], body["id"]
    )
    assert client.get(f"{API}/customers/{body['id']}", headers=h).json()["email"] == account["email"]


def test_phone_alone_does_not_reveal_another_businesses_client(client, make_tenant, make_customer):
    a, b = make_tenant(), make_tenant()
    theirs = make_customer(a, email="private@example.com")
    probe = client.post(
        f"{API}/customers",
        json={"first_name": "Any", "last_name": "Body", "phone": theirs["phone"]},
        headers=b["headers"],
    )
    assert probe.status_code == 409
    assert "private@example.com" not in probe.text
    assert client.get(f"{API}/customers/{theirs['id']}", headers=b["headers"]).status_code == 404


def _phone_of(client: Any, account: dict) -> str:
    from sqlalchemy import text

    from database import engine

    with engine.begin() as conn:
        return conn.execute(
            text("SELECT phone FROM customer_profiles WHERE id = :i"),
            {"i": account["user"]["customer_id"]},
        ).scalar_one()


def test_change_password_requires_current_and_revokes_sessions(client, make_tenant):
    tenant = make_tenant()
    me = f"{API}/auth/me"

    bad = client.patch(me, json={"current_password": "wrong-password-1", "new_password": "NewPassw0rd!xyz"}, headers=tenant["headers"])
    assert bad.status_code == 422
    assert client.patch(me, json={"current_password": tenant["password"]}, headers=tenant["headers"]).status_code == 422

    ok = client.patch(
        me,
        json={"current_password": tenant["password"], "new_password": "NewPassw0rd!xyz"},
        headers=tenant["headers"],
    )
    assert ok.status_code == 200, ok.text
    # Every refresh token is gone ...
    refresh = client.post(f"{API}/auth/refresh", json={"refresh_token": tenant["tokens"]["refresh_token"]})
    assert refresh.status_code == 401
    # ... and only the new password signs in.
    old = client.post(f"{API}/auth/login", json={"email": tenant["email"], "password": tenant["password"]})
    new = client.post(f"{API}/auth/login", json={"email": tenant["email"], "password": "NewPassw0rd!xyz"})
    assert (old.status_code, new.status_code) == (422, 200)


def test_change_email_needs_confirmation_from_the_new_address(client, make_tenant, email_sender):
    tenant = make_tenant()
    other = make_tenant()
    me = f"{API}/auth/me"
    new_email = f"fresh-{uuid.uuid4().hex[:8]}@example.com"

    taken = client.patch(me, json={"current_password": tenant["password"], "email": other["email"]}, headers=tenant["headers"])
    assert taken.status_code == 409

    resp = client.patch(me, json={"current_password": tenant["password"], "email": new_email}, headers=tenant["headers"])
    assert resp.status_code == 200
    assert resp.json()["email"] == tenant["email"]  # not changed yet

    message = next(m for m in reversed(email_sender.sent_messages) if m.to_email == new_email)
    token = re.search(r"token=([\w\-]+)", message.html_body).group(1)  # type: ignore[union-attr]

    assert client.get(me, headers=tenant["headers"]).status_code == 200  # still valid until confirmed
    confirmed = client.post(f"{API}/auth/me/email/confirm", json={"token": token})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["email"] == new_email
    # The access token issued before the change is dead at once (not after 30 minutes).
    assert client.get(me, headers=tenant["headers"]).status_code == 401
    assert client.post(f"{API}/auth/login", json={"email": new_email, "password": tenant["password"]}).status_code == 200
    assert client.post(f"{API}/auth/login", json={"email": tenant["email"], "password": tenant["password"]}).status_code == 422
    # A link works once.
    assert client.post(f"{API}/auth/me/email/confirm", json={"token": token}).status_code == 422
    assert client.post(f"{API}/auth/me/email/confirm", json={"token": "nope"}).status_code == 422


# ============================================================ 4.3 DELETE
def test_delete_service_hides_it_but_keeps_history(client, booking_setup):
    setup = booking_setup
    service_id = setup["service"]["id"]
    booking = make_booking(client, setup, at(10))

    assert client.delete(f"{API}/services/{service_id}").status_code == 204

    assert client.get(f"{API}/services/{service_id}").status_code == 404
    listed = client.get(f"{API}/services").json()["items"]
    assert service_id not in [s["id"] for s in listed]
    assert client.get(f"{API}/personnel/{setup['personnel']['id']}").json()["service_ids"] == []
    assert client.get(f"{API}/bookings/{booking['id']}").status_code == 200  # history stays
    resp = client.post(
        f"{API}/bookings",
        json={
            "customer_id": setup["customer"]["id"],
            "service_id": service_id,
            "personnel_id": setup["personnel"]["id"],
            "start": at(14),
            "payment_type": "on_site",
        },
    )
    assert resp.status_code == 404
    assert client.delete(f"{API}/services/{service_id}").status_code == 404


def test_delete_foreign_service_is_404(client, booking_setup, make_tenant, make_service):
    foreign = make_service(make_tenant())
    assert client.delete(f"{API}/services/{foreign['id']}").status_code == 404
    assert client.get(f"{API}/services/{foreign['id']}").status_code == 200


def test_delete_personnel_is_refused_while_bookings_are_active(client, booking_setup, make_staff):
    setup = booking_setup
    master = setup["personnel"]
    staff = make_staff(setup["tenant"], master)
    booking = make_booking(client, setup, at(10))

    resp = client.delete(f"{API}/personnel/{master['id']}")
    assert resp.status_code == 409
    assert booking["id"] in resp.json()["detail"]
    assert client.get(f"{API}/personnel/{master['id']}").status_code == 200

    assert client.post(f"{API}/bookings/{booking['id']}/cancel").status_code == 200
    assert client.delete(f"{API}/personnel/{master['id']}").status_code == 204

    assert client.get(f"{API}/personnel/{master['id']}").status_code == 404
    assert master["id"] not in [m["id"] for m in client.get(f"{API}/personnel").json()["items"]]
    # The staff account of the retired master no longer works.
    assert client.get(f"{API}/auth/me", headers=staff["headers"]).status_code == 401
    login = client.post(f"{API}/auth/login", json={"email": staff["email"], "password": staff["password"]})
    assert login.status_code == 422
    # Past data keeps working.
    assert client.get(f"{API}/bookings/{booking['id']}").json()["status"] == "cancelled"
    slots = client.get(f"{API}/availability", params={"service_id": setup["service"]["id"], "day": DAY})
    assert slots.status_code == 200 and slots.json() == []


def test_delete_customer_needs_no_active_bookings_and_frees_the_phone(client, booking_setup):
    setup = booking_setup
    customer = setup["customer"]
    booking = make_booking(client, setup, at(10))

    assert client.delete(f"{API}/customers/{customer['id']}").status_code == 409
    client.post(f"{API}/bookings/{booking['id']}/cancel")
    assert client.delete(f"{API}/customers/{customer['id']}").status_code == 204

    assert client.get(f"{API}/customers/{customer['id']}").status_code == 404
    assert customer["id"] not in [c["id"] for c in client.get(f"{API}/customers").json()["items"]]
    assert client.delete(f"{API}/customers/{customer['id']}").status_code == 404

    # The same phone can be registered again, as a fresh profile.
    again = client.post(
        f"{API}/customers",
        json={"first_name": "Ada", "last_name": "New", "phone": customer["phone"]},
    )
    assert again.status_code == 201
    assert again.json()["id"] != customer["id"]
    # The old profile is anonymised; the booking history still points at it.
    assert _row(f"SELECT first_name, email FROM customer_profiles WHERE id = '{customer['id']}'") == ("Deleted", None)
    assert client.get(f"{API}/bookings/{booking['id']}").status_code == 200


def test_delete_customer_shared_with_another_business_only_leaves_this_one(client, make_tenant, make_customer):
    a, b = make_tenant(), make_tenant()
    mine = make_customer(a)
    client.post(
        f"{API}/customers",
        json={"first_name": mine["first_name"], "last_name": mine["last_name"], "phone": mine["phone"]},
        headers=b["headers"],
    )
    assert client.delete(f"{API}/customers/{mine['id']}", headers=a["headers"]).status_code == 204
    assert client.get(f"{API}/customers/{mine['id']}", headers=a["headers"]).status_code == 404
    still_there = client.get(f"{API}/customers/{mine['id']}", headers=b["headers"])
    assert still_there.status_code == 200
    assert still_there.json()["first_name"] == mine["first_name"]  # not erased


def _row(sql: str) -> tuple:
    from sqlalchemy import text

    from database import engine

    with engine.begin() as conn:
        return tuple(conn.execute(text(sql)).one())


def test_customer_deletes_own_account(client, booking_setup, make_customer_user):
    setup = booking_setup
    account = make_customer_user()
    customer_id = account["user"]["customer_id"]
    booking = make_booking(
        client, setup, at(10), headers=account["headers"], customer_id=customer_id
    )
    phone = _phone_of(client, account)

    assert client.delete(f"{API}/auth/me", headers=account["headers"]).status_code == 204

    assert client.get(f"{API}/auth/me", headers=account["headers"]).status_code == 401
    login = client.post(f"{API}/auth/login", json={"email": account["email"], "password": account["password"]})
    assert login.status_code == 422
    refresh = client.post(f"{API}/auth/refresh", json={"refresh_token": account["tokens"]["refresh_token"]})
    assert refresh.status_code == 401
    got = client.get(f"{API}/bookings/{booking['id']}").json()
    assert (got["status"], got["cancelled_by"], got["cancellation_reason"]) == (
        "cancelled",
        "customer",
        "account_deleted",
    )
    assert _row(f"SELECT first_name, last_name, email FROM customer_profiles WHERE id = '{customer_id}'") == (
        "Deleted",
        "Customer",
        None,
    )
    # Phone and e-mail can be used again.
    again = client.post(
        f"{API}/auth/register/customer",
        json={"first_name": "Re", "last_name": "Turn", "phone": phone, "email": account["email"], "password": account["password"]},
    )
    assert again.status_code == 201, again.text


def test_last_admin_cannot_delete_account_but_staff_can(client, booking_setup, make_staff):
    setup = booking_setup
    staff = make_staff(setup["tenant"], setup["personnel"])
    resp = client.delete(f"{API}/auth/me", headers=setup["tenant"]["headers"])
    assert resp.status_code == 409
    assert "organization" in resp.json()["detail"]
    assert client.get(f"{API}/auth/me", headers=setup["tenant"]["headers"]).status_code == 200

    assert client.delete(f"{API}/auth/me", headers=staff["headers"]).status_code == 204
    assert client.get(f"{API}/auth/me", headers=staff["headers"]).status_code == 401
    assert client.get(f"{API}/personnel/{setup['personnel']['id']}").status_code == 200  # master stays


def test_delete_organization_archives_it_with_bookings_and_payments(
    client, booking_setup, make_staff, make_customer_user, db_execute, db_query, run_worker
):
    setup = booking_setup
    org_id = setup["organization"]["id"]
    staff = make_staff(setup["tenant"], setup["personnel"])
    booking = make_booking(client, setup, at(10))
    confirm(client, booking["id"])
    db_execute(
        "INSERT INTO payment_transactions "
        "(id, booking_id, customer_id, organization_id, amount, currency, status, idempotency_key) "
        "VALUES (:id, :b, :c, :o, 50, 'USD', 'succeeded', :k)",
        id=str(uuid.uuid4()),
        b=booking["id"],
        c=setup["customer"]["id"],
        o=org_id,
        k=str(uuid.uuid4()),
    )
    other = _other_tenant_admin(client)

    # Another business cannot delete it; the response does not reveal it exists.
    assert client.delete(f"{API}/organizations/{org_id}", headers=other).status_code == 404
    # Staff cannot either.
    assert client.delete(f"{API}/organizations/{org_id}", headers=staff["headers"]).status_code == 403

    assert client.delete(f"{API}/organizations/{org_id}", headers=setup["tenant"]["headers"]).status_code == 204
    run_worker()

    assert client.get(f"{API}/organizations/{org_id}").status_code == 404
    admin_login = client.post(
        f"{API}/auth/login", json={"email": setup["tenant"]["email"], "password": setup["tenant"]["password"]}
    )
    assert admin_login.status_code == 422
    assert client.get(f"{API}/auth/me", headers=staff["headers"]).status_code == 401

    # The financial archive survives: the confirm charge, the inserted row, and the refund.
    assert db_query("SELECT count(*) FROM payment_transactions WHERE organization_id = :o", o=org_id)[0][0] == 3
    row = db_query("SELECT status, cancelled_by, cancellation_reason FROM bookings WHERE id = :b", b=booking["id"])[0]
    assert tuple(row) == ("cancelled", "business", "organization_deleted")
    org_row = db_query("SELECT deleted_at FROM organizations WHERE id = :o", o=org_id)[0]
    assert org_row[0] is not None
    # Personal data of the business's clients is erased; services/masters are retired.
    assert db_query("SELECT first_name, email FROM customer_profiles WHERE id = :c", c=setup["customer"]["id"])[0] == ("Deleted", None)
    assert db_query("SELECT count(*) FROM services WHERE organization_id = :o AND deleted_at IS NULL", o=org_id)[0][0] == 0
    assert db_query("SELECT count(*) FROM personnel WHERE organization_id = :o AND deleted_at IS NULL", o=org_id)[0][0] == 0
    # `organization.deleted` was emitted and delivered, and the e-mail is free again.
    events = db_query("SELECT event_type, published_at FROM domain_outbox WHERE event_type = 'organization.deleted'")
    assert len(events) == 1 and events[0][1] is not None
    assert (
        client.post(
            f"{API}/auth/register/business",
            json={
                **BUSINESS_DETAILS,
                "organization_name": "Again",
                "timezone": "UTC",
                "email": setup["tenant"]["email"],
                "password": setup["tenant"]["password"],
            },
        ).status_code
        == 201
    )


def _other_tenant_admin(client: Any) -> dict:
    email = f"other-{uuid.uuid4().hex[:8]}@example.com"
    password = "CorrectHorse123!"
    client.post(
        f"{API}/auth/register/business",
        json={**BUSINESS_DETAILS, "organization_name": "Other", "timezone": "UTC", "email": email, "password": password},
    )
    token = client.post(f"{API}/auth/login", json={"email": email, "password": password}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_no_delete_patch_or_put_stub_is_left(client):
    unimplemented = []
    for route in client.app.routes:
        for method in getattr(route, "methods", None) or ():
            if method in ("DELETE", "PATCH", "PUT") and getattr(route, "endpoint", None):
                source = route.endpoint.__doc__ or ""
                if "no realization yet" in source:
                    unimplemented.append(f"{method} {route.path}")
    assert unimplemented == []


# ============================================================ 4.4 search
def test_bookings_filters_and_start_time_order(client, booking_setup, make_customer, make_service, make_personnel):
    setup = booking_setup
    other_service = make_service(setup["tenant"])
    other_master = make_personnel(setup["tenant"], [other_service["id"]])
    other_customer = make_customer(setup["tenant"])

    late = make_booking(client, setup, at(14))
    early = make_booking(client, setup, at(10))
    third = make_booking(client, setup, at(11), personnel_id=other_master["id"],
                         service_id=other_service["id"], customer_id=other_customer["id"])
    confirm(client, early["id"])
    client.post(f"{API}/bookings/{late['id']}/cancel")

    def ids(**params: Any) -> list[str]:
        resp = client.get(f"{API}/bookings", params=params)
        assert resp.status_code == 200, resp.text
        return [b["id"] for b in resp.json()["items"]]

    # Calendar order: by start time, not by creation time.
    assert ids() == [early["id"], third["id"], late["id"]]
    assert ids(status="confirmed") == [early["id"]]
    assert sorted(ids(status=["confirmed", "cancelled"])) == sorted([early["id"], late["id"]])
    assert ids(personnel_id=other_master["id"]) == [third["id"]]
    assert ids(customer_id=other_customer["id"]) == [third["id"]]
    assert ids(personnel_id=setup["personnel"]["id"], status="held") == []
    assert ids(**{"from": at(11), "to": at(14)}) == [third["id"]]  # from inclusive, to exclusive
    assert ids(**{"from": at(14)}) == [late["id"]]
    assert ids(**{"from": at(12, day="2030-01-08")}) == []

    assert client.get(f"{API}/bookings", params={"status": "bogus"}).status_code == 422
    assert client.get(f"{API}/bookings", params={"from": "2030-01-07T10:00:00"}).status_code == 422
    assert client.get(f"{API}/bookings", params={"from": at(14), "to": at(10)}).status_code == 422


def test_bookings_cursor_follows_the_start_time_order(client, booking_setup):
    created = [make_booking(client, booking_setup, at(h))["id"] for h in (15, 9, 12)]
    expected = [created[1], created[2], created[0]]  # 09, 12, 15

    first = client.get(f"{API}/bookings", params={"limit": 2}).json()
    assert [b["id"] for b in first["items"]] == expected[:2]
    assert first["next_cursor"]
    rest = client.get(f"{API}/bookings", params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert [b["id"] for b in rest["items"]] == expected[2:]
    assert rest["next_cursor"] is None


def test_bookings_filters_cannot_widen_the_scope(
    client, booking_setup, make_staff, make_customer_user, make_customer, make_personnel, make_service
):
    setup = booking_setup
    mine = make_staff(setup["tenant"], setup["personnel"])
    other_service = make_service(setup["tenant"])
    other_master = make_personnel(setup["tenant"], [other_service["id"]])
    make_booking(client, setup, at(10))
    theirs = make_booking(client, setup, at(12), personnel_id=other_master["id"], service_id=other_service["id"])

    staff_view = client.get(f"{API}/bookings", params={"personnel_id": other_master["id"]}, headers=mine["headers"])
    assert staff_view.json()["items"] == []
    assert theirs["id"] not in [b["id"] for b in client.get(f"{API}/bookings", headers=mine["headers"]).json()["items"]]

    stranger = make_customer_user()
    resp = client.get(f"{API}/bookings", params={"customer_id": setup["customer"]["id"]}, headers=stranger["headers"])
    assert resp.status_code == 200 and resp.json()["items"] == []


def test_customer_search_by_phone_and_text(client, make_tenant, make_customer):
    tenant = make_tenant()
    ada = make_customer(tenant, first_name="Ada", last_name="Lovelace", email="ada@math.org")
    grace = make_customer(tenant, first_name="Grace", last_name="Hopper", email="grace@navy.mil")
    other = make_tenant()
    make_customer(other, first_name="Ada", last_name="Elsewhere")

    def find(**params: Any) -> list[str]:
        resp = client.get(f"{API}/customers", params=params, headers=tenant["headers"])
        assert resp.status_code == 200, resp.text
        return [c["id"] for c in resp.json()["items"]]

    assert find(phone=ada["phone"]) == [ada["id"]]
    assert find(phone=ada["phone"].replace("+", "").replace("38050", "38 050 ")) == [ada["id"]]
    assert find(phone="+380509999999") == []
    assert find(q="ADA") == [ada["id"]]  # case-insensitive, and only this business's clients
    assert find(q="love") == [ada["id"]]
    assert find(q="navy") == [grace["id"]]
    assert find(q="ada lovel") == [ada["id"]]  # every word has to match
    assert find(q="ada hopper") == []
    assert sorted(find(q="a")) == sorted([ada["id"], grace["id"]])
    assert find(q="%") == []  # wildcards are literal
    assert find(phone=ada["phone"], q="grace") == []
    assert client.get(f"{API}/customers", params={"phone": "abc"}, headers=tenant["headers"]).status_code == 422


def test_service_filters(client, make_tenant, make_service):
    tenant = make_tenant()
    cut = make_service(tenant, name="Haircut")
    color = make_service(tenant, name="Hair colour")
    nails = make_service(tenant, name="Manicure")
    client.patch(f"{API}/services/{nails['id']}", json={"active": False}, headers=tenant["headers"])

    def find(**params: Any) -> list[str]:
        resp = client.get(f"{API}/services", params=params, headers=tenant["headers"])
        assert resp.status_code == 200, resp.text
        return sorted(s["id"] for s in resp.json()["items"])

    assert find() == sorted([cut["id"], color["id"], nails["id"]])
    assert find(active="true") == sorted([cut["id"], color["id"]])
    assert find(active="false") == [nails["id"]]
    assert find(q="hair") == sorted([cut["id"], color["id"]])
    assert find(q="HAIRC") == [cut["id"]]
    assert find(q="hair", active="false") == []
    assert find(q="100%") == []
    assert find(q="_____") == []


def test_search_indexes_exist():
    from database import engine

    with engine.begin() as conn:
        from sqlalchemy import text

        names = {
            r[0]
            for r in conn.execute(
                text("SELECT indexname FROM pg_indexes WHERE indexdef ILIKE '%gin_trgm_ops%'")
            )
        }
    assert {
        "ix_services_name_trgm",
        "ix_customer_profiles_first_name_trgm",
        "ix_customer_profiles_last_name_trgm",
        "ix_customer_profiles_email_trgm",
    } <= names


# ========================================================== 4.5 analytics
def _force(db_execute: Any, booking_id: str, status: str, starts_sql: str, hours: float = 1) -> None:
    db_execute(
        f"UPDATE bookings SET status = '{status}', held_until = NULL, "
        f"starts_at = {starts_sql}, ends_at = {starts_sql} + interval '{int(hours * 60)} minutes', "
        f"completed_at = CASE WHEN '{status}' = 'completed' THEN now() END WHERE id = :i",
        i=booking_id,
    )


def test_analytics_is_admin_only(client, booking_setup, make_staff, make_customer_user):
    staff = make_staff(booking_setup["tenant"], booking_setup["personnel"])
    customer = make_customer_user()
    for path in ("dashboard", "revenue", "bookings"):
        assert client.get(f"{API}/analytics/{path}", headers=staff["headers"]).status_code == 403
        assert client.get(f"{API}/analytics/{path}", headers=customer["headers"]).status_code == 403
        assert client.get(f"{API}/analytics/{path}", headers={"Authorization": ""}).status_code in (401, 403)


def test_analytics_revenue_and_booking_stats_match_a_known_seed(client, booking_setup, make_service, db_execute):
    setup = booking_setup
    tenant = setup["tenant"]
    cheap = make_service(tenant, name="Cheap", cost=30)
    client.put(
        f"{API}/personnel/{setup['personnel']['id']}/services",
        json={"service_ids": [setup["service"]["id"], cheap["id"]]},
    )

    done_a = make_booking(client, setup, at(9))  # 50
    done_b = make_booking(client, setup, at(11))  # 50
    done_c = make_booking(client, setup, at(9, day="2030-01-08"), service_id=cheap["id"])  # 30
    missed = make_booking(client, setup, at(13))
    cancelled = make_booking(client, setup, at(15))
    outside = make_booking(client, setup, at(9, day="2030-02-04"))  # another month
    for booking in (done_a, done_b, done_c, outside):
        _force(db_execute, booking["id"], "completed", f"timestamptz '{booking['start']}'")
    _force(db_execute, missed["id"], "no_show", f"timestamptz '{missed['start']}'")
    client.post(f"{API}/bookings/{cancelled['id']}/cancel")

    revenue = client.get(f"{API}/analytics/revenue", params={"month": "2030-01"}).json()
    assert revenue["month"] == "2030-01"
    assert float(revenue["total_revenue"]) == 130.0
    assert revenue["currency"] == "USD"
    by_service = {r["service_name"]: (r["bookings"], float(r["revenue"])) for r in revenue["breakdown_by_service"]}
    assert by_service == {setup["service"]["name"]: (2, 100.0), "Cheap": (1, 30.0)}
    assert [r["service_name"] for r in revenue["breakdown_by_service"]][0] == setup["service"]["name"]  # by revenue
    by_day = {r["date"]: (r["bookings"], float(r["revenue"])) for r in revenue["breakdown_by_day"]}
    assert by_day == {"2030-01-07": (2, 100.0), "2030-01-08": (1, 30.0)}
    february = client.get(f"{API}/analytics/revenue", params={"month": "2030-02"}).json()
    assert float(february["total_revenue"]) == 50.0
    empty = client.get(f"{API}/analytics/revenue", params={"month": "2031-05"}).json()
    assert float(empty["total_revenue"]) == 0 and empty["breakdown_by_day"] == []
    assert client.get(f"{API}/analytics/revenue", params={"month": "2030-13"}).status_code == 422
    assert client.get(f"{API}/analytics/revenue", params={"month": "January"}).status_code == 422

    stats = client.get(
        f"{API}/analytics/bookings", params={"from_date": "2030-01-07", "to_date": "2030-01-08"}
    ).json()
    assert stats == {
        "from_date": "2030-01-07",
        "to_date": "2030-01-08",
        "total_bookings": 5,
        "held_bookings": 0,
        "confirmed_bookings": 0,
        "completed_bookings": 3,
        "cancelled_bookings": 1,
        "no_show_bookings": 1,
        "expired_bookings": 0,
    }
    one_day = client.get(
        f"{API}/analytics/bookings", params={"from_date": "2030-01-08", "to_date": "2030-01-08"}
    ).json()
    assert one_day["total_bookings"] == 1
    bad = client.get(f"{API}/analytics/bookings", params={"from_date": "2030-01-09", "to_date": "2030-01-08"})
    assert bad.status_code == 422
    too_long = client.get(f"{API}/analytics/bookings", params={"from_date": "2020-01-01", "to_date": "2030-01-01"})
    assert too_long.status_code == 422


def test_analytics_use_the_organization_timezone(client, make_tenant, make_service, make_personnel, make_customer, db_execute):
    tenant = make_tenant(timezone="Pacific/Auckland")  # UTC+13 in January
    service = make_service(tenant)
    master = make_personnel(tenant, [service["id"]])
    customer = make_customer(tenant)
    client.headers.update(tenant["headers"])
    setup = {"service": service, "personnel": master, "customer": customer}
    # 2030-01-07 20:00 UTC is already 2030-01-08 09:00 in Auckland.
    booking = make_booking(client, setup, "2030-01-07T20:00:00+00:00")
    _force(db_execute, booking["id"], "completed", "timestamptz '2030-01-07T20:00:00+00:00'")
    # (the API only offers 09:00-17:00 local; the row was moved afterwards on purpose)

    revenue = client.get(f"{API}/analytics/revenue", params={"month": "2030-01"}).json()
    assert [r["date"] for r in revenue["breakdown_by_day"]] == ["2030-01-08"]
    one_day = client.get(
        f"{API}/analytics/bookings", params={"from_date": "2030-01-08", "to_date": "2030-01-08"}
    ).json()
    assert one_day["completed_bookings"] == 1
    assert client.get(
        f"{API}/analytics/bookings", params={"from_date": "2030-01-07", "to_date": "2030-01-07"}
    ).json()["total_bookings"] == 0


def test_analytics_dashboard(client, booking_setup, make_customer, db_execute):
    setup = booking_setup
    master = setup["personnel"]
    everyday = {"hours": [{"weekday": d, "work_start": "08:00:00", "work_end": "16:00:00"} for d in range(7)]}
    assert client.put(f"{API}/personnel/{master['id']}/working-hours", json=everyday).status_code == 200

    today = "date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
    first = make_booking(client, setup, at(10))
    second = make_booking(client, setup, at(12))
    cancelled = make_booking(client, setup, at(14))
    done = make_booking(client, setup, at(9, day="2030-01-08"))
    _force(db_execute, first["id"], "confirmed", f"{today} + interval '9 hours'")
    _force(db_execute, second["id"], "completed", f"{today} + interval '11 hours'")
    _force(db_execute, cancelled["id"], "cancelled", f"{today} + interval '13 hours'")
    _force(db_execute, done["id"], "completed", f"{today} - interval '15 hours'")  # yesterday 09:00
    make_customer(setup["tenant"])  # one more client joined this month

    stats = client.get(f"{API}/analytics/dashboard").json()
    assert stats["today_bookings"] == 2  # the cancelled one does not count
    assert stats["currency"] == "USD"
    # Revenue of this month: both completed visits, unless "yesterday" fell into the previous month.
    assert float(stats["monthly_revenue"]) in (100.0, 50.0)
    assert stats["new_customers"] == 2  # the booking_setup client and the one above
    assert stats["occupancy_rate"] == pytest.approx(120 / 480)


def test_dashboard_of_an_empty_business(client, make_tenant):
    tenant = make_tenant()
    stats = client.get(f"{API}/analytics/dashboard", headers=tenant["headers"]).json()
    assert float(stats["monthly_revenue"]) == 0
    assert (stats["today_bookings"], stats["new_customers"], stats["occupancy_rate"]) == (0, 0, 0.0)
    assert stats["currency"] == "USD"


# ============================================================ 4.6 reviews
def _completed_visit(client: Any, setup: dict, account: dict, db_execute: Any, hour: int = 10, ended_hours_ago: int = 2) -> dict:
    booking = make_booking(
        client,
        setup,
        at(hour),
        headers=account["headers"],
        customer_id=account["user"]["customer_id"],
    )
    db_execute(
        "UPDATE bookings SET status = 'completed', held_until = NULL, completed_at = now(), "
        f"starts_at = now() - interval '{ended_hours_ago + 1} hours', "
        f"ends_at = now() - interval '{ended_hours_ago} hours' WHERE id = :i",
        i=booking["id"],
    )
    return booking


def test_review_flow_and_rating(client, booking_setup, make_customer_user, db_execute):
    setup = booking_setup
    master_id = setup["personnel"]["id"]
    ann, bob = make_customer_user(), make_customer_user(first_name="Bob")
    visit_a = _completed_visit(client, setup, ann, db_execute, hour=10)
    visit_b = _completed_visit(client, setup, bob, db_execute, hour=12)

    created = client.post(
        f"{API}/bookings/{visit_a['id']}/review", json={"rating": 5, "comment": "Great"}, headers=ann["headers"]
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "published"
    assert client.post(f"{API}/bookings/{visit_b['id']}/review", json={"rating": 2}, headers=bob["headers"]).status_code == 201

    master = client.get(f"{API}/personnel/{master_id}").json()
    assert (master["rating_avg"], master["rating_count"]) == (3.5, 2)

    public = client.get(f"{API}/personnel/{master_id}/reviews", headers={"Authorization": ""})
    assert public.status_code == 200
    items = public.json()["items"]
    assert [r["rating"] for r in items] == [2, 5]  # newest first
    assert {r["author"] for r in items} == {"Grace", "Bob"}  # first names only
    assert all("customer_id" not in r and "booking_id" not in r for r in items)
    page = client.get(f"{API}/personnel/{master_id}/reviews", params={"limit": 1}).json()
    assert len(page["items"]) == 1 and page["next_cursor"]
    rest = client.get(f"{API}/personnel/{master_id}/reviews", params={"limit": 1, "cursor": page["next_cursor"]}).json()
    assert rest["items"][0]["id"] != page["items"][0]["id"]

    # Moderation: the admin hides the 2-star review; the rating follows.
    review_id = next(r["id"] for r in items if r["rating"] == 2)
    hidden = client.post(f"{API}/reviews/{review_id}/hide")
    assert hidden.status_code == 200 and hidden.json()["status"] == "hidden"
    assert client.post(f"{API}/reviews/{review_id}/hide").status_code == 200  # idempotent
    master = client.get(f"{API}/personnel/{master_id}").json()
    assert (master["rating_avg"], master["rating_count"]) == (5.0, 1)
    assert [r["rating"] for r in client.get(f"{API}/personnel/{master_id}/reviews").json()["items"]] == [5]


def test_review_rules(client, booking_setup, make_customer_user, make_tenant, db_execute):
    setup = booking_setup
    ann, bob = make_customer_user(), make_customer_user()
    visit = _completed_visit(client, setup, ann, db_execute)
    url = f"{API}/bookings/{visit['id']}/review"

    # Somebody else's visit is a 404; a business cannot write reviews.
    assert client.post(url, json={"rating": 5}, headers=bob["headers"]).status_code == 404
    assert client.post(url, json={"rating": 5}).status_code == 403
    # Rating is 1..5.
    assert client.post(url, json={"rating": 0}, headers=ann["headers"]).status_code == 422
    assert client.post(url, json={"rating": 6}, headers=ann["headers"]).status_code == 422

    assert client.post(url, json={"rating": 4}, headers=ann["headers"]).status_code == 201
    assert client.post(url, json={"rating": 5}, headers=ann["headers"]).status_code == 409
    master = client.get(f"{API}/personnel/{setup['personnel']['id']}").json()
    assert (master["rating_avg"], master["rating_count"]) == (4.0, 1)


def test_review_needs_a_completed_recent_visit(client, booking_setup, make_customer_user, db_execute):
    setup = booking_setup
    ann = make_customer_user()
    held = make_booking(client, setup, at(9), headers=ann["headers"], customer_id=ann["user"]["customer_id"])
    resp = client.post(f"{API}/bookings/{held['id']}/review", json={"rating": 5}, headers=ann["headers"])
    assert resp.status_code == 422
    confirm(client, held["id"])
    assert client.post(f"{API}/bookings/{held['id']}/review", json={"rating": 5}, headers=ann["headers"]).status_code == 422

    old = _completed_visit(client, setup, ann, db_execute, hour=11, ended_hours_ago=24 * 3)
    assert client.post(f"{API}/bookings/{old['id']}/review", json={"rating": 5}, headers=ann["headers"]).status_code == 422
    recent = _completed_visit(client, setup, ann, db_execute, hour=13, ended_hours_ago=24 * 2 - 1)
    assert client.post(f"{API}/bookings/{recent['id']}/review", json={"rating": 5}, headers=ann["headers"]).status_code == 201


def test_hide_review_is_scoped_to_the_organization(client, booking_setup, make_customer_user, make_tenant, db_execute):
    setup = booking_setup
    ann = make_customer_user()
    visit = _completed_visit(client, setup, ann, db_execute)
    review = client.post(f"{API}/bookings/{visit['id']}/review", json={"rating": 1}, headers=ann["headers"]).json()

    other = make_tenant()
    assert client.post(f"{API}/reviews/{review['id']}/hide", headers=other["headers"]).status_code == 404
    assert client.post(f"{API}/reviews/{review['id']}/hide", headers=ann["headers"]).status_code == 403
    assert client.post(f"{API}/reviews/{uuid.uuid4()}/hide").status_code == 404
    assert client.get(f"{API}/personnel/{setup['personnel']['id']}").json()["rating_count"] == 1


def test_reviews_of_an_unknown_master_is_404(client):
    assert client.get(f"{API}/personnel/{uuid.uuid4()}/reviews").status_code == 404
