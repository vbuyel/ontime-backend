from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.adapters.google_calendar import GoogleCalendar, GoogleConnector
from app.domain.clock import MINSK
from app.domain.errors import CalendarUnavailable, InvalidCredential
from app.domain.ports import CalendarEvent

START = datetime(2030, 3, 31, tzinfo=UTC)
END = START + timedelta(days=1)


def calendar(*pages: dict | int) -> tuple[GoogleCalendar, list[httpx.QueryParams]]:
    queries = []
    replies = iter(pages)

    def respond(request: httpx.Request) -> httpx.Response:
        queries.append(request.url.params)
        page = next(replies)
        return httpx.Response(page) if isinstance(page, int) else httpx.Response(200, json=page)

    client = GoogleCalendar(
        GoogleConnector("id", "secret", "uri"), "https://example.org", "t", httpx.MockTransport(respond)
    )
    client.access["r"] = "access"
    return client, queries


def day(key: str, title: str = "") -> dict:
    return {"id": key, "summary": title, "start": {"date": "2030-03-31"}, "end": {"date": "2030-04-01"}}


@pytest.mark.parametrize("window", [True, False])
def test_last_change_wins_but_first_position_is_preserved(window: bool) -> None:
    google, queries = calendar(
        {"items": [day("a"), day("b"), day("c"), day("d")], "nextPageToken": "one"},
        {"items": [], "nextPageToken": "two"},
        {
            "items": [
                {"id": "c", "transparency": "transparent"},
                {"id": "a", "status": "cancelled"},
                day("e"),
                day("b", "Изменено"),
                {"id": "d", "status": "cancelled"},
                day("a", "Возвращено"),
            ],
            "nextSyncToken": "new",
        },
    )
    if window:
        events = google.events_between("r", "cal", START, END)
        assert list(events) == ["a", "b", "e"]
        for q in queries:
            assert q["timeMin"] == START.isoformat() and q["timeMax"] == END.isoformat()
            assert "syncToken" not in q
    else:
        events, token, full = google.personal_changes("r", "cal", "old")
        assert token == "new" and not full
        assert list(events) == ["a", "b", "c", "d", "e"]
        assert events["c"] is events["d"] is None
        for q in queries:
            assert q["syncToken"] == "old" and "timeMin" not in q and "timeMax" not in q
    assert [q.get("pageToken") for q in queries] == [None, "one", "two"]
    assert events["a"].title == "Возвращено" and events["b"].title == "Изменено"


def test_mid_page_expiry_discards_partial_input_and_resets_pagination() -> None:
    google, queries = calendar(
        {"items": [day("stale")], "nextPageToken": "repeat"},
        410,
        {"items": [day("first")], "nextPageToken": "repeat"},
        {"items": [day("second")], "nextSyncToken": "fresh"},
    )
    changes, token, full = google.personal_changes("r", "primary", "expired")
    assert full and token == "fresh" and list(changes) == ["first", "second"]
    assert [q.get("pageToken") for q in queries] == [None, "repeat", None, "repeat"]
    assert [q.get("syncToken") for q in queries] == ["expired", "expired", None, None]
    assert queries[2]["timeMin"] == queries[3]["timeMin"]


def test_local_event_times_and_page_specific_all_day_boundaries() -> None:
    google, _ = calendar(
        {"items": [day("minsk")], "nextPageToken": "page2"},
        {
            "timeZone": "Europe/Warsaw",
            "items": [
                day("warsaw"),
                {
                    "id": "local",
                    "start": {"dateTime": "2030-03-31T10:00:00.987654", "timeZone": "Asia/Kathmandu"},
                    "end": {"dateTime": "2030-03-31T10:30:00"},
                },
                {
                    "id": "fold",
                    "start": {"dateTime": "2030-10-27T02:30:00+02:00", "timeZone": "Europe/Warsaw"},
                    "end": {"dateTime": "2030-10-27T02:30:00+01:00", "timeZone": "Europe/Warsaw"},
                },
            ],
            "nextSyncToken": "done",
        },
    )
    changes, token = google.changes("r", "primary", None)
    assert token == "done"
    assert changes["minsk"].starts_at.tzinfo == MINSK
    assert changes["warsaw"].starts_at.tzinfo == ZoneInfo("Europe/Warsaw")
    assert changes["warsaw"].ends_at.astimezone(UTC) - changes["warsaw"].starts_at.astimezone(UTC) == timedelta(
        hours=23
    )
    assert changes["fold"].ends_at - changes["fold"].starts_at == timedelta(hours=1)
    assert changes["local"] == CalendarEvent(
        "", datetime(2030, 3, 31, 4, 15, 0, 987654, UTC), datetime(2030, 3, 31, 8, 30, tzinfo=UTC)
    )


def test_repeated_page_token_stops_a_cycle() -> None:
    google, queries = calendar({"nextPageToken": "a"}, {"nextPageToken": "b"}, {"nextPageToken": "a"})
    with pytest.raises(CalendarUnavailable):
        google.personal_changes("r", "primary", None)
    assert len(queries) == 3


@pytest.mark.parametrize(
    "invalid",
    [
        {"items": []},
        {"nextPageToken": "", "items": []},
        {"nextPageToken": "two", "nextSyncToken": "early"},
        {"items": None, "nextSyncToken": "next"},
        {"items": [None], "nextSyncToken": "next"},
        {"items": [{"status": "cancelled"}], "nextSyncToken": "next"},
        {"items": [day("")], "nextSyncToken": "next"},
        {"items": [day("x") | {"start": {"date": "2030-02-29"}}], "nextSyncToken": "next"},
        {"items": [day("x") | {"end": {"dateTime": 12}}], "nextSyncToken": "next"},
        {"items": [day("x")], "timeZone": "No/Such_Zone", "nextSyncToken": "next"},
    ],
)
def test_incomplete_or_invalid_pages_cannot_advance_sync(invalid: dict) -> None:
    google, _ = calendar({"nextPageToken": "one", "items": [day("old")]}, invalid)
    with pytest.raises(CalendarUnavailable):
        google.personal_changes("r", "primary", "current")


def test_window_has_no_sync_token_and_can_finish_empty() -> None:
    google, _ = calendar({"items": [{"id": "free", "transparency": "transparent"}]})
    assert google.events_between("r", "cal", START, END) == {}


def test_only_incremental_410_can_restart() -> None:
    google, queries = calendar(410, 410)
    with pytest.raises(CalendarUnavailable):
        google.personal_changes("r", "primary", "expired")
    assert len(queries) == 2

    google, queries = calendar(401)
    with pytest.raises(InvalidCredential):
        google.personal_changes("r", "primary", "expired")
    assert len(queries) == 1
