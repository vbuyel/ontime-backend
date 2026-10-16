"""Phase 1.6: RBAC and tenant scope.

Every protected endpoint x every role x own/foreign organization.
"""
from __future__ import annotations

import pytest
from card_confirm import confirm_saved_card

DAY = "2030-01-07"
MISSING = "00000000-0000-0000-0000-000000000000"


def at(hour: int) -> str:
    return f"{DAY}T{hour:02d}:00:00+00:00"


@pytest.fixture
def world(client, make_tenant, make_service, make_personnel, make_customer, make_staff, make_customer_user):
    """Tenant A (admin, master with staff login, client) + tenant B + a marketplace customer."""
    a = make_tenant()
    service = make_service(a)
    master = make_personnel(a, [service["id"]])
    other_service = make_service(a)
    other_master = make_personnel(a, [other_service["id"]])
    staff = make_staff(a, master)
    client_record = make_customer(a)
    b = make_tenant()
    service_b = make_service(b)
    master_b = make_personnel(b, [service_b["id"]])
    customer_user = make_customer_user()
    return {
        "a": a,
        "b": b,
        "service": service,
        "other_service": other_service,
        "service_b": service_b,
        "master": master,
        "other_master": other_master,
        "master_b": master_b,
        "staff": staff,
        "client": client_record,
        "customer_user": customer_user,
    }


def book(client, world, headers, *, customer_id=None, personnel=None, hour=10, service=None):
    return client.post(
        "/api/v1/bookings",
        json={
            "customer_id": customer_id or world["client"]["id"],
            "service_id": (service or world["service"])["id"],
            "personnel_id": (personnel or world["master"])["id"],
            "start": at(hour),
            "payment_type": "on_site",
        },
        headers=headers,
    )


# --------------------------------------------------------------- anonymous
PROTECTED = [
    ("POST", "/api/v1/services"),
    ("POST", "/api/v1/personnel"),
    ("POST", "/api/v1/customers"),
    ("GET", "/api/v1/customers"),
    ("GET", f"/api/v1/customers/{MISSING}"),
    ("GET", "/api/v1/organizations"),
    ("POST", f"/api/v1/organizations/{MISSING}/invitations"),
    ("POST", "/api/v1/bookings"),
    ("GET", "/api/v1/bookings"),
    ("GET", f"/api/v1/bookings/{MISSING}"),
    ("POST", f"/api/v1/bookings/{MISSING}/status/cancelled"),
    ("POST", f"/api/v1/bookings/{MISSING}/reschedule"),
    ("DELETE", f"/api/v1/bookings/{MISSING}"),
    ("GET", "/api/v1/notifications"),
    ("GET", "/api/v1/audit"),
    ("GET", "/api/v1/integrations/calendar-events"),
    ("GET", "/api/v1/analytics/dashboard"),
    ("GET", "/api/v1/analytics/revenue"),
    ("GET", "/api/v1/analytics/bookings"),
    ("GET", "/api/v1/billing/subscription"),
    ("GET", "/api/v1/billing/invoices"),
    ("POST", "/api/v1/billing/payment-method"),
    ("DELETE", f"/api/v1/services/{MISSING}"),
    ("DELETE", f"/api/v1/personnel/{MISSING}"),
    ("DELETE", f"/api/v1/customers/{MISSING}"),
    ("DELETE", f"/api/v1/organizations/{MISSING}"),
    ("DELETE", "/api/v1/auth/me"),
]


@pytest.mark.parametrize(("method", "url"), PROTECTED)
def test_protected_endpoints_require_a_token(client, method, url):
    assert client.request(method, url).status_code == 401


def test_public_endpoints_need_no_token(client, world):
    org_id = world["a"]["organization"]["id"]
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/services", params={"organization_id": org_id}).status_code == 200
    assert client.get("/api/v1/personnel", params={"organization_id": org_id}).status_code == 200
    assert client.get(f"/api/v1/services/{world['service']['id']}").status_code == 200
    assert client.get(f"/api/v1/personnel/{world['master']['id']}").status_code == 200
    assert client.get(f"/api/v1/organizations/{org_id}").status_code == 200
    resp = client.get("/api/v1/availability", params={"service_id": world["service"]["id"], "day": DAY})
    assert resp.status_code == 200
    assert resp.json()


def test_billing_system_endpoint_is_removed(client):
    assert client.post("/api/v1/billing/system/process-overdue").status_code in (404, 405)


def test_public_organization_creation_is_removed(client):
    resp = client.post("/api/v1/organizations", json={"name": "x"})
    assert resp.status_code in (401, 404, 405)
    assert client.post("/api/v1/organizations", json={"name": "x"}).status_code != 201


# ------------------------------------------------------- admin-only endpoints
ADMIN_ONLY_STUBS = [
    ("GET", "/api/v1/notifications", 200),
    ("GET", "/api/v1/audit", 200),
    ("GET", "/api/v1/integrations/calendar-events", 200),
    ("GET", "/api/v1/analytics/dashboard", 200),
    ("GET", "/api/v1/billing/subscription", 200),
]


@pytest.mark.parametrize(("method", "url", "admin_status"), ADMIN_ONLY_STUBS)
def test_admin_only_endpoints(client, world, method, url, admin_status):
    url = url.replace("{booking}", MISSING)
    assert client.request(method, url, headers=world["a"]["headers"]).status_code == admin_status
    assert client.request(method, url, headers=world["staff"]["headers"]).status_code == 403
    assert client.request(method, url, headers=world["customer_user"]["headers"]).status_code == 403


def test_catalog_and_personnel_writes_are_admin_only(client, world):
    org_id = world["a"]["organization"]["id"]
    service_body = {"organization_id": org_id, "name": "Cut", "duration_minutes": 30, "cost": 10}
    personnel_body = {
        "organization_id": org_id,
        "name": "M",
        "service_ids": [world["service"]["id"]],
    }
    for who in ("staff", "customer_user"):
        headers = world[who]["headers"]
        assert client.post("/api/v1/services", json=service_body, headers=headers).status_code == 403
        assert client.post("/api/v1/personnel", json=personnel_body, headers=headers).status_code == 403
    assert client.post("/api/v1/services", json=service_body, headers=world["a"]["headers"]).status_code == 201


def test_admin_cannot_write_into_another_organization(client, world):
    body = {
        "organization_id": world["b"]["organization"]["id"],
        "name": "Cut",
        "duration_minutes": 30,
        "cost": 10,
    }
    assert client.post("/api/v1/services", json=body, headers=world["a"]["headers"]).status_code == 404
    body = {
        "organization_id": world["b"]["organization"]["id"],
        "name": "M",
        "service_ids": [world["service_b"]["id"]],
    }
    assert client.post("/api/v1/personnel", json=body, headers=world["a"]["headers"]).status_code == 404


def test_list_scope_comes_from_the_token_not_the_query(client, world):
    a_id, b_id = world["a"]["organization"]["id"], world["b"]["organization"]["id"]
    for path in ("services", "personnel"):
        # Anonymous storefront can pick an organization...
        anon = client.get(f"/api/v1/{path}", params={"organization_id": b_id}).json()["items"]
        assert anon and all(i["organization_id"] == b_id for i in anon)
        # ...a signed-in tenant user is pinned to their own.
        mine = client.get(
            f"/api/v1/{path}", params={"organization_id": b_id}, headers=world["a"]["headers"]
        ).json()["items"]
        assert mine and all(i["organization_id"] == a_id for i in mine)


def test_organizations_list_only_returns_own(client, world):
    resp = client.get("/api/v1/organizations", headers=world["a"]["headers"])
    assert [o["id"] for o in resp.json()["items"]] == [world["a"]["organization"]["id"]]
    assert client.get("/api/v1/organizations", headers=world["customer_user"]["headers"]).status_code == 403


def test_tenant_data_endpoints_ignore_organization_query(client, world, run_worker):
    # notifications/audit/integrations take no organization_id: B's admin sees B only.
    book(client, world, world["a"]["headers"])
    run_worker()  # events reach audit / notifications via the outbox relay
    for path in ("notifications", "audit"):
        a_items = client.get(f"/api/v1/{path}", headers=world["a"]["headers"]).json()["items"]
        b_items = client.get(
            f"/api/v1/{path}",
            params={"organization_id": world["a"]["organization"]["id"]},
            headers=world["b"]["headers"],
        ).json()["items"]
        assert a_items
        # B only ever sees its own records (e.g. its welcome e-mail), never A's.
        assert all(i["organization_id"] == world["b"]["organization"]["id"] for i in b_items)


# -------------------------------------------------------------------- bookings
def test_admin_books_for_org_clients_only(client, world):
    assert book(client, world, world["a"]["headers"]).status_code == 201
    # A client of tenant A is unknown to tenant B.
    resp = book(
        client, world, world["b"]["headers"], service=world["service_b"], personnel=world["master_b"]
    )
    assert resp.status_code == 404


def test_admin_cannot_book_foreign_service(client, world):
    assert book(client, world, world["b"]["headers"], service=world["service"]).status_code == 404


def test_staff_may_book_for_org_clients(client, world):
    assert book(client, world, world["staff"]["headers"]).status_code == 201


def test_customer_books_only_for_self_and_joins_client_base(client, world):
    cu = world["customer_user"]
    customer_id = cu["user"]["customer_id"]
    org_id = world["a"]["organization"]["id"]

    assert book(client, world, cu["headers"]).status_code == 403  # someone else's client id
    resp = book(client, world, cu["headers"], customer_id=customer_id)
    assert resp.status_code == 201, resp.text

    clients = client.get("/api/v1/customers", headers=world["a"]["headers"]).json()["items"]
    assert customer_id in {c["id"] for c in clients}
    assert client.get(f"/api/v1/organizations/{org_id}").status_code == 200


def make_booking(client, world, hour=10, personnel=None):
    service = world["other_service"] if personnel is not None and personnel["id"] == world["other_master"]["id"] else None
    resp = book(client, world, world["a"]["headers"], hour=hour, personnel=personnel, service=service)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_booking_visibility_per_role(client, world):
    cu = world["customer_user"]
    own = make_booking(client, world, 10)  # master (staff's), client record (not cu)
    others_master = make_booking(client, world, 11, personnel=world["other_master"])
    customers_own = book(
        client, world, cu["headers"], customer_id=cu["user"]["customer_id"], hour=12
    ).json()

    def ids(headers):
        return {b["id"] for b in client.get("/api/v1/bookings", headers=headers).json()["items"]}

    assert ids(world["a"]["headers"]) == {own["id"], others_master["id"], customers_own["id"]}
    assert ids(world["staff"]["headers"]) == {own["id"], customers_own["id"]}
    assert ids(cu["headers"]) == {customers_own["id"]}
    assert ids(world["b"]["headers"]) == set()


def test_foreign_bookings_are_404_not_403(client, world):
    cu = world["customer_user"]
    booking = make_booking(client, world, 10)
    other_master_booking = make_booking(client, world, 11, personnel=world["other_master"])
    url = f"/api/v1/bookings/{booking['id']}"

    assert client.get(url, headers=world["a"]["headers"]).status_code == 200
    assert client.get(url, headers=world["staff"]["headers"]).status_code == 200
    assert client.get(url, headers=world["b"]["headers"]).status_code == 404
    assert client.get(url, headers=cu["headers"]).status_code == 404
    # staff sees only their own master's bookings
    other_url = f"/api/v1/bookings/{other_master_booking['id']}"
    assert client.get(other_url, headers=world["staff"]["headers"]).status_code == 404

    for action in ("status/cancelled", "reschedule?start=" + at(14).replace("+", "%2B")):
        resp = client.post(f"{url}/{action}", headers=world["b"]["headers"])
        assert resp.status_code == 404


def test_transition_rules_per_role(client, world, start_booking_now):
    cu = world["customer_user"]
    own = book(client, world, cu["headers"], customer_id=cu["user"]["customer_id"], hour=10).json()
    url = f"/api/v1/bookings/{own['id']}/status"

    # customer: only cancel
    assert client.post(f"{url}/confirmed", headers=cu["headers"]).status_code == 403
    assert client.post(f"{url}/completed", headers=cu["headers"]).status_code == 403
    # staff: only complete
    assert client.post(f"{url}/confirmed", headers=world["staff"]["headers"]).status_code == 403
    assert client.post(f"{url}/cancelled", headers=world["staff"]["headers"]).status_code == 403
    # No card yet: the admin cannot confirm. After the card is saved, confirm charges once.
    assert client.post(f"{url}/confirmed", headers=world["a"]["headers"]).status_code == 409
    confirm_saved_card(client, own["id"], headers=world["a"]["headers"])
    start_booking_now(own["id"])
    assert client.post(f"{url}/completed", headers=world["staff"]["headers"]).status_code == 200

    second = book(client, world, cu["headers"], customer_id=cu["user"]["customer_id"], hour=12).json()
    resp = client.post(f"/api/v1/bookings/{second['id']}/status/cancelled", headers=cu["headers"])
    assert resp.status_code == 200


def test_reschedule_rules_per_role(client, world):
    cu = world["customer_user"]
    own = book(client, world, cu["headers"], customer_id=cu["user"]["customer_id"], hour=10).json()
    url = f"/api/v1/bookings/{own['id']}/reschedule"
    assert client.post(url, params={"start": at(14)}, headers=world["staff"]["headers"]).status_code == 403
    assert client.post(url, params={"start": at(14)}, headers=cu["headers"]).status_code == 200
    assert client.post(url, params={"start": at(15)}, headers=world["a"]["headers"]).status_code == 200


# ------------------------------------------------------------------- customers
def test_customers_are_scoped_to_the_organization(client, world, make_customer):
    mine = world["client"]
    theirs = make_customer(world["b"])

    listed = {c["id"] for c in client.get("/api/v1/customers", headers=world["a"]["headers"]).json()["items"]}
    assert listed == {mine["id"]}
    assert client.get(f"/api/v1/customers/{theirs['id']}", headers=world["a"]["headers"]).status_code == 404
    assert client.get(f"/api/v1/customers/{mine['id']}", headers=world["a"]["headers"]).status_code == 200
    assert client.get(f"/api/v1/customers/{mine['id']}", headers=world["staff"]["headers"]).status_code == 200
    assert client.get("/api/v1/customers", headers=world["customer_user"]["headers"]).status_code == 403
    assert client.post(
        "/api/v1/customers",
        json={"first_name": "a", "last_name": "b", "phone": "+380501234567"},
        headers=world["customer_user"]["headers"],
    ).status_code == 403
