"""Characterization tests for the current booking behaviour (create / transition /
reschedule / conflict). They pin down today's semantics so later phases can
change them deliberately."""
from __future__ import annotations

from typing import Any

from card_confirm import confirm_saved_card

DAY = "2030-01-07"


def at(hour: int, minute: int = 0) -> str:
    return f"{DAY}T{hour:02d}:{minute:02d}:00+00:00"


def create_booking(client: Any, setup: dict, start: str):
    return client.post(
        "/api/v1/bookings",
        json={
            "customer_id": setup["customer"]["id"],
            "service_id": setup["service"]["id"],
            "personnel_id": setup["personnel"]["id"],
            "start": start,
            "payment_type": "on_site",
        },
    )


# ---------------------------------------------------------------- create
def test_create_booking_starts_held_and_computes_end(client, booking_setup):
    resp = create_booking(client, booking_setup, at(10))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "held"
    assert body["organization_id"] == booking_setup["organization"]["id"]
    assert body["start"].startswith(f"{DAY}T10:00:00")
    assert body["end"].startswith(f"{DAY}T11:00:00")  # 60-minute service

    fetched = client.get(f"/api/v1/bookings/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]


def test_create_booking_outside_working_hours_conflicts(client, booking_setup):
    assert create_booking(client, booking_setup, at(7)).status_code == 409
    assert create_booking(client, booking_setup, at(16, 30)).status_code == 409  # ends 17:30


def test_create_booking_requires_timezone(client, booking_setup):
    resp = create_booking(client, booking_setup, f"{DAY}T10:00:00")
    assert resp.status_code == 422


def test_create_booking_unknown_entities_return_404(client, booking_setup):
    missing = "00000000-0000-0000-0000-000000000000"
    resp = client.post(
        "/api/v1/bookings",
        json={
            "customer_id": missing,
            "service_id": booking_setup["service"]["id"],
            "personnel_id": booking_setup["personnel"]["id"],
            "start": at(10),
            "payment_type": "on_site",
        },
    )
    assert resp.status_code == 404


def test_create_booking_across_organizations_is_rejected(
    client, booking_setup, make_tenant, make_service
):
    foreign_service = make_service(make_tenant())
    resp = client.post(
        "/api/v1/bookings",
        json={
            "customer_id": booking_setup["customer"]["id"],
            "service_id": foreign_service["id"],
            "personnel_id": booking_setup["personnel"]["id"],
            "start": at(10),
            "payment_type": "on_site",
        },
    )
    # A foreign service is invisible to this tenant (404); never bookable.
    assert resp.status_code in (404, 409, 422)


# -------------------------------------------------------------- conflict
def test_double_booking_same_slot_returns_409(client, booking_setup):
    assert create_booking(client, booking_setup, at(10)).status_code == 201
    assert create_booking(client, booking_setup, at(10)).status_code == 409


def test_overlapping_booking_returns_409(client, booking_setup):
    assert create_booking(client, booking_setup, at(10)).status_code == 201
    assert create_booking(client, booking_setup, at(10, 30)).status_code == 409


def test_adjacent_booking_is_allowed(client, booking_setup):
    assert create_booking(client, booking_setup, at(10)).status_code == 201
    assert create_booking(client, booking_setup, at(11)).status_code == 201


def test_cancelled_booking_frees_the_slot(client, booking_setup):
    booking = create_booking(client, booking_setup, at(10)).json()
    cancel = client.post(f"/api/v1/bookings/{booking['id']}/status/cancelled")
    assert cancel.status_code == 200
    assert create_booking(client, booking_setup, at(10)).status_code == 201


def test_booked_slot_disappears_from_availability(client, booking_setup):
    def starts() -> set[str]:
        resp = client.get(
            "/api/v1/availability",
            params={"service_id": booking_setup["service"]["id"], "day": DAY},
        )
        assert resp.status_code == 200
        return {s["start"][:16] for s in resp.json()}

    assert f"{DAY}T10:00" in starts()
    create_booking(client, booking_setup, at(10))
    assert f"{DAY}T10:00" not in starts()


# ------------------------------------------------------------ transitions
def test_held_to_confirmed_to_completed(client, booking_setup, start_booking_now):
    booking = create_booking(client, booking_setup, at(10)).json()
    url = f"/api/v1/bookings/{booking['id']}/status"

    confirm_saved_card(client, booking["id"])
    confirmed = client.get(f"/api/v1/bookings/{booking['id']}")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"

    start_booking_now(booking["id"])  # completion is only valid once the visit started
    completed = client.post(f"{url}/completed")
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"


def test_held_booking_can_be_cancelled(client, booking_setup):
    booking = create_booking(client, booking_setup, at(10)).json()
    resp = client.post(f"/api/v1/bookings/{booking['id']}/status/cancelled")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"


def test_invalid_transitions_return_409(client, booking_setup):
    booking = create_booking(client, booking_setup, at(10)).json()
    url = f"/api/v1/bookings/{booking['id']}/status"

    # held -> completed is not allowed
    assert client.post(f"{url}/completed").status_code == 409

    client.post(f"{url}/cancelled")
    # cancelled is terminal
    assert client.post(f"{url}/confirmed").status_code == 409
    assert client.post(f"{url}/cancelled").status_code == 409


def test_transition_to_held_is_rejected(client, booking_setup):
    booking = create_booking(client, booking_setup, at(10)).json()
    resp = client.post(f"/api/v1/bookings/{booking['id']}/status/held")
    assert resp.status_code == 422


def test_transition_unknown_booking_returns_404(client, booking_setup):
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.post(f"/api/v1/bookings/{missing}/status/confirmed").status_code == 404
    assert client.post("/api/v1/bookings/not-a-uuid/status/confirmed").status_code == 422


# -------------------------------------------------------------- reschedule
def test_reschedule_moves_booking(client, booking_setup):
    booking = create_booking(client, booking_setup, at(10)).json()
    resp = client.post(f"/api/v1/bookings/{booking['id']}/reschedule", params={"start": at(14)})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["start"].startswith(f"{DAY}T14:00:00")
    assert body["end"].startswith(f"{DAY}T15:00:00")
    assert body["status"] == "held"
    # A later visit gives the admin a later confirmation deadline.
    assert body["held_until"] > booking["held_until"]
    assert body["confirm_until_msk"] > booking["confirm_until_msk"]

    moved = client.post(
        f"/api/v1/bookings/{booking['id']}/reschedule", json={"start": at(15)}
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["start"].startswith(f"{DAY}T15:00:00")


def test_reschedule_may_overlap_its_own_old_slot(client, booking_setup):
    booking = create_booking(client, booking_setup, at(10)).json()
    resp = client.post(
        f"/api/v1/bookings/{booking['id']}/reschedule", params={"start": at(10, 30)}
    )
    assert resp.status_code == 200, resp.text


def test_reschedule_into_occupied_slot_returns_409(client, booking_setup):
    first = create_booking(client, booking_setup, at(10)).json()
    create_booking(client, booking_setup, at(14))
    resp = client.post(f"/api/v1/bookings/{first['id']}/reschedule", params={"start": at(14)})
    assert resp.status_code == 409


def test_reschedule_inactive_booking_returns_409(client, booking_setup):
    booking = create_booking(client, booking_setup, at(10)).json()
    client.post(f"/api/v1/bookings/{booking['id']}/status/cancelled")
    resp = client.post(f"/api/v1/bookings/{booking['id']}/reschedule", params={"start": at(14)})
    assert resp.status_code == 409


def test_reschedule_unknown_booking_returns_404(client, booking_setup):
    missing = "00000000-0000-0000-0000-000000000000"
    resp = client.post(f"/api/v1/bookings/{missing}/reschedule", params={"start": at(14)})
    assert resp.status_code == 404


# -------------------------------------------------------------------- list
def test_list_bookings_returns_the_organization_bookings(client, booking_setup):
    create_booking(client, booking_setup, at(10))
    create_booking(client, booking_setup, at(12))
    resp = client.get("/api/v1/bookings")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 2


def test_delete_booking_cancels_instead_of_deleting(client, booking_setup):
    booking = create_booking(client, booking_setup, at(10)).json()
    assert client.delete(f"/api/v1/bookings/{booking['id']}").status_code == 204
    kept = client.get(f"/api/v1/bookings/{booking['id']}").json()
    assert kept["status"] == "cancelled"
