"""Telegram: account linking, notification fan-out (client + master + admins, e-mail and
Telegram), tech support, and the security rules around them."""
from __future__ import annotations

import itertools
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

DAY = "2030-01-07"
SECRET = "tg-secret-" + "x" * 30  # >= 32 characters
BOT_TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
ADMIN_CHAT = 100

_update_ids = itertools.count(1000)


def at(hour: int) -> str:
    return f"{DAY}T{hour:02d}:00:00+00:00"


@pytest.fixture(autouse=True)
def telegram_configured(monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "telegram_bot_token", BOT_TOKEN)
    monkeypatch.setattr(settings, "telegram_bot_username", "ontime_test_bot")
    monkeypatch.setattr(settings, "telegram_webhook_secret", SECRET)
    monkeypatch.setattr(settings, "telegram_admin_chat_id", str(ADMIN_CHAT))


def webhook(client, update: dict, secret: str | None = SECRET):
    headers = {} if secret is None else {"x-telegram-bot-api-secret-token": secret}
    return client.post("/api/v1/webhooks/telegram", json=update, headers=headers)


def private_message(chat_id: int, text: str, message_id: int = 1, update_id: int | None = None):
    return {
        "update_id": next(_update_ids) if update_id is None else update_id,
        "message": {
            "message_id": message_id,
            "chat": {"id": chat_id, "type": "private"},
            "text": text,
        },
    }


def mint_token(client, user: dict) -> str:
    resp = client.post("/api/v1/notifications/telegram/link", headers=user["headers"])
    assert resp.status_code == 200, resp.text
    link = resp.json()["deep_link"]
    assert link.startswith("https://t.me/ontime_test_bot?start=")
    return parse_qs(urlparse(link).query)["start"][0]


def link_chat(client, run_worker, user: dict, chat_id: int) -> None:
    token = mint_token(client, user)
    assert webhook(client, private_message(chat_id, f"/start {token}")).status_code == 200
    run_worker()


def preferences(client, user: dict) -> dict:
    resp = client.get("/api/v1/notifications/preferences", headers=user["headers"])
    assert resp.status_code == 200, resp.text
    return resp.json()


def customer_with_account(client, make_customer_user, setup) -> dict:
    user = make_customer_user()
    client.app.state.services.customers.ensure_linked(
        setup["organization"]["id"], user["user"]["customer_id"]
    )
    return user


def book_as(client, user: dict, setup, hour: int = 10) -> dict:
    resp = client.post(
        "/api/v1/bookings",
        json={
            "customer_id": user["user"]["customer_id"],
            "service_id": setup["service"]["id"],
            "personnel_id": setup["personnel"]["id"],
            "start": at(hour),
            "payment_type": "on_site",
        },
        headers=user["headers"],
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


# --------------------------------------------------------------------- webhook intake
def test_webhook_needs_the_secret_and_a_json_object(client):
    assert webhook(client, {"update_id": 1}, secret=None).status_code == 403
    assert webhook(client, {"update_id": 1}, secret="wrong").status_code == 403
    non_ascii = client.post(  # a latin-1 header byte: must be a 403, not a crash
        "/api/v1/webhooks/telegram", json={"update_id": 1},
        headers={"x-telegram-bot-api-secret-token": ("é" * 40).encode("latin-1")},
    )
    assert non_ascii.status_code == 403
    raw = client.post(
        "/api/v1/webhooks/telegram", content=b"not json",
        headers={"x-telegram-bot-api-secret-token": SECRET},
    )
    assert raw.status_code == 400
    assert webhook(client, []).status_code == 400  # type: ignore[arg-type]


def test_webhook_is_closed_when_no_secret_is_configured(client, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "telegram_webhook_secret", "")
    assert webhook(client, {"update_id": 1}, secret="").status_code == 403


def test_webhook_secret_must_be_long_enough():
    from pydantic import ValidationError

    from core.config import Settings

    with pytest.raises(ValidationError):
        Settings(
            database_url="postgresql+psycopg://x/y",
            secret_key="k" * 32,
            telegram_webhook_secret="short",
        )


# ------------------------------------------------------------------------- support chat
def test_support_message_is_forwarded_and_the_reply_routed(client, run_worker, adapters):
    update = private_message(555, "help me", message_id=7)
    assert webhook(client, update).status_code == 200
    # Acknowledged at once; the Bot API is only called by the worker.
    assert adapters.telegram.forwarded == []
    run_worker()
    assert adapters.telegram.forwarded == [(str(ADMIN_CHAT), 555, 7)]

    copy_id = adapters.telegram._next
    answer = {
        "update_id": next(_update_ids),
        "message": {
            "message_id": 8,
            "chat": {"id": ADMIN_CHAT, "type": "supergroup"},
            "text": "on it",
            "reply_to_message": {"message_id": copy_id},
        },
    }
    assert webhook(client, answer).status_code == 200
    run_worker()
    assert adapters.telegram.sent == [(555, "on it")]


def test_an_answer_that_is_not_a_reply_is_ignored(client, run_worker, adapters):
    update = {
        "update_id": next(_update_ids),
        "message": {"message_id": 1, "chat": {"id": ADMIN_CHAT, "type": "supergroup"}, "text": "hi"},
    }
    assert webhook(client, update).status_code == 200
    run_worker()
    assert adapters.telegram.sent == []


def test_an_update_redelivered_by_telegram_is_processed_once(client, run_worker, adapters):
    update = private_message(555, "help", message_id=7)
    for _ in range(3):
        assert webhook(client, update).status_code == 200
    run_worker()
    assert len(adapters.telegram.forwarded) == 1


def test_group_chats_are_not_served(client, run_worker, adapters):
    update = {
        "update_id": next(_update_ids),
        "message": {"message_id": 1, "chat": {"id": -777, "type": "group"}, "text": "spam"},
    }
    webhook(client, update)
    run_worker()
    assert adapters.telegram.forwarded == []
    assert adapters.telegram.sent == []


def test_a_failing_forward_is_retried_by_the_worker(client, run_worker, adapters, db_execute):
    webhook(client, private_message(555, "help", message_id=7))
    adapters.telegram.fail = True
    run_worker()
    assert adapters.telegram.forwarded == []
    adapters.telegram.fail = False
    db_execute("UPDATE domain_outbox SET next_attempt_at = now() WHERE published_at IS NULL")
    run_worker()
    assert len(adapters.telegram.forwarded) == 1


def test_support_routing_survives_a_changed_admin_chat(client, run_worker, adapters, monkeypatch):
    """Message ids restart in a new chat; the old mapping must not misroute a reply."""
    from core.config import settings

    webhook(client, private_message(555, "first", message_id=1))
    run_worker()
    first_copy = adapters.telegram._next  # id 5001 in chat 100

    monkeypatch.setattr(settings, "telegram_admin_chat_id", "200")
    adapters.telegram._next = first_copy - 1  # the new chat numbers from the same place
    webhook(client, private_message(666, "second", message_id=1))
    run_worker()
    second_copy = adapters.telegram._next
    assert second_copy == first_copy  # same message id, different chat

    answer = {
        "update_id": next(_update_ids),
        "message": {
            "message_id": 9,
            "chat": {"id": 200, "type": "supergroup"},
            "text": "hello 666",
            "reply_to_message": {"message_id": second_copy},
        },
    }
    webhook(client, answer)
    run_worker()
    assert adapters.telegram.sent == [(666, "hello 666")]


# ----------------------------------------------------------------------------- linking
def test_linking_binds_the_chat_and_confirms(client, run_worker, adapters, make_customer_user):
    user = make_customer_user()
    assert preferences(client, user) == {
        "email_enabled": True, "telegram_enabled": True, "telegram_linked": False,
        "reminder_leads": [1440],
    }
    link_chat(client, run_worker, user, 4001)
    assert preferences(client, user)["telegram_linked"] is True
    assert adapters.telegram.sent and adapters.telegram.sent[-1][0] == 4001


def test_the_link_token_never_reaches_the_support_chat(
    client, run_worker, adapters, make_customer_user, db_query
):
    user = make_customer_user()
    token = mint_token(client, user)
    webhook(client, private_message(4001, f"/start {token}"))
    run_worker()
    assert adapters.telegram.forwarded == []
    # ...and the raw token is stored nowhere: not as a link token, not in the outbox.
    assert db_query("SELECT 1 FROM telegram_link_tokens WHERE token = :t", t=token) == []
    assert db_query(
        "SELECT 1 FROM domain_outbox WHERE payload::text LIKE :p", p=f"%{token}%"
    ) == []


def test_a_link_token_is_single_use(client, run_worker, adapters, make_customer_user):
    user = make_customer_user()
    token = mint_token(client, user)
    webhook(client, private_message(4001, f"/start {token}"))
    run_worker()
    assert preferences(client, user)["telegram_linked"] is True

    # Somebody else replays the same token from another account: it is gone.
    webhook(client, private_message(4002, f"/start {token}"))
    run_worker()
    sent = [m for chat, m in adapters.telegram.sent if chat == 4002]
    assert len(sent) == 1 and "недействительна" in sent[0]


def test_an_expired_or_unknown_token_does_not_link(
    client, run_worker, adapters, make_customer_user, db_execute
):
    user = make_customer_user()
    token = mint_token(client, user)
    db_execute("UPDATE telegram_link_tokens SET expires_at = now() - interval '1 minute'")
    webhook(client, private_message(4001, f"/start {token}"))
    webhook(client, private_message(4003, "/start not-a-real-token"))
    run_worker()
    assert preferences(client, user)["telegram_linked"] is False


def test_a_chat_cannot_be_rebound_to_another_account(
    client, run_worker, adapters, make_customer_user
):
    alice, bob = make_customer_user(), make_customer_user()
    link_chat(client, run_worker, alice, 4001)
    # Bob's token is presented from Alice's chat: refused, Alice keeps the chat.
    token = mint_token(client, bob)
    webhook(client, private_message(4001, f"/start {token}"))
    run_worker()
    assert preferences(client, alice)["telegram_linked"] is True
    assert preferences(client, bob)["telegram_linked"] is False
    assert "другому аккаунту" in adapters.telegram.sent[-1][1]


def test_relinking_moves_the_binding_to_the_new_chat(
    client, run_worker, adapters, make_customer_user, db_query
):
    user = make_customer_user()
    link_chat(client, run_worker, user, 4001)
    link_chat(client, run_worker, user, 4002)
    assert [r[0] for r in db_query("SELECT chat_id FROM telegram_bindings")] == [4002]


def test_one_pending_link_per_user(client, make_customer_user, db_query):
    user = make_customer_user()
    mint_token(client, user)
    mint_token(client, user)
    assert db_query("SELECT count(*) FROM telegram_link_tokens")[0][0] == 1


def test_stop_command_unlinks(client, run_worker, adapters, make_customer_user):
    user = make_customer_user()
    link_chat(client, run_worker, user, 4001)
    webhook(client, private_message(4001, "/stop"))
    run_worker()
    assert preferences(client, user)["telegram_linked"] is False
    assert "отключён" in adapters.telegram.sent[-1][1]


def test_blocking_the_bot_unlinks_silently(client, run_worker, adapters, make_customer_user):
    user = make_customer_user()
    link_chat(client, run_worker, user, 4001)
    sent_before = len(adapters.telegram.sent)
    webhook(client, {
        "update_id": next(_update_ids),
        "my_chat_member": {
            "chat": {"id": 4001, "type": "private"},
            "new_chat_member": {"status": "kicked"},
        },
    })
    run_worker()
    assert preferences(client, user)["telegram_linked"] is False
    assert len(adapters.telegram.sent) == sent_before  # nothing can be sent to a blocker


def test_the_api_can_unlink(client, run_worker, make_customer_user):
    user = make_customer_user()
    link_chat(client, run_worker, user, 4001)
    resp = client.delete("/api/v1/notifications/telegram/link", headers=user["headers"])
    assert resp.status_code == 204
    assert preferences(client, user)["telegram_linked"] is False


def test_link_needs_a_configured_bot(client, make_customer_user, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "telegram_bot_username", "")
    user = make_customer_user()
    resp = client.post("/api/v1/notifications/telegram/link", headers=user["headers"])
    assert resp.status_code == 409


def test_preferences_exist_for_every_role(
    client, anonymous_client, booking_setup, make_staff, make_customer_user
):
    tenant = booking_setup["tenant"]
    staff = make_staff(tenant, booking_setup["personnel"])
    for user in (tenant, staff, make_customer_user()):
        resp = client.put(
            "/api/v1/notifications/preferences",
            json={"email_enabled": False, "telegram_enabled": True},
            headers=user["headers"],
        )
        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "email_enabled": False, "telegram_enabled": True, "telegram_linked": False,
            "reminder_leads": [1440],
        }
    assert anonymous_client.get("/api/v1/notifications/preferences").status_code == 401


# --------------------------------------------------------------------------- fan-out
def test_a_held_booking_reaches_client_master_and_admin_on_both_channels(
    client, run_worker, adapters, email_sender, booking_setup, make_staff, make_customer_user
):
    tenant = booking_setup["tenant"]
    staff = make_staff(tenant, booking_setup["personnel"])
    customer = customer_with_account(client, make_customer_user, booking_setup)
    link_chat(client, run_worker, customer, 5001)
    link_chat(client, run_worker, staff, 5002)
    link_chat(client, run_worker, tenant, 5003)
    adapters.telegram.sent.clear()
    mails_before = len(email_sender.sent_messages)

    book_as(client, customer, booking_setup)
    run_worker()

    assert {chat for chat, _ in adapters.telegram.sent} == {5001, 5002, 5003}
    recipients = {m.to_email for m in email_sender.sent_messages[mails_before:]}
    assert recipients == {customer["email"], staff["email"], tenant["email"]}


def test_a_user_without_a_chat_gets_email_only(
    client, run_worker, adapters, email_sender, booking_setup, make_customer_user
):
    customer = customer_with_account(client, make_customer_user, booking_setup)
    before = len(email_sender.sent_messages)
    book_as(client, customer, booking_setup)
    run_worker()
    assert adapters.telegram.sent == []
    assert any(m.to_email == customer["email"] for m in email_sender.sent_messages[before:])


def test_channels_are_consented_to_independently(
    client, run_worker, adapters, email_sender, booking_setup, make_customer_user
):
    customer = customer_with_account(client, make_customer_user, booking_setup)
    link_chat(client, run_worker, customer, 5001)
    adapters.telegram.sent.clear()
    client.put(
        "/api/v1/notifications/preferences",
        json={"email_enabled": False, "telegram_enabled": True},
        headers=customer["headers"],
    )
    before = len(email_sender.sent_messages)
    book_as(client, customer, booking_setup)
    run_worker()
    assert [chat for chat, _ in adapters.telegram.sent if chat == 5001]
    assert not any(
        m.to_email == customer["email"] for m in email_sender.sent_messages[before:]
    )

    # ...and the other way round
    adapters.telegram.sent.clear()
    client.put(
        "/api/v1/notifications/preferences",
        json={"email_enabled": True, "telegram_enabled": False},
        headers=customer["headers"],
    )
    before = len(email_sender.sent_messages)
    book_as(client, customer, booking_setup, hour=12)
    run_worker()
    assert [chat for chat, _ in adapters.telegram.sent if chat == 5001] == []
    assert any(m.to_email == customer["email"] for m in email_sender.sent_messages[before:])


def test_staff_messages_carry_no_client_contact_details(
    client, run_worker, adapters, booking_setup, make_staff, make_customer_user
):
    tenant = booking_setup["tenant"]
    staff = make_staff(tenant, booking_setup["personnel"])
    customer = customer_with_account(client, make_customer_user, booking_setup)
    link_chat(client, run_worker, staff, 5002)
    adapters.telegram.sent.clear()
    book_as(client, customer, booking_setup)
    run_worker()

    body = next(text for chat, text in adapters.telegram.sent if chat == 5002)
    assert "Grace Hopper" in body  # the client's name is part of the booking
    assert customer["email"] not in body
    assert customer["user"].get("phone", "+000") not in body
    assert "@" not in body


def test_a_telegram_outage_does_not_hold_back_email(
    client, run_worker, adapters, email_sender, booking_setup, make_customer_user, db_query
):
    customer = customer_with_account(client, make_customer_user, booking_setup)
    link_chat(client, run_worker, customer, 5001)
    adapters.telegram.sent.clear()
    adapters.telegram.fail = True
    before = len(email_sender.sent_messages)
    book_as(client, customer, booking_setup)
    run_worker()

    assert any(m.to_email == customer["email"] for m in email_sender.sent_messages[before:])
    rows = db_query(
        "SELECT status, attempts FROM notifications WHERE channel = 'telegram' AND kind LIKE 'booking.%'"
    )
    assert rows and all(status == "queued" and attempts >= 1 for status, attempts in rows)


def test_a_redelivered_event_does_not_message_twice(
    client, run_worker, adapters, booking_setup, make_customer_user, db_execute
):
    customer = customer_with_account(client, make_customer_user, booking_setup)
    link_chat(client, run_worker, customer, 5001)
    adapters.telegram.sent.clear()
    book_as(client, customer, booking_setup)
    run_worker()
    sent = len(adapters.telegram.sent)
    assert sent >= 1
    # Put the booking events back as if the relay had crashed before marking them.
    db_execute(
        "UPDATE domain_outbox SET published_at = NULL, next_attempt_at = now() "
        "WHERE event_type LIKE 'booking.%'"
    )
    run_worker()
    assert len(adapters.telegram.sent) == sent


def test_a_blocked_bot_is_a_permanent_failure_and_unlinks(
    client, run_worker, adapters, booking_setup, make_customer_user, db_query
):
    customer = customer_with_account(client, make_customer_user, booking_setup)
    link_chat(client, run_worker, customer, 5001)
    adapters.telegram.blocked.add(5001)
    book_as(client, customer, booking_setup)
    run_worker()

    assert preferences(client, customer)["telegram_linked"] is False
    rows = db_query(
        "SELECT status, attempts FROM notifications WHERE channel = 'telegram' AND kind LIKE 'booking.%'"
    )
    assert rows and all(status == "failed" and attempts == 1 for status, attempts in rows)


def test_reminders_go_to_telegram_too(
    client, run_worker, adapters, booking_setup, make_customer_user
):
    from card_confirm import confirm_saved_card

    customer = customer_with_account(client, make_customer_user, booking_setup)
    link_chat(client, run_worker, customer, 5001)
    booking = book_as(client, customer, booking_setup)
    confirm_saved_card(client, booking["id"])
    run_worker()
    adapters.telegram.sent.clear()

    from datetime import datetime

    start = datetime.fromisoformat(booking["start"])
    notifications = client.app.state.services.reminders
    queued = notifications.queue_reminders(now=start - timedelta(hours=23, minutes=50))
    assert queued == 2  # e-mail + Telegram
    run_worker()
    assert [chat for chat, text in adapters.telegram.sent if "Напоминание" in text] == [5001]


# --------------------------------------------------------------------------- erasure
def test_deleting_an_account_drops_its_telegram_binding(
    client, run_worker, adapters, make_customer_user, db_query
):
    """Erasure deactivates the user row, so ON DELETE CASCADE never fires: the binding,
    pending link tokens and preferences must be removed explicitly."""
    user = make_customer_user()
    link_chat(client, run_worker, user, 4001)
    mint_token(client, user)
    client.put(
        "/api/v1/notifications/preferences",
        json={"email_enabled": False, "telegram_enabled": False},
        headers=user["headers"],
    )
    assert db_query("SELECT count(*) FROM telegram_bindings")[0][0] == 1

    assert client.delete("/api/v1/auth/me", headers=user["headers"]).status_code == 204

    assert db_query("SELECT count(*) FROM telegram_bindings")[0][0] == 0
    assert db_query("SELECT count(*) FROM telegram_link_tokens")[0][0] == 0
    assert db_query("SELECT count(*) FROM notification_preferences")[0][0] == 0
    # The freed chat can be linked by someone else at once.
    other = make_customer_user()
    link_chat(client, run_worker, other, 4001)
    assert preferences(client, other)["telegram_linked"] is True


def test_retention_purges_stale_routing_and_updates(
    client, run_worker, adapters, db_execute, db_query
):
    webhook(client, private_message(555, "old", message_id=3))
    run_worker()
    db_execute("UPDATE telegram_message_map SET created_at = now() - interval '40 days'")
    db_execute("UPDATE telegram_updates SET received_at = now() - interval '40 days'")
    removed = client.app.state.services.telegram.purge()
    assert removed >= 2
    assert db_query("SELECT count(*) FROM telegram_message_map")[0][0] == 0


# --------------------------------------------------------------- the Bot API adapter
def _adapter(handler) -> object:
    from services.messaging.telegram import HttpTelegramApi

    api = HttpTelegramApi(BOT_TOKEN)
    api._http = httpx.Client(transport=httpx.MockTransport(handler))
    return api


def test_messages_are_plain_text(client):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {}})

    _adapter(handler).send_message(5001, "<b>service</b> & *name*")  # type: ignore[attr-defined]
    assert "parse_mode" not in seen[0]
    assert seen[0]["text"] == "<b>service</b> & *name*"


def test_an_api_error_never_contains_the_bot_token():
    from services.messaging.telegram import TelegramSendError

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})

    def explode(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    for handler in (refuse, explode):
        with pytest.raises(TelegramSendError) as excinfo:
            _adapter(handler).send_message(5001, "hi")  # type: ignore[attr-defined]
        assert BOT_TOKEN not in str(excinfo.value)
        assert "api.telegram.org" not in str(excinfo.value)
        # No chained exception either: a traceback would print the original (URL) error.
        err = excinfo.value
        assert err.__cause__ is None
        assert err.__context__ is None or err.__suppress_context__


def test_secrets_are_scrubbed_from_stored_errors():
    from services.shared.retry import truncate_error

    exc = RuntimeError(f"Client error for url 'https://api.telegram.org/bot{BOT_TOKEN}/sendMessage'")
    stored = truncate_error(exc)
    assert BOT_TOKEN not in stored
    assert "bot<redacted>" in stored


def test_a_forbidden_response_is_permanent():
    from services.messaging.telegram import TelegramSendError

    def blocked(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403, json={"ok": False, "description": "Forbidden: bot was blocked by the user"}
        )

    with pytest.raises(TelegramSendError) as excinfo:
        _adapter(blocked).send_message(5001, "hi")  # type: ignore[attr-defined]
    assert excinfo.value.permanent is True
