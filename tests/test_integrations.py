"""Phase 5 (5.5, 5.6, 5.7): Google Calendar, Viber, Telegram."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from urllib.parse import parse_qs, urlparse

from card_confirm import confirm_saved_card
from cryptography.fernet import Fernet

DAY = "2030-01-07"


def at(hour: int) -> str:
    return f"{DAY}T{hour:02d}:00:00+00:00"


def book_confirmed(client, setup, run_worker, hour: int = 10) -> dict:
    resp = client.post(
        "/api/v1/bookings",
        json={
            "customer_id": setup["customer"]["id"],
            "service_id": setup["service"]["id"],
            "personnel_id": setup["personnel"]["id"],
            "start": at(hour),
            "payment_type": "on_site",
        },
        headers=setup["tenant"]["headers"],
    )
    assert resp.status_code == 201, resp.text
    booking = resp.json()
    confirm_saved_card(client, booking["id"])
    run_worker()
    return booking


def enable_google(monkeypatch) -> str:
    from core.config import settings

    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "token_encryption_key", key)
    monkeypatch.setattr(settings, "google_client_id", "client-id")
    monkeypatch.setattr(settings, "google_client_secret", "client-secret")
    return key


def connect_google(client, user: dict, adapters) -> None:
    start = client.get("/api/v1/integrations/google/connect", headers=user["headers"])
    assert start.status_code == 200, start.text
    state = parse_qs(urlparse(start.json()["url"]).query)["state"][0]
    callback = client.get(
        f"/api/v1/integrations/google/callback?code=ok&state={state}", follow_redirects=False
    )
    assert callback.status_code == 303
    location = callback.headers["location"]
    assert "tab=calendar" in location
    assert "google=connected" in location
    assert adapters.google_api.events == {}


def test_connected_calendar_blocks_slots_and_a_failure_hides_that_master(
    client, booking_setup, adapters, monkeypatch, make_personnel, make_staff, make_service
):
    enable_google(monkeypatch)
    other_service = make_service(booking_setup["tenant"])
    other = make_personnel(booking_setup["tenant"], [other_service["id"]])
    staff = make_staff(booking_setup["tenant"], booking_setup["personnel"])
    connect_google(client, staff, adapters)
    adapters.google_api.calendar_events = [
        {
            "status": "confirmed",
            "summary": "private",
            "start": {"dateTime": f"{DAY}T10:00:00+00:00"},
            "end": {"dateTime": f"{DAY}T11:00:00+00:00"},
        }
    ]

    def starts(service_id: str, personnel_id: str) -> set[str]:
        resp = client.get(
            "/api/v1/availability",
            params={"service_id": service_id, "day": DAY},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert isinstance(body, list)
        assert "private" not in resp.text
        return {slot["start"][11:16] for slot in body if slot["personnel_id"] == personnel_id}

    own = booking_setup["personnel"]["id"]
    own_service = booking_setup["service"]["id"]
    assert "10:00" not in starts(own_service, own)
    assert "09:00" in starts(own_service, own)
    assert "10:00" in starts(other_service["id"], other["id"])

    adapters.google_api.calendar_down = True
    assert starts(own_service, own) == set()
    assert "10:00" in starts(other_service["id"], other["id"])


# ------------------------------------------------------------------ Google
def test_google_connect_needs_configuration(client, booking_setup):
    resp = client.get("/api/v1/integrations/google/connect", headers=booking_setup["tenant"]["headers"])
    assert resp.status_code == 409


def test_google_status_reports_unconfigured(client, booking_setup):
    headers = booking_setup["tenant"]["headers"]
    status = client.get("/api/v1/integrations/google/status", headers=headers).json()
    assert status == {"configured": False, "connected": False, "scope": "personal"}


def test_google_oauth_state_is_one_time_and_bound(client, booking_setup, adapters, monkeypatch):
    enable_google(monkeypatch)
    headers = booking_setup["tenant"]["headers"]
    url = client.get("/api/v1/integrations/google/connect", headers=headers).json()["url"]
    query = parse_qs(urlparse(url).query)
    assert query["scope"] == ["https://www.googleapis.com/auth/calendar.events"]
    assert query["access_type"] == ["offline"]
    state = query["state"][0]

    stolen = client.get(f"/api/v1/integrations/google/callback?code=ok&state={state}-x",
                        follow_redirects=False)
    assert stolen.status_code == 422
    first = client.get(f"/api/v1/integrations/google/callback?code=ok&state={state}",
                       follow_redirects=False)
    assert first.status_code == 303
    assert "tab=calendar" in first.headers["location"]
    assert "google=connected" in first.headers["location"]
    replay = client.get(f"/api/v1/integrations/google/callback?code=ok&state={state}",
                        follow_redirects=False)
    assert replay.status_code == 422  # the state was consumed

    status = client.get("/api/v1/integrations/google/status", headers=headers).json()
    # admin sees every master
    assert status == {"configured": True, "connected": True, "scope": "business"}


def test_google_syncs_insert_patch_delete(client, run_worker, booking_setup, adapters, monkeypatch,
                                          db_execute):
    enable_google(monkeypatch)
    connect_google(client, booking_setup["tenant"], adapters)
    booking = book_confirmed(client, booking_setup, run_worker)
    assert len(adapters.google_api.events) == 1
    event_id, event = next(iter(adapters.google_api.events.items()))
    assert "Ada Lovelace" in event["summary"]
    run_worker()  # redelivery must not duplicate
    assert len(adapters.google_api.events) == 1

    db_execute("UPDATE bookings SET starts_at = starts_at + interval '1 hour', "
               "ends_at = ends_at + interval '1 hour' WHERE id = :id", id=booking["id"])
    # reschedule through the API so the outbox event is written
    moved = client.post(
        f"/api/v1/bookings/{booking['id']}/reschedule",
        params={"start": f"{DAY}T13:00:00+00:00"},
        headers=booking_setup["tenant"]["headers"],
    )
    assert moved.status_code == 200, moved.text
    run_worker()
    assert adapters.google_api.events[event_id]["start"]["dateTime"].startswith(f"{DAY}T13:00")

    client.post(f"/api/v1/bookings/{booking['id']}/cancel", headers=booking_setup["tenant"]["headers"])
    run_worker()
    assert adapters.google_api.events == {}


def test_google_refreshes_an_expired_token(client, run_worker, booking_setup, adapters, monkeypatch,
                                           db_execute):
    enable_google(monkeypatch)
    connect_google(client, booking_setup["tenant"], adapters)
    db_execute("UPDATE google_oauth_tokens SET expires_at = now() - interval '1 minute'")
    book_confirmed(client, booking_setup, run_worker)
    assert adapters.google_api.events  # refreshed, then inserted
    assert any(op == "insert" and token == "access-2" for op, token, _ in adapters.google_api.log)


def test_google_invalid_grant_disconnects_and_notifies(client, run_worker, booking_setup, adapters,
                                                       monkeypatch, email_sender, db_execute):
    enable_google(monkeypatch)
    connect_google(client, booking_setup["tenant"], adapters)
    db_execute("UPDATE google_oauth_tokens SET expires_at = now() - interval '1 minute'")
    adapters.google_api.invalid_grant = True
    book_confirmed(client, booking_setup, run_worker)
    assert adapters.google_api.events == {}
    status = client.get("/api/v1/integrations/google/status",
                        headers=booking_setup["tenant"]["headers"]).json()
    assert status["connected"] is False
    assert "Google Calendar disconnected" in [m.subject for m in email_sender.sent_messages]
    # a second event must not mail again
    book_confirmed(client, booking_setup, run_worker, hour=12)
    assert [m.subject for m in email_sender.sent_messages].count("Google Calendar disconnected") == 1


def test_master_calendar_sees_only_own_bookings(client, run_worker, booking_setup, adapters,
                                                monkeypatch, make_personnel, make_staff, make_service):
    enable_google(monkeypatch)
    headers = booking_setup["tenant"]["headers"]
    other_service = make_service(booking_setup["tenant"])
    other = make_personnel(booking_setup["tenant"], [other_service["id"]])
    staff = make_staff(booking_setup["tenant"], booking_setup["personnel"])
    connect_google(client, staff, adapters)
    status = client.get("/api/v1/integrations/google/status", headers=staff["headers"]).json()
    assert status["scope"] == "personal"

    book_confirmed(client, booking_setup, run_worker)
    assert len(adapters.google_api.events) == 1
    other_booking = client.post(
        "/api/v1/bookings",
        json={"customer_id": booking_setup["customer"]["id"], "service_id": other_service["id"],
              "personnel_id": other["id"], "start": at(12), "payment_type": "on_site"},
        headers=headers,
    )
    assert other_booking.status_code == 201, other_booking.text
    confirm_saved_card(client, other_booking.json()["id"])
    run_worker()
    assert len(adapters.google_api.events) == 1  # the other master's booking is not mirrored


def test_google_customer_cannot_connect(client, make_customer_user, monkeypatch):
    enable_google(monkeypatch)
    user = make_customer_user()
    assert client.get("/api/v1/integrations/google/connect", headers=user["headers"]).status_code == 403


def test_google_disconnect(client, booking_setup, adapters, monkeypatch):
    enable_google(monkeypatch)
    connect_google(client, booking_setup["tenant"], adapters)
    headers = booking_setup["tenant"]["headers"]
    assert client.delete("/api/v1/integrations/google", headers=headers).status_code == 204
    assert client.get("/api/v1/integrations/google/status", headers=headers).json()["connected"] is False


# ------------------------------------------------------------------ Viber
def viber_body(payload: dict, token: str = "viber-token") -> tuple[bytes, str]:
    raw = json.dumps(payload).encode()
    signature = hmac.new(token.encode(), raw, hashlib.sha256).hexdigest()
    return raw, signature


def viber_context(deep_link: str) -> str:
    match = re.search(r"context=([\w\-]+)", deep_link)
    assert match is not None
    return match.group(1)


def test_viber_link_and_notification_fallback(client, run_worker, booking_setup, adapters,
                                              monkeypatch, email_sender, make_customer_user):
    from core.config import settings

    monkeypatch.setattr(settings, "viber_auth_token", "viber-token")
    monkeypatch.setattr(settings, "viber_bot_uri", "ontime")
    customer = make_customer_user(email=booking_setup["customer"]["email"])
    # the registered user and the tenant's client share the e-mail but not the profile;
    # link the tenant client through its own account instead
    del customer

    user = make_customer_user()
    link = client.post("/api/v1/notifications/viber/link", headers=user["headers"])
    assert link.status_code == 200, link.text
    token = viber_context(link.json()["deep_link"])

    raw, signature = viber_body(
        {"event": "conversation_started", "context": token, "user": {"id": "viber-user-1"}}
    )
    bad = client.post("/api/v1/webhooks/viber", content=raw, headers={"x-viber-content-signature": "nope"})
    assert bad.status_code == 403
    ok = client.post("/api/v1/webhooks/viber", content=raw,
                     headers={"x-viber-content-signature": signature})
    assert ok.status_code == 200

    prefs = client.get("/api/v1/notifications/preferences", headers=user["headers"]).json()
    assert prefs["viber_linked"] is True

    # a booking for THIS customer goes to Viber, not e-mail
    client.app.state.services["customers"].ensure_linked(
        booking_setup["organization"]["id"], user["user"]["customer_id"]
    )
    resp = client.post(
        "/api/v1/bookings",
        json={"customer_id": user["user"]["customer_id"], "service_id": booking_setup["service"]["id"],
              "personnel_id": booking_setup["personnel"]["id"], "start": at(14),
              "payment_type": "on_site"},
        headers=user["headers"],
    )
    assert resp.status_code == 201, resp.text
    before = len(email_sender.sent_messages)
    run_worker()
    assert adapters.viber.sent and adapters.viber.sent[-1][0] == "viber-user-1"
    assert len(email_sender.sent_messages) == before  # Viber succeeded: no e-mail
    run_worker()
    assert len(adapters.viber.sent) == 1  # redelivery is a no-op


def test_viber_failure_falls_back_to_email(client, run_worker, booking_setup, adapters, monkeypatch,
                                           email_sender, make_customer_user):
    from core.config import settings

    monkeypatch.setattr(settings, "viber_auth_token", "viber-token")
    monkeypatch.setattr(settings, "viber_bot_uri", "ontime")
    user = make_customer_user()
    token = viber_context(
        client.post("/api/v1/notifications/viber/link", headers=user["headers"]).json()["deep_link"]
    )
    raw, signature = viber_body(
        {"event": "conversation_started", "context": token, "user": {"id": "viber-user-2"}}
    )
    client.post("/api/v1/webhooks/viber", content=raw, headers={"x-viber-content-signature": signature})
    adapters.viber.fail = True
    before = len(email_sender.sent_messages)
    client.post(
        "/api/v1/bookings",
        json={"customer_id": user["user"]["customer_id"], "service_id": booking_setup["service"]["id"],
              "personnel_id": booking_setup["personnel"]["id"], "start": at(15),
              "payment_type": "on_site"},
        headers=user["headers"],
    )
    run_worker()
    assert len(email_sender.sent_messages) == before + 1


def test_notification_preferences_opt_out(client, make_customer_user):
    user = make_customer_user()
    resp = client.put(
        "/api/v1/notifications/preferences",
        json={"email_enabled": False, "viber_enabled": False},
        headers=user["headers"],
    )
    assert resp.status_code == 200
    assert resp.json()["email_enabled"] is False
    assert client.get("/api/v1/notifications/preferences").status_code == 401


def test_viber_unsubscribe(client, monkeypatch, make_customer_user):
    from core.config import settings

    monkeypatch.setattr(settings, "viber_auth_token", "viber-token")
    monkeypatch.setattr(settings, "viber_bot_uri", "ontime")
    user = make_customer_user()
    token = viber_context(
        client.post("/api/v1/notifications/viber/link", headers=user["headers"]).json()["deep_link"]
    )
    raw, signature = viber_body(
        {"event": "conversation_started", "context": token, "user": {"id": "viber-user-3"}}
    )
    client.post("/api/v1/webhooks/viber", content=raw, headers={"x-viber-content-signature": signature})
    raw, signature = viber_body({"event": "unsubscribed", "user_id": "viber-user-3"})
    client.post("/api/v1/webhooks/viber", content=raw, headers={"x-viber-content-signature": signature})
    prefs = client.get("/api/v1/notifications/preferences", headers=user["headers"]).json()
    assert prefs["viber_linked"] is False


def test_viber_link_token_expires(client, monkeypatch, make_customer_user, db_execute):
    from core.config import settings

    monkeypatch.setattr(settings, "viber_auth_token", "viber-token")
    monkeypatch.setattr(settings, "viber_bot_uri", "ontime")
    user = make_customer_user()
    link = client.post("/api/v1/notifications/viber/link", headers=user["headers"]).json()
    token = viber_context(link["deep_link"])
    db_execute("UPDATE viber_link_tokens SET expires_at = now() - interval '1 minute' WHERE token = :t",
               t=token)
    raw, signature = viber_body(
        {"event": "conversation_started", "context": token, "user": {"id": "late"}}
    )
    client.post("/api/v1/webhooks/viber", content=raw, headers={"x-viber-content-signature": signature})
    prefs = client.get("/api/v1/notifications/preferences", headers=user["headers"]).json()
    assert prefs["viber_linked"] is False


# ------------------------------------------------------------------ Telegram
def test_telegram_routes_replies(client, adapters, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "telegram_webhook_secret", "tg-secret")
    monkeypatch.setattr(settings, "telegram_admin_chat_id", "100")
    headers = {"x-telegram-bot-api-secret-token": "tg-secret"}

    refused = client.post("/api/v1/webhooks/telegram", json={"message": {}}, headers={})
    assert refused.status_code == 403

    client.post(
        "/api/v1/webhooks/telegram",
        json={"message": {"message_id": 7, "chat": {"id": 555}, "text": "help"}},
        headers=headers,
    )
    assert adapters.telegram.forwarded == [("100", 555, 7)]
    copy_id = adapters.telegram._next
    client.post(
        "/api/v1/webhooks/telegram",
        json={"message": {"message_id": 8, "chat": {"id": 100}, "text": "on it",
                          "reply_to_message": {"message_id": copy_id}}},
        headers=headers,
    )
    assert adapters.telegram.sent == [(555, "on it")]


def test_telegram_reply_without_thread_is_ignored(client, adapters, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "telegram_webhook_secret", "tg-secret")
    monkeypatch.setattr(settings, "telegram_admin_chat_id", "100")
    client.post(
        "/api/v1/webhooks/telegram",
        json={"message": {"message_id": 1, "chat": {"id": 100}, "text": "hello"}},
        headers={"x-telegram-bot-api-secret-token": "tg-secret"},
    )
    assert adapters.telegram.sent == []

