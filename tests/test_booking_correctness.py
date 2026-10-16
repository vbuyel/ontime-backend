"""Phase 2: booking correctness (steps 2.1 - 2.9)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from typing import Any

from card_confirm import confirm_saved_card
from fakes import BUSINESS_DETAILS

DAY = "2030-01-07"  # a Monday
SUNDAY = "2030-01-13"


def at(hour: int, minute: int = 0, day: str = DAY) -> str:
    return f"{day}T{hour:02d}:{minute:02d}:00+00:00"


def book(client: Any, setup: dict, start: str, headers: dict | None = None):
    return client.post(
        "/api/v1/bookings",
        json={
            "customer_id": setup["customer"]["id"],
            "service_id": setup["service"]["id"],
            "personnel_id": setup["personnel"]["id"],
            "start": start,
            "payment_type": "on_site",
        },
        headers=headers,
    )


def reschedule(client: Any, booking_id: str, start: str):
    return client.post(f"/api/v1/bookings/{booking_id}/reschedule", params={"start": start})


def slots(client: Any, service_id: str, day: str) -> list[dict]:
    resp = client.get("/api/v1/availability", params={"service_id": service_id, "day": day})
    assert resp.status_code == 200, resp.text
    return resp.json()


def utc(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def starts_utc(items: list[dict]) -> list[datetime]:
    return [utc(s["start"]) for s in items]


# ======================================================================= 2.1
def test_invalid_uuid_is_422_not_500(client, booking_setup):
    assert client.get("/api/v1/availability", params={"service_id": "x", "day": DAY}).status_code == 422
    assert client.get("/api/v1/personnel", params={"organization_id": "x"}).status_code == 422
    assert client.get("/api/v1/services", params={"organization_id": "x"}).status_code == 422
    assert client.get("/api/v1/bookings/not-a-uuid").status_code == 422
    assert client.get("/api/v1/organizations/not-a-uuid").status_code == 422
    resp = client.post(
        "/api/v1/personnel",
        json={
            "organization_id": booking_setup["organization"]["id"],
            "name": "M",
            "service_ids": ["not-a-uuid"],
        },
    )
    assert resp.status_code == 422


def test_concurrent_reschedule_into_one_slot_yields_one_winner(client, booking_setup):
    first = book(client, booking_setup, at(10)).json()
    second = book(client, booking_setup, at(12)).json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(lambda b: reschedule(client, b["id"], at(14)), [first, second])
        )

    assert sorted(r.status_code for r in results) == [200, 409]


# ======================================================================= 2.2
def test_booking_in_the_past_is_422(client, booking_setup):
    yesterday = (datetime.now(UTC) - timedelta(days=1)).replace(microsecond=0).isoformat()
    assert book(client, booking_setup, yesterday).status_code == 422


def test_inactive_service_cannot_be_booked_and_has_no_slots(
    client, booking_setup, db_execute
):
    db_execute("UPDATE services SET active = false WHERE id = :id", id=booking_setup["service"]["id"])
    assert book(client, booking_setup, at(10)).status_code == 422
    assert slots(client, booking_setup["service"]["id"], DAY) == []


def test_slots_of_today_are_never_in_the_past(client, booking_setup):
    today = datetime.now(UTC).date().isoformat()
    now = datetime.now(UTC)
    for item in slots(client, booking_setup["service"]["id"], today):
        assert utc(item["start"]) >= now


def test_min_lead_time_hides_near_slots_and_rejects_them(client, booking_setup):
    org_id = booking_setup["organization"]["id"]
    headers = booking_setup["tenant"]["headers"]
    thirty_days = 60 * 24 * 30
    resp = client.patch(
        f"/api/v1/organizations/{org_id}/settings", json={"min_lead_minutes": thirty_days}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["min_lead_minutes"] == thirty_days

    soon = (datetime.now(UTC) + timedelta(days=10)).replace(microsecond=0)
    day = soon.date().isoformat()
    assert slots(client, booking_setup["service"]["id"], day) == []
    assert book(client, booking_setup, soon.isoformat()).status_code == 422


def test_reschedule_outside_working_hours_or_on_a_day_off_conflicts(client, booking_setup):
    booking = book(client, booking_setup, at(10)).json()
    assert reschedule(client, booking["id"], at(3)).status_code == 409
    assert reschedule(client, booking["id"], at(16, 30)).status_code == 409  # ends 17:30
    assert reschedule(client, booking["id"], at(10, day=SUNDAY)).status_code == 409
    assert reschedule(client, booking["id"], at(15)).status_code == 200


def test_reschedule_into_the_past_is_422(client, booking_setup):
    booking = book(client, booking_setup, at(10)).json()
    assert reschedule(client, booking["id"], "2001-01-01T10:00:00+00:00").status_code == 422


def test_reschedule_fails_when_master_no_longer_offers_the_service(
    client, booking_setup, db_execute
):
    booking = book(client, booking_setup, at(10)).json()
    db_execute("DELETE FROM personnel_services WHERE personnel_id = :p", p=booking_setup["personnel"]["id"])
    assert reschedule(client, booking["id"], at(14)).status_code == 409


# ======================================================================= 2.3
def test_slots_follow_the_organization_timezone(
    client, make_tenant, make_service, make_personnel
):
    tenant = make_tenant(timezone="America/New_York")
    service = make_service(tenant)
    make_personnel(tenant, [service["id"]], time(9, 0), time(17, 0))

    summer = slots(client, service["id"], "2030-07-01")
    winter = slots(client, service["id"], "2030-01-07")
    assert utc(summer[0]["start"]) == datetime(2030, 7, 1, 13, 0, tzinfo=UTC)
    assert utc(winter[0]["start"]) == datetime(2030, 1, 7, 14, 0, tzinfo=UTC)
    # The API reports the organization's offset, not UTC.
    assert summer[0]["start"].endswith("-04:00")
    assert winter[0]["start"].endswith("-05:00")


def test_booking_uses_the_local_day(client, make_tenant, make_service, make_personnel, make_customer):
    tenant = make_tenant(timezone="America/New_York")
    service = make_service(tenant)
    master = make_personnel(tenant, [service["id"]], time(9, 0), time(17, 0))
    customer = make_customer(tenant)
    setup = {"service": service, "personnel": master, "customer": customer}
    # 13:00Z on a winter Monday is 08:00 local -> before the 09:00 opening.
    assert book(client, setup, "2030-01-07T13:00:00+00:00", tenant["headers"]).status_code == 409
    assert book(client, setup, "2030-01-07T14:00:00+00:00", tenant["headers"]).status_code == 201


def test_dst_transition_day_has_no_duplicate_or_missing_slots(
    client, make_tenant, make_service, make_personnel
):
    tenant = make_tenant(timezone="America/New_York")
    service = make_service(tenant)
    master = make_personnel(tenant, [service["id"]])
    # 2030-03-10 (Sunday) is the US spring-forward day (02:00 -> 03:00).
    resp = client.post(
        f"/api/v1/personnel/{master['id']}/schedule-exceptions",
        json={"day": "2030-03-10", "unavailable": False, "work_start": "01:00", "work_end": "05:00"},
        headers=tenant["headers"],
    )
    assert resp.status_code == 201, resp.text

    found = starts_utc(slots(client, service["id"], "2030-03-10"))
    assert len(found) == len(set(found))
    # 01:00 EST .. 05:00 EDT is only 3 real hours (06:00Z-09:00Z): with a 60-minute
    # service and a 15-minute step the last start is 08:00Z - nine evenly spaced slots.
    assert found == [datetime(2030, 3, 10, 6, 0, tzinfo=UTC) + timedelta(minutes=15 * i) for i in range(9)]


def test_invalid_organization_timezone_is_rejected(client):
    resp = client.post(
        "/api/v1/auth/register/business",
        json={
            **BUSINESS_DETAILS,
            "organization_name": "tz",
            "timezone": "Mars/Olympus",
            "email": "tz@example.com",
            "password": "CorrectHorse123!",
        },
    )
    assert resp.status_code == 422


# ======================================================================= 2.4
def test_slot_step_defaults_to_15_minutes(client, make_tenant, make_service, make_personnel):
    tenant = make_tenant()
    service = make_service(tenant, duration_minutes=20)
    make_personnel(tenant, [service["id"]])
    found = [s["start"][11:16] for s in slots(client, service["id"], DAY)]
    assert found[:3] == ["09:00", "09:15", "09:30"]


def test_slot_step_is_configurable_and_validated(client, booking_setup):
    org_id = booking_setup["organization"]["id"]
    headers = booking_setup["tenant"]["headers"]
    url = f"/api/v1/organizations/{org_id}/settings"
    assert client.patch(url, json={"slot_step_minutes": 7}, headers=headers).status_code == 422
    assert client.patch(url, json={"slot_step_minutes": 30}, headers=headers).status_code == 200
    found = [s["start"][11:16] for s in slots(client, booking_setup["service"]["id"], DAY)]
    assert found[:3] == ["09:00", "09:30", "10:00"]


def test_organization_settings_are_admin_and_tenant_scoped(
    client, anonymous_client, booking_setup, make_tenant
):
    org_id = booking_setup["organization"]["id"]
    other = make_tenant()
    url = f"/api/v1/organizations/{org_id}/settings"
    assert client.patch(url, json={"slot_step_minutes": 30}, headers=other["headers"]).status_code == 404
    assert anonymous_client.patch(url, json={"slot_step_minutes": 30}).status_code == 401


# ======================================================================= 2.5
def test_working_hours_can_be_replaced_and_deleted(client, booking_setup):
    headers = booking_setup["tenant"]["headers"]
    master_id = booking_setup["personnel"]["id"]
    url = f"/api/v1/personnel/{master_id}/working-hours"

    listed = client.get(url, headers=headers).json()
    assert [h["weekday"] for h in listed] == [0, 1, 2, 3, 4]

    # Only Sunday, 10:00-12:00.
    resp = client.put(
        url, json={"hours": [{"weekday": 6, "work_start": "10:00", "work_end": "12:00"}]}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert [h["weekday"] for h in resp.json()] == [6]
    assert slots(client, booking_setup["service"]["id"], DAY) == []
    assert [s["start"][11:16] for s in slots(client, booking_setup["service"]["id"], SUNDAY)] == [
        "10:00", "10:15", "10:30", "10:45", "11:00"
    ]

    entry = resp.json()[0]
    assert client.delete(f"{url}/{entry['id']}", headers=headers).status_code == 204
    assert client.get(url, headers=headers).json() == []
    assert client.delete(f"{url}/{entry['id']}", headers=headers).status_code == 404


def test_working_hours_validation_and_scope(client, booking_setup, make_tenant):
    master_id = booking_setup["personnel"]["id"]
    url = f"/api/v1/personnel/{master_id}/working-hours"
    headers = booking_setup["tenant"]["headers"]
    bad_range = {"hours": [{"weekday": 1, "work_start": "12:00", "work_end": "10:00"}]}
    assert client.put(url, json=bad_range, headers=headers).status_code == 422
    duplicate = {"hours": [{"weekday": 1, "work_start": "09:00", "work_end": "10:00"}] * 2}
    assert client.put(url, json=duplicate, headers=headers).status_code == 422
    foreign = make_tenant()["headers"]
    assert client.get(url, headers=foreign).status_code == 404
    assert client.put(url, json={"hours": []}, headers=foreign).status_code == 404


def test_unavailable_exception_removes_the_master_for_that_day(client, booking_setup):
    headers = booking_setup["tenant"]["headers"]
    master_id = booking_setup["personnel"]["id"]
    url = f"/api/v1/personnel/{master_id}/schedule-exceptions"
    assert slots(client, booking_setup["service"]["id"], DAY)

    created = client.post(url, json={"day": DAY, "unavailable": True}, headers=headers)
    assert created.status_code == 201, created.text
    assert slots(client, booking_setup["service"]["id"], DAY) == []
    assert book(client, booking_setup, at(10)).status_code == 409
    # Other days are unaffected.
    assert slots(client, booking_setup["service"]["id"], "2030-01-08")

    listed = client.get(url, headers=headers).json()
    assert [e["day"] for e in listed] == [DAY]
    assert client.delete(f"{url}/{created.json()['id']}", headers=headers).status_code == 204
    assert slots(client, booking_setup["service"]["id"], DAY)


def test_exception_hours_override_the_weekly_schedule(client, booking_setup):
    headers = booking_setup["tenant"]["headers"]
    master_id = booking_setup["personnel"]["id"]
    resp = client.post(
        f"/api/v1/personnel/{master_id}/schedule-exceptions",
        json={"day": DAY, "unavailable": False, "work_start": "13:00", "work_end": "15:00"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    found = [s["start"][11:16] for s in slots(client, booking_setup["service"]["id"], DAY)]
    assert found == ["13:00", "13:15", "13:30", "13:45", "14:00"]
    # An exception also opens a normally closed day.
    client.post(
        f"/api/v1/personnel/{master_id}/schedule-exceptions",
        json={"day": SUNDAY, "unavailable": False, "work_start": "10:00", "work_end": "11:00"},
        headers=headers,
    )
    assert [s["start"][11:16] for s in slots(client, booking_setup["service"]["id"], SUNDAY)] == ["10:00"]


def test_exception_is_replaced_per_day_and_validated(client, booking_setup):
    headers = booking_setup["tenant"]["headers"]
    url = f"/api/v1/personnel/{booking_setup['personnel']['id']}/schedule-exceptions"
    assert client.post(url, json={"day": DAY, "unavailable": False}, headers=headers).status_code == 422
    assert client.post(
        url, json={"day": DAY, "unavailable": True, "work_start": "09:00"}, headers=headers
    ).status_code == 422
    assert client.post(url, json={"day": DAY, "unavailable": True}, headers=headers).status_code == 201
    assert client.post(url, json={"day": DAY, "unavailable": True}, headers=headers).status_code == 201
    assert len(client.get(url, headers=headers).json()) == 1


def test_exception_with_active_bookings_is_rejected(client, booking_setup):
    headers = booking_setup["tenant"]["headers"]
    url = f"/api/v1/personnel/{booking_setup['personnel']['id']}/schedule-exceptions"
    booking = book(client, booking_setup, at(10)).json()

    assert client.post(url, json={"day": DAY, "unavailable": True}, headers=headers).status_code == 409
    outside = {"day": DAY, "unavailable": False, "work_start": "13:00", "work_end": "17:00"}
    assert client.post(url, json=outside, headers=headers).status_code == 409
    covering = {"day": DAY, "unavailable": False, "work_start": "09:00", "work_end": "12:00"}
    assert client.post(url, json=covering, headers=headers).status_code == 201

    client.post(f"/api/v1/bookings/{booking['id']}/cancel")
    assert client.post(url, json={"day": DAY, "unavailable": True}, headers=headers).status_code == 201


# ======================================================================= 2.6
def test_confirmation_window_is_ninety_percent_of_the_lead():
    from services.bookings.service import confirmation_deadline

    now = datetime(2030, 1, 1, tzinfo=UTC)
    start = now + timedelta(minutes=100)
    # (start - now) * 0.9 = 90 minutes. The admin's deadline is now + that window.
    assert confirmation_deadline(now, start) == now + timedelta(minutes=90)
    assert confirmation_deadline(now, now + timedelta(hours=10)) == now + timedelta(hours=9)


def test_create_returns_the_moscow_confirmation_deadline(client, booking_setup):
    body = book(client, booking_setup, at(10)).json()
    assert body["status"] == "held"
    start = datetime.fromisoformat(body["start"]).astimezone(UTC)
    held_until = datetime.fromisoformat(body["held_until"]).astimezone(UTC)
    now = datetime.now(UTC)
    # deadline = start - 0.1 * (start - now), i.e. 90% of the lead has been granted.
    ratio = (start - held_until).total_seconds() / (start - now).total_seconds()
    assert 0.09 < ratio < 0.11
    msk = datetime.fromisoformat(body["confirm_until_msk"])
    assert msk.utcoffset() == timedelta(hours=3)
    assert msk.astimezone(UTC) == held_until
    fetched = client.get(f"/api/v1/bookings/{body['id']}").json()
    assert fetched["held_until"] == body["held_until"]
    assert fetched["confirm_until_msk"] == body["confirm_until_msk"]


def test_expired_hold_does_not_block_a_new_booking(
    client, booking_setup, expire_hold, db_query
):
    stale = book(client, booking_setup, at(10)).json()
    assert book(client, booking_setup, at(10)).status_code == 409  # live hold blocks

    expire_hold(stale["id"])
    # Availability already ignores it ...
    assert f"{DAY}T10:00" in {s["start"][:16] for s in slots(client, booking_setup["service"]["id"], DAY)}
    # ... and a new client gets the slot with no background job having run.
    assert book(client, booking_setup, at(10)).status_code == 201

    cancelled = client.get(f"/api/v1/bookings/{stale['id']}").json()
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancelled_by"] == "system"
    assert cancelled["cancellation_reason"] == "confirmation_timeout"
    events = db_query(
        "SELECT event_type FROM domain_outbox WHERE aggregate_id = :id", id=stale["id"]
    )
    assert ("booking.cancelled",) in [tuple(e) for e in events]


def test_reschedule_into_a_slot_held_by_an_expired_hold(client, booking_setup, expire_hold):
    stale = book(client, booking_setup, at(10)).json()
    mover = book(client, booking_setup, at(14)).json()
    expire_hold(stale["id"])
    assert reschedule(client, mover["id"], at(10)).status_code == 200
    assert client.get(f"/api/v1/bookings/{stale['id']}").json()["status"] == "cancelled"


def test_confirming_after_the_window_is_409_and_cancels(
    client, booking_setup, expire_hold
):
    booking = book(client, booking_setup, at(10)).json()
    expire_hold(booking["id"])
    resp = client.post(f"/api/v1/bookings/{booking['id']}/status/confirmed")
    assert resp.status_code == 409
    body = client.get(f"/api/v1/bookings/{booking['id']}").json()
    assert body["status"] == "cancelled"
    assert body["cancellation_reason"] == "confirmation_timeout"


def test_rescheduling_an_expired_hold_is_409(client, booking_setup, expire_hold):
    booking = book(client, booking_setup, at(10)).json()
    expire_hold(booking["id"])
    assert reschedule(client, booking["id"], at(14)).status_code == 409


def test_confirmed_booking_has_no_expiry(client, booking_setup, db_execute):
    booking = book(client, booking_setup, at(10)).json()
    confirm_saved_card(client, booking["id"])
    assert client.get(f"/api/v1/bookings/{booking['id']}").json()["status"] == "confirmed"
    db_execute("UPDATE bookings SET held_until = now() - interval '1 hour'")
    assert book(client, booking_setup, at(10)).status_code == 409


def test_expired_status_is_not_a_manual_target(client, booking_setup):
    booking = book(client, booking_setup, at(10)).json()
    assert client.post(f"/api/v1/bookings/{booking['id']}/status/expired").status_code == 422


# ======================================================================= 2.7
def test_completed_and_no_show_need_the_visit_to_have_started(client, booking_setup):
    booking = book(client, booking_setup, at(10)).json()
    url = f"/api/v1/bookings/{booking['id']}/status"
    confirm_saved_card(client, booking["id"])
    assert client.post(f"{url}/completed").status_code == 409
    assert client.post(f"{url}/no_show").status_code == 409
    assert client.get(f"/api/v1/bookings/{booking['id']}").json()["status"] == "confirmed"


def test_no_show_after_start(client, booking_setup, start_booking_now):
    booking = book(client, booking_setup, at(10)).json()
    url = f"/api/v1/bookings/{booking['id']}/status"
    confirm_saved_card(client, booking["id"])
    start_booking_now(booking["id"])
    resp = client.post(f"{url}/no_show")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "no_show"
    # terminal
    assert client.post(f"{url}/completed").status_code == 409
    assert client.post(f"{url}/cancelled").status_code == 409


def test_no_show_requires_confirmed(client, booking_setup, start_booking_now):
    booking = book(client, booking_setup, at(10)).json()
    start_booking_now(booking["id"])
    assert client.post(f"/api/v1/bookings/{booking['id']}/status/no_show").status_code == 409


def test_no_show_frees_the_slot(client, booking_setup, start_booking_now):
    booking = book(client, booking_setup, at(10)).json()
    confirm_saved_card(client, booking["id"])
    start_booking_now(booking["id"])
    client.post(f"/api/v1/bookings/{booking['id']}/status/no_show")
    assert book(client, booking_setup, at(10)).status_code == 201


def test_transition_table_is_the_single_source_of_truth():
    from services.bookings.models import ALLOWED_TRANSITIONS, STARTED_ONLY, BookingStatus

    assert ALLOWED_TRANSITIONS[BookingStatus.NO_SHOW] == {BookingStatus.CONFIRMED}
    assert {BookingStatus.COMPLETED, BookingStatus.NO_SHOW} == STARTED_ONLY
    assert BookingStatus.HELD not in ALLOWED_TRANSITIONS
    assert BookingStatus.EXPIRED not in ALLOWED_TRANSITIONS


def test_staff_can_mark_no_show(
    client, make_tenant, make_service, make_personnel, make_customer, make_staff, start_booking_now
):
    tenant = make_tenant()
    service = make_service(tenant)
    master = make_personnel(tenant, [service["id"]])
    customer = make_customer(tenant)
    staff = make_staff(tenant, master)
    setup = {"service": service, "personnel": master, "customer": customer}
    booking = book(client, setup, at(10), tenant["headers"]).json()
    url = f"/api/v1/bookings/{booking['id']}/status"
    confirm_saved_card(client, booking["id"], headers=tenant["headers"])
    start_booking_now(booking["id"])
    assert client.post(f"{url}/no_show", headers=staff["headers"]).status_code == 200


# ======================================================================= 2.8
def test_cancel_endpoint_records_who_when_and_why(client, booking_setup, db_query):
    booking = book(client, booking_setup, at(10)).json()
    resp = client.post(f"/api/v1/bookings/{booking['id']}/cancel", json={"reason": "changed my mind"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "cancelled"
    assert body["cancelled_by"] == "business"
    assert body["cancellation_reason"] == "changed my mind"
    assert body["cancelled_at"] is not None

    events = db_query("SELECT event_type FROM domain_outbox WHERE aggregate_id = :id", id=booking["id"])
    assert ("booking.cancelled",) in [tuple(e) for e in events]
    # the slot is free again
    assert book(client, booking_setup, at(10)).status_code == 201


def test_cancel_without_a_body_and_twice(client, booking_setup):
    booking = book(client, booking_setup, at(10)).json()
    url = f"/api/v1/bookings/{booking['id']}/cancel"
    assert client.post(url).status_code == 200
    assert client.post(url).status_code == 409


def test_customer_cancellation_is_attributed_to_the_customer(
    client, booking_setup, make_customer_user
):
    cu = make_customer_user()
    own = client.post(
        "/api/v1/bookings",
        json={
            "customer_id": cu["user"]["customer_id"],
            "service_id": booking_setup["service"]["id"],
            "personnel_id": booking_setup["personnel"]["id"],
            "start": at(10),
            "payment_type": "on_site",
        },
        headers=cu["headers"],
    ).json()
    resp = client.delete(f"/api/v1/bookings/{own['id']}", headers=cu["headers"])
    assert resp.status_code == 204
    kept = client.get(f"/api/v1/bookings/{own['id']}", headers=cu["headers"]).json()
    assert kept["status"] == "cancelled"
    assert kept["cancelled_by"] == "customer"


def test_status_route_also_records_cancellation_metadata(client, booking_setup):
    booking = book(client, booking_setup, at(10)).json()
    body = client.post(f"/api/v1/bookings/{booking['id']}/status/cancelled").json()
    assert body["cancelled_by"] == "business"
    assert body["cancelled_at"] is not None


def test_staff_cannot_cancel(client, make_tenant, make_service, make_personnel, make_customer, make_staff):
    tenant = make_tenant()
    service = make_service(tenant)
    master = make_personnel(tenant, [service["id"]])
    customer = make_customer(tenant)
    staff = make_staff(tenant, master)
    setup = {"service": service, "personnel": master, "customer": customer}
    booking = book(client, setup, at(10), tenant["headers"]).json()
    url = f"/api/v1/bookings/{booking['id']}"
    assert client.post(f"{url}/cancel", headers=staff["headers"]).status_code == 403
    assert client.delete(url, headers=staff["headers"]).status_code == 403


# ======================================================================= 2.9
def _email_to(sender: Any, address: str, fragment: str) -> Any:
    for message in reversed(sender.sent_messages):
        if message.to_email == address and fragment in message.subject:
            return message
    raise AssertionError(f"no '{fragment}' e-mail to {address}")


def test_held_email_is_not_a_confirmation_and_has_real_data(
    client, email_sender, make_tenant, make_service, make_personnel, make_customer
):
    tenant = make_tenant(timezone="America/New_York")
    service = make_service(tenant, name="Deluxe <b>Cut</b>")
    master = make_personnel(tenant, [service["id"]], name="Maria & Co")
    customer = make_customer(tenant, first_name="<i>Ada</i>", email="ada@example.com")
    setup = {"service": service, "personnel": master, "customer": customer}

    # 13:00Z in July == 09:00 in New York (EDT)
    resp = book(client, setup, "2030-07-01T13:00:00+00:00", tenant["headers"])
    assert resp.status_code == 201, resp.text

    message = _email_to(email_sender, "ada@example.com", "Held")
    body = message.html_body
    assert "Awaiting Confirmation" in body and "Booking Confirmed" not in body
    assert "Deluxe &lt;b&gt;Cut&lt;/b&gt;" in body  # service name, escaped
    assert "Maria &amp; Co" in body  # master name, not a UUID
    assert "2030-07-01" in body and "09:00 EDT" in body  # local time
    assert "&lt;i&gt;Ada&lt;/i&gt;" in body and "<i>Ada</i>" not in body
    assert service["id"] not in body and master["id"] not in body


def test_confirmation_and_reschedule_emails_use_local_time(
    client, email_sender, make_tenant, make_service, make_personnel, make_customer
):
    tenant = make_tenant(timezone="America/New_York")
    service = make_service(tenant, name="Cut")
    master = make_personnel(tenant, [service["id"]], name="Maria")
    customer = make_customer(tenant, email="bob@example.com")
    setup = {"service": service, "personnel": master, "customer": customer}
    booking = book(client, setup, "2030-07-01T13:00:00+00:00", tenant["headers"]).json()

    confirm_saved_card(client, booking["id"], headers=tenant["headers"])
    confirmed = _email_to(email_sender, "bob@example.com", "Confirmed")
    assert "Booking Confirmed" in confirmed.html_body and "09:00 EDT" in confirmed.html_body

    client.post(
        f"/api/v1/bookings/{booking['id']}/reschedule",
        params={"start": "2030-07-01T15:00:00+00:00"},
        headers=tenant["headers"],
    )
    moved = _email_to(email_sender, "bob@example.com", "Rescheduled")
    assert "11:00 EDT" in moved.html_body


def test_email_rendering_escapes_and_does_not_reinterpret_values():
    from services.email.models import EmailTemplate
    from services.email.ports import EmailSender
    from services.email.service import EmailService

    class Sender(EmailSender):
        def __init__(self) -> None:
            self.sent: list[Any] = []

        def send(self, message: Any) -> bool:
            self.sent.append(message)
            return True

    sender = Sender()
    EmailService(sender).send_booking_notification(
        "x@example.com",
        {"customer_name": '<a href="x">{service_name}</a>', "service_name": "Cut"},
        EmailTemplate.BOOKING_HELD,
    )
    html = sender.sent[0].html_body
    assert '<a href="x">' not in html
    assert "&lt;a href=&quot;x&quot;&gt;{service_name}&lt;/a&gt;" in html  # value not re-scanned