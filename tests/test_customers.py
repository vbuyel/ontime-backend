"""Phase 1.3 / 1.4: user links, per-organization client base, phone normalisation."""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from services.customers.phone import normalize_phone


@pytest.mark.parametrize(
    "raw",
    ["+380 50 123 45 67", "380501234567", "+38(050)123-45-67", "00380501234567", " +380501234567 "],
)
def test_normalize_phone_to_e164(raw):
    assert normalize_phone(raw) == "+380501234567"


@pytest.mark.parametrize("raw", ["", "abc", "+1", "12"])
def test_normalize_phone_rejects_garbage(raw):
    with pytest.raises(ValueError):
        normalize_phone(raw)


def test_different_phone_formats_are_one_customer(client, make_tenant):
    tenant = make_tenant()
    body = {"first_name": "Ann", "last_name": "Lee"}
    first = client.post(
        "/api/v1/customers", json={**body, "phone": "+380 50 123 45 67"}, headers=tenant["headers"]
    )
    assert first.status_code == 201
    assert first.json()["phone"] == "+380501234567"

    again = client.post(
        "/api/v1/customers", json={**body, "phone": "380501234567"}, headers=tenant["headers"]
    )
    assert again.status_code == 409
    listed = client.get("/api/v1/customers", headers=tenant["headers"]).json()["items"]
    assert len(listed) == 1


def test_invalid_phone_is_422(client, make_tenant):
    resp = client.post(
        "/api/v1/customers",
        json={"first_name": "A", "last_name": "B", "phone": "not a phone"},
        headers=make_tenant()["headers"],
    )
    assert resp.status_code == 422


def test_two_businesses_can_share_one_person(client, make_tenant):
    a, b = make_tenant(), make_tenant()
    payload = {"first_name": "Ann", "last_name": "Lee", "phone": "+380501234567"}
    first = client.post("/api/v1/customers", json=payload, headers=a["headers"])
    second = client.post("/api/v1/customers", json=payload, headers=b["headers"])
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]  # one global profile, two client bases


def test_admin_of_a_does_not_see_clients_of_b(client, make_tenant, make_customer):
    a, b = make_tenant(), make_tenant()
    make_customer(a)
    theirs = make_customer(b)
    items = client.get("/api/v1/customers", headers=a["headers"]).json()["items"]
    assert len(items) == 1
    assert theirs["id"] not in {c["id"] for c in items}
    assert client.get(f"/api/v1/customers/{theirs['id']}", headers=a["headers"]).status_code == 404


def test_customer_list_is_paginated(client, make_tenant, make_customer):
    tenant = make_tenant()
    for _ in range(3):
        make_customer(tenant)
    page1 = client.get("/api/v1/customers", params={"limit": 2}, headers=tenant["headers"]).json()
    assert len(page1["items"]) == 2 and page1["next_cursor"]
    page2 = client.get(
        "/api/v1/customers",
        params={"limit": 2, "cursor": page1["next_cursor"]},
        headers=tenant["headers"],
    ).json()
    assert len(page2["items"]) == 1


# ------------------------------------------------------------ DB invariants
def _insert_user(conn, **cols):
    base = {"id": "00000000-0000-0000-0000-0000000000aa", "email": "x@example.com", "pw": "h"}
    base.update(cols)
    conn.execute(
        text(
            "INSERT INTO users (id, organization_id, customer_id, personnel_id, email, "
            "hashed_password, role) VALUES (:id, :org, :cust, :pers, :email, :pw, :role)"
        ),
        {"org": None, "cust": None, "pers": None, "role": "admin", **base},
    )


@pytest.mark.parametrize("role", ["admin", "staff"])
def test_non_customers_require_an_organization(role):
    from database import engine

    with pytest.raises(IntegrityError), engine.begin() as conn:
        _insert_user(conn, role=role)


def test_customer_user_requires_a_profile():
    from database import engine

    with pytest.raises(IntegrityError), engine.begin() as conn:
        _insert_user(conn, role="customer")


def test_staff_user_requires_personnel(make_tenant):
    from database import engine

    tenant = make_tenant()
    with pytest.raises(IntegrityError), engine.begin() as conn:
        _insert_user(conn, role="staff", org=tenant["organization"]["id"])


def test_one_account_per_master_and_per_customer(
    client, make_tenant, make_service, make_personnel, make_staff, make_customer_user
):
    from database import engine

    tenant = make_tenant()
    master = make_personnel(tenant, [make_service(tenant)["id"]])
    make_staff(tenant, master)
    with pytest.raises(IntegrityError), engine.begin() as conn:
        _insert_user(
            conn, id="00000000-0000-0000-0000-0000000000bb", email="dup@example.com",
            role="staff", org=tenant["organization"]["id"], pers=master["id"],
        )

    customer = make_customer_user()
    with pytest.raises(IntegrityError), engine.begin() as conn:
        _insert_user(
            conn, id="00000000-0000-0000-0000-0000000000cc", email="dup2@example.com",
            role="customer", cust=customer["user"]["customer_id"],
        )


def test_audit_log_actor_fk_is_restored(make_tenant):
    from database import engine

    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO audit_log (id, actor_user_id, event, data, occurred_at) "
                "VALUES (gen_random_uuid(), gen_random_uuid(), 'e', '{}', now())"
            )
        )


def test_dead_tables_are_gone():
    from database import engine

    with engine.begin() as conn:
        tables = {
            r[0]
            for r in conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        }
    assert not tables & {"sessions", "sms_challenges", "sms_outbox"}
    assert {"organization_customers", "invitations"} <= tables


def test_orm_models_match_the_migrated_schema():
    """`alembic check`: autogenerate finds no differences."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from database import Base, engine

    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == []
