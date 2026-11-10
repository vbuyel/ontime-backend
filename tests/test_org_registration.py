import pytest
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.entities import Organization
from app.domain.errors import RegistryUnavailable
from tests.fakes import SALON, SIGNUP, FakeRegistry
from tests.test_auth import signup


def test_signup_persists_organization_contacts(session: Session) -> None:
    org_id = signup(session, FakeRegistry(), address="г. Минск, ул. Ленина, 1").organization.id
    session.expire_all()
    org = session.get(Organization, org_id)
    assert org.address == "г. Минск, ул. Ленина, 1"
    assert org.phone == SIGNUP["phone"]


def test_signup_keeps_manual_contacts_when_registry_is_down(session: Session) -> None:
    org = signup(session, FakeRegistry(RegistryUnavailable()), address="г. Гродно, ул. Советская, 1").organization
    session.refresh(org)
    assert org.unp_verified is False
    assert org.address == "г. Гродно, ул. Советская, 1"
    assert org.phone == SIGNUP["phone"]


def test_registry_lookup_returns_address_for_form_autofill(client: TestClient) -> None:
    response = client.get(f"/api/registry/unp/{SIGNUP['unp']}")
    assert response.status_code == 200
    assert response.json() == {"name": SALON.name, "address": SALON.address}


def test_signup_returns_trimmed_contacts_in_org_and_me(client: TestClient) -> None:
    response = client.post("/api/auth/signup", json=SIGNUP | {"address": "  г. Минск, ул. Ленина, 1  "})
    assert response.status_code == 204
    for path in ("/api/org", "/api/auth/me"):
        response = client.get(path)
        assert response.status_code == 200
        org = response.json()["organization"] if path.endswith("/me") else response.json()
        assert org["address"] == "г. Минск, ул. Ленина, 1"
        assert org["phone"] == SIGNUP["phone"]


@pytest.mark.parametrize("field", ["address", "phone"])
def test_signup_requires_organization_contacts(client: TestClient, field: str) -> None:
    body = {key: value for key, value in SIGNUP.items() if key != field}
    response = client.post("/api/auth/signup", json=body)
    assert response.status_code == 422
    assert any(error["loc"] == ["body", field] for error in response.json()["detail"])


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("address", ""),
        ("address", " \t\n"),
        ("address", None),
        ("phone", ""),
        ("phone", "375291234567"),
        ("phone", "+37529123456"),
        ("phone", "+3752912345678"),
        ("phone", "+37529abcdefg"),
        ("phone", "+375291234567\n"),
        ("phone", None),
    ],
)
def test_signup_rejects_invalid_contacts(client: TestClient, field: str, value: str | None) -> None:
    response = client.post("/api/auth/signup", json=SIGNUP | {field: value})
    assert response.status_code == 422
    assert any(error["loc"] == ["body", field] for error in response.json()["detail"])


def test_existing_organization_without_contacts_is_readable(owner: TestClient) -> None:
    response = owner.get("/api/org")
    assert response.status_code == 200
    assert response.json()["address"] is None
    assert response.json()["phone"] is None


@pytest.mark.parametrize(("field", "value"), [("phone", "invalid"), ("address", " \t\n")])
def test_database_rejects_invalid_organization_contacts(
    session: Session, org: Organization, field: str, value: str
) -> None:
    with pytest.raises(IntegrityError) as error, session.begin_nested():
        setattr(org, field, value)
        session.flush()
    assert isinstance(error.value.orig, CheckViolation)
