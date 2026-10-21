import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.adapters.fernet_vault import FernetVault
from app.api.deps import get_connectors
from app.domain.entities import Credential, Organization, User
from app.domain.errors import Conflict
from app.domain.services.credentials import CredentialService
from app.main import app
from tests.fakes import SIGNUP, FakeConnector

TOKEN = "123456:secret-bot-token"


def test_vault_round_trip() -> None:
    vault = FernetVault(Fernet.generate_key().decode())
    blob = vault.seal({"user_token": "u-1", "company_id": "4564"})
    assert vault.open(blob) == {"user_token": "u-1", "company_id": "4564"}
    assert b"u-1" not in blob
    with pytest.raises(InvalidToken):
        FernetVault(Fernet.generate_key().decode()).open(blob)


def test_owner_connects_tests_and_deletes_a_bot(client: TestClient, session: Session) -> None:
    bot = FakeConnector("123456")
    app.dependency_overrides[get_connectors] = lambda: {"telegram_bot": bot}
    client.post("/api/auth/signup", json=SIGNUP)

    assert client.put("/api/credentials/telegram_bot", json={"token": "nonsense"}).status_code == 422
    saved = client.put("/api/credentials/telegram_bot", json={"token": TOKEN})
    assert saved.status_code == 200
    assert TOKEN not in saved.text
    assert [c["kind"] for c in client.get("/api/credentials").json()] == ["telegram_bot"]
    assert TOKEN.encode() not in session.query(Credential).one().secret

    assert client.post("/api/credentials/telegram_bot/test").status_code == 204
    assert bot.tested == [{"token": TOKEN}]

    assert client.delete("/api/credentials/telegram_bot").status_code == 204
    assert client.get("/api/credentials").json() == []
    assert client.post("/api/credentials/telegram_bot/test").json() == {"detail": "Подключение не найдено"}


def test_one_account_belongs_to_one_organization(session: Session, org: Organization) -> None:
    other = Organization(
        owner=User(email="other@ontime.by", password_hash="x", first_name="В", last_name="Г"),
        name="Другой",
        slug="other",
        unp="190000002",
    )
    session.add(other)
    session.flush()
    credentials = CredentialService(session, FernetVault(Fernet.generate_key().decode()), {"smtp": FakeConnector()})
    credentials.save(org, "smtp", {"password": "a"})
    credentials.save(org, "smtp", {"password": "a2"})  # reconnecting replaces the secret
    assert credentials.secret(org.id, "smtp") == {"password": "a2"}
    with pytest.raises(Conflict):
        credentials.save(other, "smtp", {"password": "b"})
