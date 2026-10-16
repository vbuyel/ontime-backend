"""Phase 1: JWT, refresh-token rotation, registration/onboarding and password rules."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fakes import BUSINESS_DETAILS

from core.config import settings
from services.auth.security import create_access_token, create_refresh_token

PASSWORD = "CorrectHorse123!"

ME = "/api/v1/auth/me"
REFRESH = "/api/v1/auth/refresh"
LOGIN = "/api/v1/auth/login"
SESSION = "/api/v1/auth/sessions/current"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def refresh(client, token: str):
    return client.post(REFRESH, json={"refresh_token": token})


# ------------------------------------------------------------------ 1.1 JWT
def test_me_with_valid_access_token(client, make_tenant):
    tenant = make_tenant()
    resp = client.get(ME, headers=tenant["headers"])
    assert resp.status_code == 200
    body = resp.json()
    assert body["role"] == "admin"
    assert body["organization_id"] == tenant["organization"]["id"]
    assert body["customer_id"] is None and body["personnel_id"] is None


def test_refresh_token_is_rejected_as_access_token(client, make_tenant):
    tokens = make_tenant()["tokens"]
    resp = client.get(ME, headers=bearer(tokens["refresh_token"]))
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"


def test_access_token_is_rejected_as_refresh_token(client, make_tenant):
    tokens = make_tenant()["tokens"]
    assert refresh(client, tokens["access_token"]).status_code == 401


def test_deactivated_user_with_valid_token_gets_401(client, make_tenant):
    from sqlalchemy import text

    from database import engine

    tenant = make_tenant()
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET is_active = false"))
    assert client.get(ME, headers=tenant["headers"]).status_code == 401


@pytest.mark.parametrize("token", ["garbage", "a.b.c", ""])
def test_garbage_token_gets_401(client, token):
    assert client.get(ME, headers=bearer(token)).status_code == 401


def test_token_with_invalid_sub_gets_401(client):
    for sub in ("not-a-uuid", "12345"):
        token = create_access_token({"sub": sub})
        assert client.get(ME, headers=bearer(token)).status_code == 401


def test_token_for_unknown_user_gets_401(client):
    token = create_access_token({"sub": "00000000-0000-0000-0000-000000000000"})
    assert client.get(ME, headers=bearer(token)).status_code == 401


def test_expired_and_tampered_tokens_get_401(client, make_tenant):
    tenant = make_tenant()
    user_id = tenant["user"]["id"]
    expired = jwt.encode(
        {"sub": user_id, "type": "access", "exp": datetime.now(UTC) - timedelta(minutes=1)},
        settings.secret_key,
        algorithm=settings.jwt_algorithm,
    )
    assert client.get(ME, headers=bearer(expired)).status_code == 401

    forged = jwt.encode(
        {"sub": user_id, "type": "access", "exp": datetime.now(UTC) + timedelta(minutes=5)},
        "another-secret-key-that-is-long-enough-for-hs256",
        algorithm=settings.jwt_algorithm,
    )
    assert client.get(ME, headers=bearer(forged)).status_code == 401


def test_token_without_type_gets_401(client, make_tenant):
    user_id = make_tenant()["user"]["id"]
    token = jwt.encode(
        {"sub": user_id, "exp": datetime.now(UTC) + timedelta(minutes=5)},
        settings.secret_key,
        algorithm=settings.jwt_algorithm,
    )
    assert client.get(ME, headers=bearer(token)).status_code == 401


def test_missing_token_gets_401(client):
    resp = client.get(ME)
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"


# ------------------------------------------------------- 1.2 refresh / logout
def test_refresh_rotates_only_the_used_token(client, make_tenant):
    tenant = make_tenant()
    other_device = client.post(
        LOGIN, json={"email": tenant["email"], "password": tenant["password"]}
    ).json()

    first = refresh(client, tenant["tokens"]["refresh_token"])
    assert first.status_code == 200
    assert first.json()["refresh_token"] != tenant["tokens"]["refresh_token"]

    # The second device's session is untouched.
    assert refresh(client, other_device["refresh_token"]).status_code == 200
    # And the freshly issued token works.
    assert refresh(client, first.json()["refresh_token"]).status_code == 200


def test_refresh_token_reuse_revokes_all_sessions(client, make_tenant):
    tenant = make_tenant()
    old = tenant["tokens"]["refresh_token"]
    rotated = refresh(client, old).json()
    other_device = client.post(
        LOGIN, json={"email": tenant["email"], "password": tenant["password"]}
    ).json()

    assert refresh(client, old).status_code == 401  # replay of a used token

    # Theft response: every session of the user is gone, including the new ones.
    assert refresh(client, rotated["refresh_token"]).status_code == 401
    assert refresh(client, other_device["refresh_token"]).status_code == 401


def test_logout_revokes_refresh_token(client, make_tenant):
    tokens = make_tenant()["tokens"]
    resp = client.request("DELETE", SESSION, json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 204
    assert refresh(client, tokens["refresh_token"]).status_code == 401
    # Idempotent.
    resp = client.request("DELETE", SESSION, json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 204


def test_logout_keeps_other_sessions(client, make_tenant):
    tenant = make_tenant()
    other = client.post(
        LOGIN, json={"email": tenant["email"], "password": tenant["password"]}
    ).json()
    client.request("DELETE", SESSION, json={"refresh_token": tenant["tokens"]["refresh_token"]})
    assert refresh(client, other["refresh_token"]).status_code == 200


def test_revoke_all_sessions(client, make_tenant):
    tenant = make_tenant()
    other = client.post(
        LOGIN, json={"email": tenant["email"], "password": tenant["password"]}
    ).json()
    assert client.post("/api/v1/auth/sessions/revoke-all").status_code == 401
    resp = client.post("/api/v1/auth/sessions/revoke-all", headers=tenant["headers"])
    assert resp.status_code == 204
    assert refresh(client, tenant["tokens"]["refresh_token"]).status_code == 401
    assert refresh(client, other["refresh_token"]).status_code == 401


def test_refresh_token_for_deactivated_user_is_rejected(client, make_tenant):
    from sqlalchemy import text

    from database import engine

    tokens = make_tenant()["tokens"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET is_active = false"))
    assert refresh(client, tokens["refresh_token"]).status_code == 401


def test_expired_refresh_token_is_rejected(client, make_tenant):
    user_id = make_tenant()["user"]["id"]
    token = create_refresh_token({"sub": user_id}, expires_days=-1)
    assert refresh(client, token).status_code == 401


# --------------------------------------------- 1.5 registration / onboarding
def test_business_registration_creates_org_and_admin_atomically(client):
    resp = client.post(
        "/api/v1/auth/register/business",
        json={
            **BUSINESS_DETAILS,
            "organization_name": "Salon",
            "timezone": "Europe/Kyiv",
            "email": "owner@example.com",
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 201, resp.text
    user = resp.json()
    assert user["role"] == "admin" and user["organization_id"]
    org = client.get(f"/api/v1/organizations/{user['organization_id']}").json()
    assert org["name"] == "Salon" and org["timezone"] == "Europe/Kyiv"
    assert org["address"]["city"] == BUSINESS_DETAILS["address"]["city"]
    assert "hashed_password" not in user


def test_business_registration_saves_address(client):
    resp = client.post(
        "/api/v1/auth/register/business",
        json={
            **BUSINESS_DETAILS,
            "organization_name": "Salon Address",
            "timezone": "Europe/Minsk",
            "email": "address-owner@example.com",
            "password": PASSWORD,
            "address": {
                "country": "by",
                "city": "Минск",
                "street": "ул. Немига",
                "building": "5",
                "postal_code": "220004",
            },
        },
    )
    assert resp.status_code == 201, resp.text
    org_id = resp.json()["organization_id"]
    address = client.get(f"/api/v1/organizations/{org_id}").json()["address"]
    assert address["country"] == "BY"
    assert address["region"] is None and address["apartment"] is None
    assert address["formatted"] == "ул. Немига, 5, Минск, 220004"


def test_business_registration_rejects_invalid_address_country(client):
    resp = client.post(
        "/api/v1/auth/register/business",
        json={
            **BUSINESS_DETAILS,
            "organization_name": "Salon",
            "timezone": "Europe/Minsk",
            "email": "bad-address@example.com",
            "password": PASSWORD,
            "address": {"country": "Belarus"},
        },
    )
    assert resp.status_code == 422


def test_failed_business_registration_leaves_no_organization(client, make_tenant):
    from sqlalchemy import text

    from database import engine

    make_tenant(email="dup@example.com")
    with engine.begin() as conn:
        before = conn.execute(text("SELECT count(*) FROM organizations")).scalar()
    resp = client.post(
        "/api/v1/auth/register/business",
        json={
            **BUSINESS_DETAILS,
            "organization_name": "Second",
            "email": "dup@example.com",
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 409
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM organizations")).scalar() == before


def test_business_registration_rejects_unknown_timezone(client):
    resp = client.post(
        "/api/v1/auth/register/business",
        json={
            **BUSINESS_DETAILS,
            "organization_name": "Salon",
            "timezone": "Mars/Olympus",
            "email": "owner@example.com",
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 422


def test_role_and_organization_cannot_be_injected_into_registration(
    client, make_tenant, make_customer_user
):
    victim = make_tenant()
    resp = client.post(
        "/api/v1/auth/register/business",
        json={
            **BUSINESS_DETAILS,
            "organization_name": "Mine",
            "email": "attacker@example.com",
            "password": PASSWORD,
            "role": "admin",
            "organization_id": victim["organization"]["id"],
        },
    )
    assert resp.status_code == 201  # unknown fields are ignored...
    assert resp.json()["organization_id"] != victim["organization"]["id"]  # ...not honoured

    resp = client.post(
        "/api/v1/auth/register/customer",
        json={
            "first_name": "A",
            "last_name": "B",
            "phone": "+380509999999",
            "email": "attacker2@example.com",
            "password": PASSWORD,
            "role": "admin",
            "organization_id": victim["organization"]["id"],
        },
    )
    assert resp.status_code == 201
    assert resp.json()["role"] == "customer"
    assert resp.json()["organization_id"] is None

    # The legacy open endpoint is gone.
    assert client.post("/api/v1/auth/register", json={}).status_code in (404, 405)


def test_customer_registration_creates_profile_without_organization(client, make_customer_user):
    customer = make_customer_user()
    user = customer["user"]
    assert user["role"] == "customer"
    assert user["organization_id"] is None
    assert user["customer_id"]
    me = client.get(ME, headers=customer["headers"]).json()
    assert me["customer_id"] == user["customer_id"]


def test_customer_registration_rejects_taken_phone_and_email(client, make_customer_user):
    first = make_customer_user(phone="+380501112233")
    assert first["user"]["customer_id"]
    resp = client.post(
        "/api/v1/auth/register/customer",
        json={
            "first_name": "X",
            "last_name": "Y",
            "phone": "380501112233",  # same number, different formatting
            "email": "other@example.com",
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 409

    resp = client.post(
        "/api/v1/auth/register/customer",
        json={
            "first_name": "X",
            "last_name": "Y",
            "phone": "+380507776655",
            "email": first["email"],
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 409


def test_invited_master_joins_the_inviting_organization(
    client, make_tenant, make_service, make_personnel, make_staff
):
    tenant = make_tenant()
    service = make_service(tenant)
    master = make_personnel(tenant, [service["id"]])
    staff = make_staff(tenant, master)

    me = client.get(ME, headers=staff["headers"]).json()
    assert me["role"] == "staff"
    assert me["organization_id"] == tenant["organization"]["id"]
    assert me["personnel_id"] == master["id"]


def test_invitation_is_single_use_and_admin_only(
    client, email_sender, make_tenant, make_service, make_personnel, make_staff
):
    tenant = make_tenant()
    service = make_service(tenant)
    master = make_personnel(tenant, [service["id"]])
    staff = make_staff(tenant, master)

    org_id = tenant["organization"]["id"]
    url = f"/api/v1/organizations/{org_id}/invitations"
    body = {"email": "new@example.com", "personnel_id": master["id"]}

    assert client.post(url, json=body).status_code == 401
    assert client.post(url, json=body, headers=staff["headers"]).status_code == 403

    # Re-using the accepted invitation token fails.
    invite_mail = next(m for m in email_sender.sent_messages if "accept-invitation" in m.html_body)
    token = invite_mail.html_body.split("token=")[1].split('"')[0]
    resp = client.post(
        "/api/v1/auth/accept-invitation", json={"token": token, "password": PASSWORD}
    )
    assert resp.status_code == 422


def test_cannot_invite_into_or_for_another_organization(
    client, make_tenant, make_service, make_personnel
):
    a, b = make_tenant(), make_tenant()
    service_b = make_service(b)
    master_b = make_personnel(b, [service_b["id"]])

    # A's admin can't use B's organization id...
    resp = client.post(
        f"/api/v1/organizations/{b['organization']['id']}/invitations",
        json={"email": "x@example.com", "personnel_id": master_b["id"]},
        headers=a["headers"],
    )
    assert resp.status_code == 404
    # ...nor attach B's master to A.
    resp = client.post(
        f"/api/v1/organizations/{a['organization']['id']}/invitations",
        json={"email": "x@example.com", "personnel_id": master_b["id"]},
        headers=a["headers"],
    )
    assert resp.status_code == 404


def test_invalid_invitation_token_is_rejected(client):
    resp = client.post(
        "/api/v1/auth/accept-invitation", json={"token": "nope", "password": PASSWORD}
    )
    assert resp.status_code == 422


def test_expired_invitation_is_rejected(
    client, email_sender, make_tenant, make_service, make_personnel
):
    from sqlalchemy import text

    from database import engine

    tenant = make_tenant()
    master = make_personnel(tenant, [make_service(tenant)["id"]])
    org_id = tenant["organization"]["id"]
    client.post(
        f"/api/v1/organizations/{org_id}/invitations",
        json={"email": "late@example.com", "personnel_id": master["id"]},
        headers=tenant["headers"],
    )
    with engine.begin() as conn:
        conn.execute(text("UPDATE invitations SET expires_at = now() - interval '1 hour'"))
    token = email_sender.sent_messages[-1].html_body.split("token=")[1].split('"')[0]
    resp = client.post(
        "/api/v1/auth/accept-invitation", json={"token": token, "password": PASSWORD}
    )
    assert resp.status_code == 422


# --------------------------------------------------------------- 1.7 passwords
def register_business(client, email: str, password: str):
    return client.post(
        "/api/v1/auth/register/business",
        json={**BUSINESS_DETAILS, "organization_name": "Org", "email": email, "password": password},
    )


def test_overlong_password_is_422_not_500(client):
    assert register_business(client, "long@example.com", "a1" * 50).status_code == 422
    # Multi-byte: 40 chars but > 72 bytes.
    assert register_business(client, "bytes@example.com", "я" * 40).status_code == 422


def test_login_with_overlong_password_is_not_500(client, make_tenant):
    tenant = make_tenant()
    resp = client.post(LOGIN, json={"email": tenant["email"], "password": "x" * 200})
    assert resp.status_code in (401, 422)


@pytest.mark.parametrize(
    "password",
    ["short", "123456789", "12345678901", "password123", "qwertyuiop", "aaaaaaaaaaaa", "abcdefghijkl"],
)
def test_weak_passwords_are_rejected(client, password):
    assert register_business(client, "weak@example.com", password).status_code == 422


def test_password_has_no_composition_rules(client):
    assert register_business(client, "ok@example.com", "correct horse battery").status_code == 201


def test_reset_password_applies_the_same_policy(client, make_tenant):
    resp = client.post("/api/v1/auth/reset-password", json={"token": "x", "new_password": "12345678901"})
    assert resp.status_code == 422


def test_email_is_case_insensitive(client, make_tenant):
    make_tenant(email="User@Mail.com")
    resp = register_business(client, "user@mail.com", PASSWORD)
    assert resp.status_code == 409
    login = client.post(LOGIN, json={"email": "USER@MAIL.COM", "password": PASSWORD})
    assert login.status_code == 200
    assert client.get(ME, headers=bearer(login.json()["access_token"])).json()["email"] == "user@mail.com"


def test_invalid_email_is_422(client):
    assert register_business(client, "not-an-email", PASSWORD).status_code == 422


# ------------------------------------------------------------- password reset
def test_password_reset_flow_revokes_sessions(client, email_sender, make_tenant):
    tenant = make_tenant()
    assert client.post("/api/v1/auth/forgot-password", json={"email": tenant["email"]}).status_code == 202
    link = email_sender.sent_messages[-1].html_body
    token = link.split("token=")[1].split('"')[0]

    new_password = "A brand new passphrase"
    resp = client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": new_password})
    assert resp.status_code == 200

    assert client.post(LOGIN, json={"email": tenant["email"], "password": tenant["password"]}).status_code == 422
    assert client.post(LOGIN, json={"email": tenant["email"], "password": new_password}).status_code == 200
    assert refresh(client, tenant["tokens"]["refresh_token"]).status_code == 401
    # The old access token dies with the old password (no 30-minute tail).
    assert client.get(ME, headers=tenant["headers"]).status_code == 401
    # Single use.
    assert client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": new_password}).status_code == 422


def test_forgot_password_does_not_reveal_unknown_emails(client, email_sender):
    resp = client.post("/api/v1/auth/forgot-password", json={"email": "ghost@example.com"})
    assert resp.status_code == 202
    assert email_sender.sent_messages == []


def test_password_change_invalidates_existing_access_tokens(client, make_tenant):
    tenant = make_tenant()
    resp = client.patch(
        ME,
        json={"current_password": tenant["password"], "new_password": "A brand new passphrase"},
        headers=tenant["headers"],
    )
    assert resp.status_code == 200
    assert client.get(ME, headers=tenant["headers"]).status_code == 401




@pytest.mark.parametrize(
    "change",
    [
        {"legal_form": None},
        {"legal_form": "llc"},
        {"unp": None},
        {"unp": "12345678"},
        {"unp": "12345678a"},
        {"legal_address": None},
        {"legal_address": {"country": "BY", "city": "Минск"}},
        {"registration_date": None},
        {"registration_date": "2999-01-01"},
        {"address": None},
        {"address": {"country": "BY", "street": "ул. Немига", "building": "5"}},
    ],
)
def test_business_registration_requires_legal_details(client, change):
    payload = {
        **BUSINESS_DETAILS,
        "organization_name": "Salon",
        "email": "legal@example.com",
        "password": PASSWORD,
    }
    for key, value in change.items():
        if value is None:
            payload.pop(key)
        else:
            payload[key] = value
    resp = client.post("/api/v1/auth/register/business", json=payload)
    assert resp.status_code == 422, resp.text


def test_individual_registration_needs_no_legal_address(client):
    payload = {
        **BUSINESS_DETAILS,
        "legal_form": "individual",
        "organization_name": "Solo",
        "email": "solo@example.com",
        "password": PASSWORD,
    }
    payload.pop("legal_address")
    assert client.post("/api/v1/auth/register/business", json=payload).status_code == 201


def test_legal_entity_registration_stores_legal_address(client):
    resp = client.post(
        "/api/v1/auth/register/business",
        json={
            **BUSINESS_DETAILS,
            "organization_name": "Legal Entity",
            "email": "entity@example.com",
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 201, resp.text
    org = client.get(f"/api/v1/organizations/{resp.json()['organization_id']}").json()
    assert org["legal_form"] == "legal_entity"
    assert org["legal_address"]["street"] == "пр. Независимости"


def test_business_registration_stores_legal_details(client):
    resp = client.post(
        "/api/v1/auth/register/business",
        json={
            **BUSINESS_DETAILS,
            "legal_form": "individual",
            "unp": " 191234567 ",
            "organization_name": "Legal Salon",
            "email": "legal-owner@example.com",
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 201, resp.text
    org = client.get(f"/api/v1/organizations/{resp.json()['organization_id']}").json()
    assert org["legal_form"] == "individual"
    assert org["unp"] == "191234567"
    assert org["registration_date"] == BUSINESS_DETAILS["registration_date"]
    assert org["legal_address"] is None  # an individual entrepreneur has no legal address
    assert org["address"]["street"] == "ул. Немига"
