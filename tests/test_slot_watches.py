"""A client asks to be told when a busy date and time frees up (Telegram + e-mail)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from test_reminder_choice import telegram_on  # noqa: F401  (autouse: Telegram settings)
from test_telegram import customer_with_account, link_chat

WATCHES = "/api/v1/slot-watches"


def _next_monday() -> str:
    """A working day of the test master, close enough to be watched (at most 60 days)."""
    day = datetime.now(UTC).date() + timedelta(days=7)
    return (day + timedelta(days=-day.weekday() % 7)).isoformat()


DAY = _next_monday()


def at(hour: int) -> str:
    return f"{DAY}T{hour:02d}:00:00+00:00"


def window(start_hour: int, end_hour: int | None = None) -> dict:
    return {"window_start": at(start_hour), "window_end": at(end_hour or start_hour)}


def watch_body(setup: dict, start_hour: int, end_hour: int | None = None) -> dict:
    return {
        "service_id": setup["service"]["id"],
        "personnel_id": setup["personnel"]["id"],
        **window(start_hour, end_hour),
    }


def book_busy(client, setup: dict, hour: int) -> dict:
    """The business books a client at *hour* (admin headers are the client's default)."""
    resp = client.post(
        "/api/v1/bookings",
        json={
            "customer_id": setup["customer"]["id"],
            "service_id": setup["service"]["id"],
            "personnel_id": setup["personnel"]["id"],
            "start": at(hour),
            "payment_type": "on_site",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture
def watcher(client, run_worker, booking_setup, make_customer_user):
    """A customer with a linked Telegram chat; the 10:00 slot is taken by somebody else."""
    user = customer_with_account(client, make_customer_user, booking_setup)
    link_chat(client, run_worker, user, 7001)
    busy = book_busy(client, booking_setup, 10)
    return {"user": user, "setup": booking_setup, "busy": busy}


def create(client, watcher, start_hour: int = 10, end_hour: int | None = None):
    return client.post(
        WATCHES, json=watch_body(watcher["setup"], start_hour, end_hour),
        headers=watcher["user"]["headers"],
    )


def free_up(client, run_worker, booking: dict) -> None:
    assert client.post(f"/api/v1/bookings/{booking['id']}/cancel").status_code == 200
    run_worker()


def told_by_email(email_sender):
    return [m for m in email_sender.sent_messages if "Освободилось" in (m.html_body or "")]


def told_by_telegram(adapters):
    return [(chat, text) for chat, text in adapters.telegram.sent if "Освободилось" in text]


# ------------------------------------------------------------------------------ creating
def test_a_free_time_cannot_be_watched(client, watcher):
    resp = create(client, watcher, 14)
    assert resp.status_code == 409
    assert "free" in resp.json()["detail"]


def test_a_busy_time_can_be_watched_listed_and_withdrawn(client, watcher):
    created = create(client, watcher)
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "active"
    headers = watcher["user"]["headers"]
    listed = client.get(WATCHES, headers=headers).json()
    assert [w["id"] for w in listed] == [created.json()["id"]]
    assert client.delete(f"{WATCHES}/{created.json()['id']}", headers=headers).status_code == 204
    assert client.get(WATCHES, headers=headers).json()[0]["status"] == "cancelled"
    assert client.delete(f"{WATCHES}/{created.json()['id']}", headers=headers).status_code == 404


def test_only_the_owner_can_withdraw_and_only_customers_can_watch(
    client, watcher, make_customer_user
):
    watch_id = create(client, watcher).json()["id"]
    stranger = make_customer_user()
    assert client.delete(f"{WATCHES}/{watch_id}", headers=stranger["headers"]).status_code == 404
    assert client.get(WATCHES, headers=stranger["headers"]).json() == []
    body = watch_body(watcher["setup"], 10)
    assert client.post(WATCHES, json=body).status_code == 403  # the business is not a customer


def _day_after(days: int) -> str:
    return (datetime.fromisoformat(DAY) + timedelta(days=days)).date().isoformat()


@pytest.mark.parametrize(
    "mutate",
    [
        {"window_start": f"{DAY}T10:00:00", "window_end": f"{DAY}T10:00:00"},  # no timezone
        {"window_start": f"{DAY}T11:00:00+00:00", "window_end": f"{DAY}T10:00:00+00:00"},
        {"window_start": f"{DAY}T10:00:00+00:00", "window_end": f"{_day_after(2)}T10:00:00+00:00"},
        {"window_start": "2020-01-07T10:00:00+00:00", "window_end": "2020-01-07T10:00:00+00:00"},
        {"window_start": "2099-01-07T10:00:00+00:00", "window_end": "2099-01-07T10:00:00+00:00"},
    ],
    ids=["naive", "reversed", "longer-than-a-day", "past", "too-far-ahead"],
)
def test_bad_windows_are_rejected(client, watcher, mutate):
    body = watch_body(watcher["setup"], 10) | mutate
    resp = client.post(WATCHES, json=body, headers=watcher["user"]["headers"])
    assert resp.status_code == 422, resp.text


def test_at_most_ten_active_watches(client, watcher):
    for _ in range(10):
        assert create(client, watcher).status_code == 201
    assert create(client, watcher).status_code == 429


# ----------------------------------------------------------------------------- notifying
def test_cancelled_booking_notifies_by_telegram_and_email_once(
    client, run_worker, adapters, email_sender, watcher
):
    watch_id = create(client, watcher).json()["id"]
    assert not told_by_telegram(adapters)  # still busy: nothing yet
    free_up(client, run_worker, watcher["busy"])

    assert [chat for chat, _ in told_by_telegram(adapters)] == [7001]
    text = told_by_telegram(adapters)[0][1]
    assert f"{DAY} 10:00" in text and "/book?org=" in text
    assert len(told_by_email(email_sender)) == 1
    mine = client.get(WATCHES, headers=watcher["user"]["headers"]).json()[0]
    assert mine["id"] == watch_id and mine["status"] == "notified"
    assert mine["notified_at"] is not None

    # A second sweep does not repeat anything.
    assert client.app.state.services.watch_notifier.check() == 0
    run_worker()
    assert len(told_by_telegram(adapters)) == 1
    assert len(told_by_email(email_sender)) == 1


def test_a_range_is_notified_when_any_slot_in_it_frees(
    client, run_worker, adapters, watcher
):
    second = book_busy(client, watcher["setup"], 11)
    assert create(client, watcher, 10, 11).status_code == 201
    free_up(client, run_worker, second)
    assert f"{DAY} 11:00" in told_by_telegram(adapters)[0][1]


def test_a_slot_outside_the_wished_window_does_not_notify(client, run_worker, adapters, watcher):
    assert create(client, watcher, 10).status_code == 201
    other = book_busy(client, watcher["setup"], 12)
    free_up(client, run_worker, other)
    assert not told_by_telegram(adapters)


def test_moving_a_booking_away_frees_its_old_time(client, run_worker, adapters, watcher):
    create(client, watcher)
    moved = client.post(
        f"/api/v1/bookings/{watcher['busy']['id']}/reschedule", json={"start": at(14)}
    )
    assert moved.status_code == 200, moved.text
    run_worker()
    assert len(told_by_telegram(adapters)) == 1


def test_withdrawn_watch_is_not_notified(client, run_worker, adapters, email_sender, watcher):
    watch_id = create(client, watcher).json()["id"]
    client.delete(f"{WATCHES}/{watch_id}", headers=watcher["user"]["headers"])
    free_up(client, run_worker, watcher["busy"])
    assert not told_by_telegram(adapters)
    assert not told_by_email(email_sender)


def test_without_telegram_the_client_still_gets_the_email(
    client, run_worker, adapters, email_sender, booking_setup, make_customer_user
):
    user = customer_with_account(client, make_customer_user, booking_setup)  # no chat linked
    busy = book_busy(client, booking_setup, 10)
    body = watch_body(booking_setup, 10)
    assert client.post(WATCHES, json=body, headers=user["headers"]).status_code == 201
    free_up(client, run_worker, busy)
    assert not told_by_telegram(adapters)
    assert [m.to_email for m in told_by_email(email_sender)] == [user["email"]]


def test_the_sweep_catches_changes_that_raise_no_booking_event(
    client, run_worker, adapters, watcher, db_execute
):
    create(client, watcher)
    # The slot frees without a booking event (e.g. an admin edit): only the sweep sees it.
    db_execute("UPDATE bookings SET status = 'cancelled', cancelled_by = 'business'")
    assert client.app.state.services.watch_notifier.check() == 1
    run_worker()
    assert len(told_by_telegram(adapters)) == 1


def test_an_elapsed_window_expires_quietly(client, run_worker, adapters, watcher, db_execute):
    create(client, watcher)
    db_execute("UPDATE slot_watches SET window_start = now() - interval '2 hours', "
               "window_end = now() - interval '1 hour'")
    assert client.app.state.services.watch_notifier.check() == 0
    assert client.get(WATCHES, headers=watcher["user"]["headers"]).json()[0]["status"] == "expired"
    assert not told_by_telegram(adapters)


def test_watch_sweep_is_scheduled(client):
    from datetime import timedelta

    from workers.jobs import build_jobs

    jobs = {job.name: job for job in build_jobs(client.app.state.services)}
    assert jobs["check_slot_watches"].interval == timedelta(minutes=5)


def test_with_an_https_site_telegram_has_a_button_instead_of_the_link(
    client, run_worker, adapters, email_sender, watcher, monkeypatch
):
    from core.config import settings

    monkeypatch.setattr(settings, "frontend_url", "https://on-time.by")
    create(client, watcher)
    free_up(client, run_worker, watcher["busy"])
    chat, text, buttons = adapters.telegram.keyboards[-1]
    assert chat == 7001 and "Освободилось" in text
    assert "http" not in text and "Успейте" not in text
    [[button]] = buttons
    assert button.text == "Записаться"
    assert button.url.startswith("https://on-time.by/book?org=")
    # The e-mail keeps the link.
    assert "https://on-time.by/book?org=" in told_by_email(email_sender)[0].html_body
