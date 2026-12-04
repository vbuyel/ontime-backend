from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_analytics, vault
from app.domain.clock import MINSK
from app.domain.entities import Client, Organization, Record, Service, Staff
from app.domain.events import EventBus
from app.domain.services.analytics import AnalyticsService
from app.domain.services.calendar_sync import CalendarSyncService
from app.domain.services.credentials import CredentialService
from app.main import app
from tests.fakes import FakeCalendar
from tests.test_cabinet_access import add_location, signup


def create_manager(director: TestClient, email: str, locations: list[int]) -> tuple[TestClient, int]:
    body = {
        "email": email,
        "password": "valid-password",
        "first_name": "Анна",
        "last_name": "Иванова",
        "location_ids": locations,
    }
    created = director.post("/api/managers", json=body)
    assert created.status_code == 201, created.text
    manager = TestClient(app)
    assert manager.post("/api/auth/login", json={"email": email, "password": body["password"]}).status_code == 204
    return manager, created.json()["id"]


def upload(client: TestClient, kind: str) -> dict:
    png = BytesIO()
    Image.new("RGBA", (16, 8), (255, 0, 0, 140)).save(png, "PNG")
    image = client.post(
        "/api/media/upload", files={"file": ("image.png", png.getvalue(), "image/png")}, data={"kind": kind}
    )
    assert image.status_code == 201, image.text
    return image.json()


def test_profile_media_and_posts_follow_location_access(client: TestClient) -> None:
    director = signup(client)
    first = director["location_ids"][0]
    second = add_location(client, "Восток")
    author, author_id = create_manager(client, "author@example.by", [first, second])
    peer, _ = create_manager(client, "peer@example.by", [first])
    outsider = TestClient(app)
    signup(outsider, unp="190000002", email="outside@example.by")

    avatar = upload(client, "avatar")
    changed = client.patch(
        f"/api/profile/{author_id}",
        json={"username": "anna", "avatar_media_id": avatar["media_id"], "contacts": {"phone": "+375291234567"}},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["contacts"]["email"] == "author@example.by"
    changed = author.patch("/api/profile/me", json={"contacts": {"telegram": "@anna"}}).json()
    assert changed["contacts"]["phone"] == "+375291234567"
    assert changed["contacts"]["telegram"] == "@anna"
    assert changed["location_ids"] == [first, second]
    assert peer.get(f"/api/profile/{author_id}").json()["location_ids"] == [first]
    assert peer.get(f"/api/profile/{author_id}", params={"location_id": second}).status_code == 403
    assert outsider.get(f"/api/profile/{author_id}").status_code == 404
    assert peer.get(avatar["url"]).headers["content-type"] == "image/webp"
    assert outsider.get(avatar["url"]).status_code == 404
    assert (
        author.post(
            "/api/media/upload", files={"file": ("bad.png", b"not an image", "image/png")}, data={"kind": "post"}
        ).status_code
        == 422
    )

    post_ids = []
    uploaded = []
    for location in (first, second):
        media = upload(author, "post")
        assert media["mime_type"] == "image/webp" and (media["width"], media["height"]) == (16, 8)
        uploaded.append(media["url"])
        post = author.post(
            "/api/profile/posts", json={"caption": "Работа", "location_id": location, "media_ids": [media["media_id"]]}
        )
        assert post.status_code == 201, post.text
        assert post.json()["media"][0]["url"] == media["url"]
        post_ids.append(post.json()["id"])
        assert outsider.post("/api/profile/posts", json={"media_ids": [media["media_id"]]}).status_code == 404
    page = author.get(f"/api/profile/{author_id}/posts", params={"limit": 1}).json()
    assert page["items"][0]["id"] == post_ids[1]
    next_page = author.get(f"/api/profile/{author_id}/posts", params={"cursor": page["next_cursor"]}).json()
    assert [post["id"] for post in next_page["items"]] == [post_ids[0]]
    visible = peer.get(f"/api/profile/{author_id}/posts").json()
    assert [post["id"] for post in visible["items"]] == [post_ids[0]]
    assert peer.get(uploaded[0]).is_success
    assert peer.get(uploaded[1]).status_code == 404
    assert peer.patch(f"/api/profile/posts/{post_ids[0]}", json={"caption": "Чужая подпись"}).status_code == 403

    cover = upload(author, "highlight")
    response = author.post(
        "/api/profile/highlights",
        json={"title": "Портфолио", "cover_media_id": cover["media_id"], "post_ids": post_ids},
    )
    assert response.status_code == 201, response.text
    assert peer.get(f"/api/profile/{author_id}/highlights").json()[0]["post_ids"] == post_ids[:1]
    assert peer.get(cover["url"]).is_success
    assert client.delete(f"/api/profile/posts/{post_ids[0]}").status_code == 204
    assert peer.get(f"/api/profile/{author_id}/highlights").json() == []
    assert peer.get(cover["url"]).status_code == 404
    assert author.delete(f"/api/profile/highlights/{response.json()['id']}").status_code == 204


def test_reports_do_not_leak_or_double_count_records(client: TestClient, session: Session) -> None:
    director = signup(client)
    first = director["location_ids"][0]
    second = add_location(client, "Восток")
    third = add_location(client, "Запад")
    manager, manager_id = create_manager(client, "manager@example.by", [first, second])
    org_id = session.scalar(select(Organization.id).where(Organization.owner_id == director["id"]))
    customer = Client(organization_id=org_id, name="Клиент", phone="+375291234567")
    staff = Staff(organization_id=org_id, name="Мастер")
    service = Service(organization_id=org_id, title="Стрижка", duration_min=60, price=Decimal(45))
    session.add_all([customer, staff, service])
    session.flush()
    assert client.put(f"/api/staff/{staff.id}/locations", json={"location_ids": [first, second]}).is_success

    now = datetime(2026, 12, 4, 12, tzinfo=MINSK)
    for offset, location in enumerate([first, second, third, None]):
        starts = now + timedelta(hours=offset)
        session.add(
            Record(
                client=customer,
                staff=staff,
                service=service,
                location_id=location,
                starts_at=starts,
                ends_at=starts + timedelta(hours=1),
                confirmed_at=now if offset == 0 else None,
            )
        )
    session.flush()
    calendar = CalendarSyncService(session, FakeCalendar(), CredentialService(session, vault, {}), EventBus())
    analytics = AnalyticsService(session, calendar, now=lambda: now)
    app.dependency_overrides[get_analytics] = lambda: analytics

    summary = manager.get("/api/analytics").json()
    assert summary["records"] == 2 and summary["average_check"] == "45.00"
    assert client.get("/api/analytics").json()["records"] == 4
    response = manager.get("/api/analytics/charts", params={"period": "day"})
    assert response.status_code == 200, response.text
    charts = response.json()
    assert charts["scope"]["location_ids"] == [first, second]
    assert charts["kpi"]["revenue"] == "90.00"
    assert charts["kpi"]["records_no_show"] is None
    assert charts["revenue_series"] == [{"bucket": "2026-12-04", "revenue": "90.00", "records": 2}]
    assert {row["status"]: row["count"] for row in charts["statuses_pie"]} == {"pending": 1, "confirmed": 1}
    assert manager.get("/api/analytics/charts", params={"location_id": third}).status_code == 403
    assert manager.get("/api/analytics/locations").status_code == 403
    assert manager.get("/api/analytics/managers").status_code == 403
    for where in ("/api/analytics/charts", "/api/analytics/locations"):
        assert client.get(where, params={"starts_at": now.isoformat()}).status_code == 422

    locations = client.get("/api/analytics/locations", params={"sort_by": "records"}).json()
    assert locations["totals"]["records"] == 3
    assert sum(row["records"] for row in locations["locations"]) == 3
    assert locations["locations"][0]["top_service"] == "Стрижка"
    report = client.get("/api/analytics/managers").json()
    assert report[0]["user_id"] == manager_id and report[0]["records"] == 2
    assert client.get("/api/analytics/managers", params={"location_id": third}).json() == []
    assert client.get("/api/managers").json()[0]["statistics"] == {"records_month": 2, "revenue_month": "90.00"}
