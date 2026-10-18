"""Task 1: reminder times chosen by the client, and the Telegram buttons under a reminder."""
from __future__ import annotations

import itertools
from datetime import datetime, timedelta

import pytest
from card_confirm import confirm_saved_card
from test_telegram import (
    BOT_TOKEN,
    SECRET,
    book_as,
    customer_with_account,
    link_chat,
    webhook,
)

_ids = itertools.count(90000)


@pytest.fixture(autouse=True)
def telegram_on(monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "telegram_bot_token", BOT_TOKEN)
    monkeypatch.setattr(settings, "telegram_bot_username", "ontime_test_bot")
    monkeypatch.setattr(settings, "telegram_webhook_secret", SECRET)
    monkeypatch.setattr(settings, "telegram_admin_chat_id", "100")


def press(client, run_worker, chat_id: int, data: str, message_id: int = 7):
    update = {
        "update_id": next(_ids),
        "callback_query": {
            "id": f"cb{next(_ids)}",
            "data": data,
            "message": {"message_id": message_id, "chat": {"id": chat_id, "type": "private"}},
        },
    }
    assert webhook(client, update).status_code == 200
    run_worker()


def set_leads(client, user, leads):
    return client.put(
        "/api/v1/notifications/preferences",
        json={"email_enabled": True, "telegram_enabled": True, "reminder_leads": leads},
        headers=user["headers"],
    )


@pytest.fixture
def visit(client, run_worker, adapters, booking_setup, make_customer_user):
    """A confirmed booking of a customer whose Telegram chat 5001 is linked."""
    customer = customer_with_account(client, make_customer_user, booking_setup)
    link_chat(client, run_worker, customer, 5001)
    booking = book_as(client, customer, booking_setup)
    confirm_saved_card(client, booking["id"])
    run_worker()
    adapters.telegram.sent.clear()
    start = datetime.fromisoformat(booking["start"])
    return {"customer": customer, "booking": booking, "start": start, "setup": booking_setup}


# ------------------------------------------------------------------------ preferences
def test_default_reminder_is_24h_and_can_be_chosen(client, make_customer_user):
    user = make_customer_user()
    prefs = client.get("/api/v1/notifications/preferences", headers=user["headers"]).json()
    assert prefs["reminder_leads"] == [1440]
    saved = set_leads(client, user, [60, 180])
    assert saved.status_code == 200, saved.text
    assert saved.json()["reminder_leads"] == [180, 60]
    # Omitting the field keeps the choice.
    kept = client.put(
        "/api/v1/notifications/preferences",
        json={"email_enabled": False, "telegram_enabled": True},
        headers=user["headers"],
    )
    assert kept.json()["reminder_leads"] == [180, 60]
    assert kept.json()["email_enabled"] is False


@pytest.mark.parametrize("leads", [[], [5], [4320, 1440, 720, 180], [1440, 7]])
def test_reminder_choice_is_validated(client, make_customer_user, leads):
    user = make_customer_user()
    assert set_leads(client, user, leads).status_code == 422


# ------------------------------------------------------------------- reminder schedule
def test_client_gets_only_the_reminders_they_chose(client, run_worker, adapters, visit):
    set_leads(client, visit["customer"], [180, 60])
    reminders, start = client.app.state.services.reminders, visit["start"]
    assert reminders.queue_reminders(now=start - timedelta(hours=23, minutes=50)) == 0
    assert reminders.queue_reminders(now=start - timedelta(hours=2, minutes=50)) == 2
    assert reminders.queue_reminders(now=start - timedelta(minutes=50)) == 2
    run_worker()
    sent = [text for chat, text in adapters.telegram.sent if "Напоминание" in text]
    assert len(sent) == 2


def test_reminder_telegram_message_carries_the_buttons(client, run_worker, adapters, visit):
    start = visit["start"]
    client.app.state.services.reminders.queue_reminders(now=start - timedelta(hours=23, minutes=50))
    run_worker()
    chat, _, buttons = adapters.telegram.keyboards[-1]
    assert chat == 5001
    data = [b.data for row in buttons for b in row if b.data]
    assert data == [f"rem:ok:{visit['booking']['id']}", f"rem:no:{visit['booking']['id']}"]


# --------------------------------------------------------------------------- the buttons
def test_pressing_come_confirms_attendance_once(client, run_worker, adapters, visit, db_query):
    booking_id = visit["booking"]["id"]
    press(client, run_worker, 5001, f"rem:ok:{booking_id}")
    press(client, run_worker, 5001, f"rem:ok:{booking_id}")  # a second press is harmless
    assert db_query("SELECT count(*) FROM booking_attendance")[0][0] == 1
    assert adapters.telegram.edits and "ждём вас" in adapters.telegram.edits[-1][2]
    assert adapters.telegram.answers[-1][1] == "Спасибо, ждём вас! ✅"


def test_cancel_needs_a_second_press_and_frees_the_slot(client, run_worker, adapters, visit):
    booking_id = visit["booking"]["id"]
    press(client, run_worker, 5001, f"rem:no:{booking_id}")
    assert client.get(f"/api/v1/bookings/{booking_id}").json()["status"] == "confirmed"
    asked = adapters.telegram.edits[-1]
    assert "Отменить запись?" in asked[2]
    assert [b.data for row in asked[3] for b in row] == [
        f"rem:cx:{booking_id}", f"rem:ok:{booking_id}"
    ]
    press(client, run_worker, 5001, f"rem:cx:{booking_id}")
    cancelled = client.get(f"/api/v1/bookings/{booking_id}").json()
    assert cancelled["status"] == "cancelled" and cancelled["cancelled_by"] == "customer"


def test_somebody_elses_chat_cannot_answer(
    client, run_worker, adapters, visit, make_customer_user
):
    stranger = make_customer_user()
    link_chat(client, run_worker, stranger, 5002)
    booking_id = visit["booking"]["id"]
    press(client, run_worker, 5002, f"rem:cx:{booking_id}")
    assert client.get(f"/api/v1/bookings/{booking_id}").json()["status"] == "confirmed"
    assert adapters.telegram.answers[-1][1].startswith("Не получилось")


def test_an_unlinked_chat_and_a_stale_button_get_a_polite_toast(
    client, run_worker, adapters, visit
):
    press(client, run_worker, 9999, f"rem:ok:{visit['booking']['id']}")
    assert adapters.telegram.answers[-1][1].startswith("Telegram не подключён")
    press(client, run_worker, 5001, "zzz:1")
    assert adapters.telegram.answers[-1][1].startswith("Эта кнопка")


def test_buttons_in_groups_are_ignored(client, run_worker, adapters, visit):
    update = {
        "update_id": next(_ids),
        "callback_query": {
            "id": "cbg",
            "data": f"rem:cx:{visit['booking']['id']}",
            "message": {"message_id": 1, "chat": {"id": -500, "type": "group"}},
        },
    }
    assert webhook(client, update).status_code == 200
    run_worker()
    assert not adapters.telegram.answers


# ------------------------------------------------------------------- unconfirmed signal
def remind(client, run_worker, visit) -> None:
    start = visit["start"]
    client.app.state.services.reminders.queue_reminders(now=start - timedelta(hours=23, minutes=50))
    run_worker()


def alerts(email_sender):
    return [m for m in email_sender.sent_messages if "не подтвердил" in (m.html_body or "")]


def test_staff_are_alerted_once_when_a_reminded_client_stays_silent(
    client, run_worker, email_sender, visit
):
    remind(client, run_worker, visit)
    watch, start = client.app.state.services.visit_watch, visit["start"]
    assert watch.flag_unconfirmed(now=start - timedelta(hours=4)) == 0  # not close enough yet
    assert watch.flag_unconfirmed(now=start - timedelta(hours=2)) == 1
    assert watch.flag_unconfirmed(now=start - timedelta(hours=1)) == 0  # once per visit
    run_worker()
    assert len(alerts(email_sender)) == 1


def test_no_alert_after_the_client_answered_or_without_a_reminder(
    client, run_worker, email_sender, visit
):
    watch, start = client.app.state.services.visit_watch, visit["start"]
    # No reminder went out yet: the client had no chance to answer.
    assert watch.flag_unconfirmed(now=start - timedelta(hours=2)) == 0
    remind(client, run_worker, visit)
    press(client, run_worker, 5001, f"rem:ok:{visit['booking']['id']}")
    assert watch.flag_unconfirmed(now=start - timedelta(hours=2)) == 0
    assert not alerts(email_sender)


def test_visit_watch_is_scheduled(client):
    from workers.jobs import build_jobs

    jobs = {job.name: job for job in build_jobs(client.app.state.services)}
    assert jobs["flag_unconfirmed_visits"].interval == timedelta(minutes=15)


# ------------------------------------------------------------------------ Bot API shape
def test_button_rules_and_keyboard_json_round_trip():
    from services.messaging.ports import Button, keyboard_from_json, keyboard_to_json

    with pytest.raises(ValueError):
        Button("both", data="a", url="https://x.test")
    with pytest.raises(ValueError):
        Button("neither")
    with pytest.raises(ValueError):
        Button("too long", data="x" * 65)
    rows = [[Button("A", data="a:1"), Button("B", url="https://x.test")]]
    assert keyboard_from_json(keyboard_to_json(rows)) == (tuple(rows[0]),)
    assert keyboard_from_json(None) == ()


def test_http_adapter_sends_inline_keyboards_and_clears_them_on_edit(monkeypatch):
    from services.messaging.ports import Button
    from services.messaging.telegram import HttpTelegramApi

    api = HttpTelegramApi(BOT_TOKEN)
    calls: list[tuple[str, dict]] = []

    def record(method: str, payload: dict) -> dict:
        calls.append((method, payload))
        return {}

    monkeypatch.setattr(api, "_call", record)
    api.send_message(1, "hi", [[Button("Go", data="x:1")], [Button("Site", url="https://x.test")]])
    api.edit_message(1, 2, "done")
    api.answer_callback("cb", "ok")
    keyboard = calls[0][1]["reply_markup"]["inline_keyboard"]
    assert keyboard == [[{"text": "Go", "callback_data": "x:1"}], [{"text": "Site", "url": "https://x.test"}]]
    assert calls[1][1]["reply_markup"] == {"inline_keyboard": []}
    assert calls[2] == ("answerCallbackQuery", {"callback_query_id": "cb", "text": "ok"})
