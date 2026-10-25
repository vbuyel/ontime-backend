import re
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import RECORD_EVENTS, get_bus, get_calendar, get_connectors, get_google, links, vault
from app.domain.clock import MINSK
from app.domain.entities import User, WaitlistEntry
from app.domain.events import EventBus, RecordCreated, Tick
from app.domain.ports import CalendarEvent
from app.domain.services.calendar_sync import CalendarSyncService
from app.domain.services.clients import ClientService
from app.domain.services.credentials import CredentialService
from app.domain.services.waitlist import WaitlistService
from app.domain.workflows.engine import WorkflowEngine
from app.domain.workflows.nodes import Toolbox
from app.main import app
from tests.fakes import SIGNUP, FakeCalendar, FakeConnector, FakeLLM, FakeNotifier

START = datetime.now(MINSK).replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=3)
IVAN = {"name": "Иван", "phone": "+375295556677", "email": "ivan@example.by"}
ANNA = {"name": "Анна", "phone": "+375291112233", "email": "anya@example.by"}  # not the owner's address


def inbox(email: FakeNotifier, address: str) -> list[str]:
    return [message.text for recipient, message in email.sent if recipient.email == address]


def test_from_signup_to_a_freed_time_booked_from_the_waitlist(
    client: TestClient, session: Session, email: FakeNotifier, telegram: FakeNotifier
) -> None:
    """Signup → Google → services and masters → hours in Google → booking request → the owner confirms → reminder →
    cancel via token → waitlist notified → books → the master deletes the unconfirmed request in Google."""
    calendar, bus = FakeCalendar(), EventBus()
    google = FakeConnector("salon@gmail.com", {"refresh_token": "r"})
    connectors = {"google": google}
    app.dependency_overrides |= {
        get_calendar: lambda: calendar,
        get_connectors: lambda: connectors,
        get_google: lambda: google,
        get_bus: lambda: bus,
    }
    credentials = CredentialService(session, vault, connectors)
    engine = WorkflowEngine(session, Toolbox(calendar, credentials, email, telegram, links, FakeLLM(), bus))
    waitlist = WaitlistService(session, ClientService(session))
    for event_type in (*RECORD_EVENTS, Tick):
        bus.subscribe(event_type, engine.on_event)
    bus.subscribe(RecordCreated, lambda event: waitlist.close_for(event.org_id, event.record))

    # Onboarding: signup, Google back to the onboarding page, a service and a master with her calendars
    assert client.post("/api/auth/signup", json=SIGNUP).status_code == 204
    slug = session.scalars(select(User).filter_by(email=SIGNUP["email"])).one().organization.slug
    to_google = client.get("/api/integrations/google/connect?back=/app/onboarding/google", follow_redirects=False)
    [state] = parse_qs(urlparse(to_google.headers["location"]).query)["state"]
    back = client.get("/api/integrations/google/callback", params={"state": state, "code": "c"}, follow_redirects=False)
    assert back.headers["location"] == "/app/onboarding/google"
    service = client.post("/api/services", json={"title": "Стрижка", "duration_min": 60, "price": "45"}).json()
    master = client.post("/api/staff", json={"name": "Оксана"}).json()
    assert client.put(f"/api/staff/{master['id']}/services", json=[service["id"]]).json()["service_ids"] == [
        service["id"]
    ]
    assert list(calendar.events) == ["cal-1", "cal-2"]  # records and working hours

    # The master works 12:00–13:00 that day; Ivan requests the hour and the owner confirms it from the cabinet
    calendar.edit("cal-2", "work", CalendarEvent("Работаю", START, START + timedelta(hours=1)))
    slot = {"service_id": service["id"], "staff_id": master["id"], "starts_at": START.isoformat()}
    assert client.post(f"/api/public/{slug}/bookings", json=slot | IVAN).status_code == 201
    [booked] = inbox(email, IVAN["email"])
    assert booked.startswith(f"Заявка принята: Стрижка, Оксана, {START.day} ")
    [request] = inbox(email, SIGNUP["email"])
    assert request.startswith(f"Новая заявка: Стрижка, Оксана, {START.day} ")
    assert [event.title for event in calendar.events["cal-1"].values()] == ["Заявка · Стрижка: Иван"]
    [pending] = client.get("/api/records/pending").json()
    assert client.post(f"/api/records/{pending['id']}/confirm").status_code == 204
    assert inbox(email, IVAN["email"])[1].startswith(f"Запись подтверждена: Стрижка, Оксана, {START.day} ")
    assert [event.title for event in calendar.events["cal-1"].values()] == ["Стрижка: Иван"]

    # Anna finds no free time and joins the waitlist
    query = {"service_id": service["id"], "day": START.date().isoformat()}
    assert client.get(f"/api/public/{slug}/slots", params=query).json() == []
    wish = {"service_id": service["id"], "date": START.date().isoformat(), "time_from": "10:00", "time_to": "14:00"}
    assert client.post(f"/api/public/{slug}/waitlist", json=wish | ANNA).status_code == 201

    bus.publish(Tick(START - timedelta(hours=23)))
    assert inbox(email, IVAN["email"])[2].startswith("Напоминаем: завтра в 12:00 — Стрижка в «Салон Шарм».")

    # Ivan cancels by the link from the message: the event is gone and the time is free again
    [token] = re.findall(r"/c/(\S+)", booked)
    assert client.post(f"/api/public/bookings/{token}/cancel").status_code == 204
    assert inbox(email, IVAN["email"])[3].startswith("Запись на ")
    assert calendar.events["cal-1"] == {}
    [freed] = inbox(email, ANNA["email"])
    assert freed.startswith("Освободилось время: Стрижка, ")

    # Anna follows the link and gets the time; the 2 h reminder for Ivan never runs
    prefill = parse_qs(urlparse(re.findall(r"http\S+", freed)[0]).query)
    assert (prefill["staff"], prefill["time"]) == ([str(master["id"])], ["12:00"])
    assert client.post(f"/api/public/{slug}/bookings", json=slot | ANNA).status_code == 201
    assert inbox(email, ANNA["email"])[1].startswith("Заявка принята: Стрижка, Оксана")
    [(event_id, event)] = calendar.events["cal-1"].items()
    assert event.title == "Заявка · Стрижка: Анна"
    assert session.scalars(select(WaitlistEntry).filter_by(closed_at=None)).all() == []

    # The master deletes Anna's unconfirmed request in Google: OnTime declines it and tells Anna
    calendar.edit("cal-1", event_id, None)
    CalendarSyncService(session, calendar, credentials, bus).poll()
    assert inbox(email, ANNA["email"])[2].startswith("«Салон Шарм» не сможет принять вас ")

    runs = {(run["workflow"]["name"], run["status"]) for run in client.get("/api/executions").json()}
    assert ("Напоминание за 2 ч", "skipped") in runs
    assert ("Освободилось время", "success") in runs
    assert telegram.sent == []  # nobody linked Telegram
