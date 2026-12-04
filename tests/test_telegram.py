import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import links, telegram_link, vault
from app.api.routers import telegram
from app.config import settings
from app.domain.entities import Client, Credential, Organization, User
from tests.conftest import Salon
from tests.fakes import SIGNUP

SHARED = "/api/telegram/42"
OWN = "/api/telegram/777"
SECRET = {"X-Telegram-Bot-Api-Secret-Token": "s3cret"}
OWN_SECRET = {"X-Telegram-Bot-Api-Secret-Token": "own-s3cret"}
OWNER_CHAT, CLIENT_CHAT, STRANGER_CHAT = 77, 55, 99
PHONE = "+375291234567"


@pytest.fixture(autouse=True)
def bot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "shared_bot_username", "ontime_bot")
    monkeypatch.setattr(settings, "telegram_webhook_secret", "s3cret")
    monkeypatch.setattr(telegram, "shared_bot_id", "42")


@pytest.fixture
def org(client: TestClient, session: Session) -> Organization:
    client.post("/api/auth/signup", json=SIGNUP)
    return session.scalars(select(User).filter_by(email=SIGNUP["email"])).one().organization


def other_org(session: Session, slug: str = "other") -> Organization:
    org = Organization(
        owner=User(email=f"{slug}@ontime.by", password_hash="x", first_name="В", last_name="Г"),
        name="Другой",
        slug=slug,
        unp="190000002",
    )
    session.add(org)
    session.flush()
    return org


def own_bot(session: Session, org: Organization, username: str | None = None) -> None:
    payload: dict[str, Any] = {"token": "777:x", "webhook_secret": "own-s3cret"}
    if username:
        payload["username"] = username
    secret = vault.seal(payload)
    session.add(Credential(organization_id=org.id, kind="telegram_bot", external_id="777", secret=secret))
    session.flush()


def post(client: TestClient, message: dict[str, Any], url: str = SHARED, headers: dict[str, str] = SECRET) -> Any:
    response = client.post(url, json={"update_id": 1, "message": message}, headers=headers)
    return response.json() if response.status_code == 200 else response.status_code


def start(client: TestClient, chat_id: int, link: str) -> Any:
    payload = link.removeprefix("https://t.me/ontime_bot?start=")
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", payload), "Telegram rejects other /start parameters"
    return post(client, {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": f"/start {payload}"})


def share(client: TestClient, url: str, headers: dict[str, str], user_id: int = CLIENT_CHAT) -> Any:
    contact = {"phone_number": PHONE.removeprefix("+"), "first_name": "Иван", "user_id": user_id}
    return post(client, {"chat": {"id": CLIENT_CHAT}, "from": {"id": CLIENT_CHAT}, "contact": contact}, url, headers)


def test_start_links_the_owner_and_the_client(client: TestClient, session: Session, org: Organization) -> None:
    reply = start(client, OWNER_CHAT, client.get("/api/integrations/telegram/link").json()["url"])
    assert reply == {
        "method": "sendMessage",
        "chat_id": OWNER_CHAT,
        "text": "Готово! Сюда будут приходить уведомления для владельца.",
    }
    customer = Client(organization_id=org.id, phone=PHONE, name="Иван")
    session.add(customer)
    session.flush()
    link = telegram_link("c", customer.id)
    assert link
    start(client, CLIENT_CHAT, link)
    assert (org.owner_telegram_chat_id, customer.telegram_chat_id) == (OWNER_CHAT, CLIENT_CHAT)

    # not the last character: its low bits are base64 padding, so some changes would decode to the same signature
    reply = start(client, STRANGER_CHAT, link[:-2] + ("B" if link[-2] == "A" else "A") + link[-1])
    assert reply["text"] == "Ссылка недействительна. Откройте её заново из OnTime."


def test_a_plain_start_asks_for_the_phone(client: TestClient, org: Organization) -> None:
    reply = post(client, {"chat": {"id": CLIENT_CHAT}, "from": {"id": CLIENT_CHAT}, "text": "/start"})
    assert reply["reply_markup"]["keyboard"] == [[{"text": "Поделиться номером", "request_contact": True}]]


def test_contact_share_on_the_own_bot_links_the_client_by_phone(
    client: TestClient, session: Session, org: Organization
) -> None:
    own_bot(session, org)
    other = other_org(session)
    session.add(Client(organization_id=other.id, phone=PHONE, name="Иван"))
    session.flush()

    assert share(client, OWN, OWN_SECRET, user_id=STRANGER_CHAT)["text"].startswith("Отправьте свой номер")
    assert session.scalars(select(Client).filter_by(organization_id=org.id)).all() == []

    linked_reply = share(client, OWN, OWN_SECRET)
    assert linked_reply["text"].startswith("Готово! Сюда будут приходить уведомления о ваших записях.")
    assert linked_reply["reply_markup"] == {
        "inline_keyboard": [[{"text": "Получать акции и новости", "callback_data": f"subscribe:{org.id}"}]]
    }
    linked = {c.organization_id: c.telegram_chat_id for c in session.scalars(select(Client).filter_by(phone=PHONE))}
    assert linked == {org.id: CLIENT_CHAT, other.id: None}  # the bot of one business never links another's client


def test_contact_share_on_the_shared_bot_links_known_clients(
    client: TestClient, session: Session, org: Organization
) -> None:
    assert share(client, SHARED, SECRET)["text"].startswith("Записей с этим номером пока нет")
    session.add(Client(organization_id=org.id, phone=PHONE, name="Иван"))
    session.flush()
    share(client, SHARED, SECRET)
    assert session.scalars(select(Client.telegram_chat_id).filter_by(phone=PHONE)).one() == CLIENT_CHAT


def test_unknown_bot_or_wrong_secret_is_refused(client: TestClient, session: Session, org: Organization) -> None:
    own_bot(session, org)
    assert post(client, {"chat": {"id": 1}, "text": "/start"}, "/api/telegram/123") == 404
    assert post(client, {"chat": {"id": 1}, "text": "/start"}, OWN, SECRET) == 401
    assert post(client, {"chat": {"id": 1}, "text": "/start"}, SHARED, {}) == 401


def test_subscribe_and_unsubscribe_buttons_and_email_link(
    client: TestClient, session: Session, org: Organization
) -> None:
    customer = Client(organization_id=org.id, phone=PHONE, name="Иван", telegram_chat_id=CLIENT_CHAT)
    session.add(customer)
    session.flush()
    query = {"id": "q0", "from": {"id": CLIENT_CHAT}, "data": f"subscribe:{org.id}"}
    answer = client.post(SHARED, json={"update_id": 1, "callback_query": query}, headers=SECRET).json()
    assert answer["text"] == "Готово! Будем присылать акции и новости"
    session.refresh(customer)
    assert customer.marketing_consent_at is not None

    query = {"id": "q1", "from": {"id": CLIENT_CHAT}, "data": f"unsubscribe:{org.id}"}
    answer = client.post(SHARED, json={"update_id": 2, "callback_query": query}, headers=SECRET).json()
    assert answer == {"method": "answerCallbackQuery", "callback_query_id": "q1", "text": "Вы отписались от рассылки"}
    session.refresh(customer)
    assert customer.unsubscribed_at is not None

    customer.unsubscribed_at = None
    session.flush()
    token = links.unsubscribe(customer).rsplit("/", 1)[1]
    assert client.get(f"/api/public/unsubscribe/{token}").json() == {"org_name": SIGNUP["org_name"]}
    session.refresh(customer)
    assert customer.unsubscribed_at is not None
    assert client.get(f"/api/public/unsubscribe/{token}x").json() == {"detail": "Ссылка недействительна"}


def test_owner_gets_client_telegram_link_status_and_unlinks(
    client: TestClient, session: Session, org: Organization
) -> None:
    customer = Client(organization_id=org.id, phone=PHONE, name="Иван")
    other = other_org(session)
    stranger = Client(organization_id=other.id, phone=PHONE, name="Чужой")
    session.add_all([customer, stranger])
    session.flush()

    assert client.get("/api/telegram/link").status_code == 400
    assert client.get(f"/api/telegram/link?client_id={stranger.id}").status_code == 404
    assert client.get(f"/api/clients/{stranger.id}/telegram").status_code == 404
    assert client.delete(f"/api/clients/{stranger.id}/telegram").status_code == 404

    link_resp = client.get(f"/api/telegram/link?client_id={customer.id}")
    assert link_resp.status_code == 200
    body = link_resp.json()
    assert body["telegram_linked"] is False
    assert body["url"].startswith("https://t.me/ontime_bot?start=c_")

    status_before = client.get(f"/api/clients/{customer.id}/telegram").json()
    assert status_before == {"client_id": customer.id, "telegram_linked": False, "url": body["url"]}

    start(client, CLIENT_CHAT, body["url"])
    session.refresh(customer)
    assert customer.telegram_chat_id == CLIENT_CHAT

    assert client.get(f"/api/telegram/link?client_id={customer.id}").json()["telegram_linked"] is True
    assert client.get(f"/api/clients/{customer.id}/telegram").json()["telegram_linked"] is True

    assert client.delete(f"/api/clients/{customer.id}/telegram").status_code == 204
    session.refresh(customer)
    assert customer.telegram_chat_id is None
    assert client.get(f"/api/clients/{customer.id}/telegram").json()["telegram_linked"] is False


def test_client_telegram_link_requires_auth_without_token_and_handles_missing_bot(
    client: TestClient, session: Session, org: Organization, monkeypatch: pytest.MonkeyPatch
) -> None:
    customer = Client(organization_id=org.id, phone=PHONE, name="Иван")
    session.add(customer)
    session.flush()

    monkeypatch.setattr(settings, "shared_bot_username", "")
    assert client.get(f"/api/telegram/link?client_id={customer.id}").json() == {"detail": "Telegram-бот не настроен"}
    assert client.get(f"/api/clients/{customer.id}/telegram").json() == {
        "client_id": customer.id,
        "telegram_linked": False,
        "url": None,
    }

    client.cookies.clear()
    assert client.get(f"/api/telegram/link?client_id={customer.id}").status_code == 401
    assert client.get(f"/api/clients/{customer.id}/telegram").status_code == 401
    assert client.delete(f"/api/clients/{customer.id}/telegram").status_code == 401


def test_own_bot_deep_link_and_cross_tenant_isolation(client: TestClient, session: Session, org: Organization) -> None:
    own_bot(session, org, username="salon_own_bot")
    other = other_org(session)
    customer = Client(organization_id=org.id, phone=PHONE, name="Иван", marketing_consent_at=datetime.now(UTC))
    stranger = Client(organization_id=other.id, phone=PHONE, name="Чужой")
    session.add_all([customer, stranger])
    session.flush()

    url = client.get(f"/api/telegram/link?client_id={customer.id}").json()["url"]
    assert url.startswith("https://t.me/salon_own_bot?start=c_")

    # own bot refuses a deep link belonging to another organization's client
    stranger_payload = telegram_link("c", stranger.id).split("?start=", 1)[1]
    denied = post(
        client,
        {"chat": {"id": STRANGER_CHAT}, "from": {"id": STRANGER_CHAT}, "text": f"/start {stranger_payload}"},
        OWN,
        OWN_SECRET,
    )
    assert denied["text"] == "Ссылка недействительна. Откройте её заново из OnTime."
    session.refresh(stranger)
    assert stranger.telegram_chat_id is None

    # own bot links its own client; already-consented client does not get a redundant marketing prompt
    own_payload = url.split("?start=", 1)[1]
    accepted = post(
        client,
        {"chat": {"id": CLIENT_CHAT}, "from": {"id": CLIENT_CHAT}, "text": f"/start {own_payload}"},
        OWN,
        OWN_SECRET,
    )
    assert accepted == {
        "method": "sendMessage",
        "chat_id": CLIENT_CHAT,
        "text": "Готово! Сюда будут приходить уведомления о ваших записях.",
    }
    session.refresh(customer)
    assert customer.telegram_chat_id == CLIENT_CHAT


def test_public_booking_and_token_telegram_link(
    client: TestClient, session: Session, org: Organization, salon: Salon
) -> None:
    noon = datetime(2030, 1, 15, 9, tzinfo=UTC)
    salon.work(noon - timedelta(hours=1), noon + timedelta(hours=2))
    client.cookies.clear()  # public client has no owner session

    org_data = client.get(f"/api/public/{org.slug}").json()
    assert org_data["telegram_bot_url"] == "https://t.me/ontime_bot"

    booked = client.post(
        f"/api/public/{org.slug}/bookings",
        json={
            "service_id": salon.service.id,
            "staff_id": salon.master.id,
            "starts_at": noon.isoformat(),
            "name": "Анна",
            "phone": PHONE,
        },
    ).json()
    token = booked["token"]

    booking = client.get(f"/api/public/bookings/{token}").json()
    assert booking["telegram_linked"] is False
    assert booking["telegram_link"].startswith("https://t.me/ontime_bot?start=c_")

    by_token = client.get(f"/api/telegram/link?token={token}").json()
    assert by_token == {"url": booking["telegram_link"], "telegram_linked": False}
    assert client.get("/api/telegram/link?token=invalid").status_code == 404

    start(client, CLIENT_CHAT, by_token["url"])

    after = client.get(f"/api/public/bookings/{token}").json()
    assert after["telegram_linked"] is True
    assert after["telegram_link"] is None
    assert client.get(f"/api/telegram/link?token={token}").json()["telegram_linked"] is True
