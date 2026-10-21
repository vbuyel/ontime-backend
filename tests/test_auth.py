import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.entities import Organization, User
from app.domain.errors import RegistryUnavailable, UnpNotFound
from app.domain.services.organizations import OrganizationService
from app.domain.services.workflows import WorkflowService
from tests.fakes import SIGNUP, FakeNotifier, FakeRegistry


def signup(session: Session, registry: FakeRegistry, **overrides: str) -> User:
    return OrganizationService(session, registry, WorkflowService(session)).signup(**SIGNUP | overrides)


def test_signup_with_found_unp_is_verified(session: Session) -> None:
    org = signup(session, FakeRegistry()).organization
    assert (org.unp_verified, org.slug) == (True, "salon-sharm")


def test_signup_with_unknown_unp_is_rejected(session: Session) -> None:
    with pytest.raises(UnpNotFound, match="УНП не найден в реестре"):
        signup(session, FakeRegistry(None))


def test_signup_with_registry_down_is_accepted_unverified(session: Session) -> None:
    assert signup(session, FakeRegistry(RegistryUnavailable())).organization.unp_verified is False


def test_slug_gets_a_unique_suffix(session: Session) -> None:
    signup(session, FakeRegistry())
    second = signup(session, FakeRegistry(), unp="190000002", email="b@example.by")
    assert second.organization.slug == "salon-sharm-2"


def test_retry_unverified_marks_found_orgs(session: Session) -> None:
    org = signup(session, FakeRegistry(RegistryUnavailable())).organization
    OrganizationService(session, FakeRegistry(RegistryUnavailable()), WorkflowService(session)).retry_unverified()
    assert org.unp_verified is False
    OrganizationService(session, FakeRegistry(), WorkflowService(session)).retry_unverified()
    assert session.get(Organization, org.id).unp_verified is True


def test_signup_login_logout(client: TestClient) -> None:
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    assert client.get("/api/auth/me").json()["organization"]["slug"] == "salon-sharm"

    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").json() == {"detail": "Требуется вход"}

    wrong = client.post("/api/auth/login", json={"email": SIGNUP["email"], "password": "не тот"})
    assert wrong.json() == {"detail": "Неверный email или пароль"}
    assert client.post("/api/auth/login", json={"email": SIGNUP["email"], "password": SIGNUP["password"]}).is_success
    assert client.get("/api/org").json()["unp_verified"] is True


def test_password_reset(client: TestClient, email: FakeNotifier) -> None:
    client.post("/api/auth/signup", json=SIGNUP)
    client.post("/api/auth/reset-request", json={"email": SIGNUP["email"]})
    token = email.sent[0][1].text.split("token=")[1].split()[0]

    assert client.post("/api/auth/reset", json={"token": token + "x", "password": "новый-пароль"}).status_code == 400
    assert client.post("/api/auth/reset", json={"token": token, "password": "новый-пароль"}).is_success
    assert client.post("/api/auth/login", json={"email": SIGNUP["email"], "password": "новый-пароль"}).is_success
