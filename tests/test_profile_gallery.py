from itertools import permutations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.domain import _profile_gallery
from app.domain.entities import (
    Location,
    MediaFile,
    Organization,
    ProfileHighlight,
    ProfilePost,
    User,
    manager_locations,
)
from app.main import app


def test_native_selection_checks_every_id_and_keeps_first_occurrence() -> None:
    large = 2**63 - 1
    assert _profile_gallery.select_ids([large, 2, large, 1, 2], {1, 2, large}) == [large, 2, 1]
    assert _profile_gallery.select_ids([2, 2, large], {2}) is None
    assert _profile_gallery.select_ids([], set()) == []


def test_native_pages_are_independent_of_join_order() -> None:
    source = [(8, 3), (9, 0), (8, 0), (6, None), (7, 2)]
    for rows in permutations(source):
        groups, cursor = _profile_gallery.layout(rows, 2)
        assert cursor == 8
        assert [(rows[parent][0], [rows[i][1] for i in children]) for parent, children in groups] == [
            (9, [0]),
            (8, [0, 3]),
        ]
        groups, cursor = _profile_gallery.layout(rows)
        assert cursor is None and len(groups) == 4 and groups[-1][1] == []
    assert _profile_gallery.layout([], 1) == ([], None)
    with pytest.raises(ValueError):
        _profile_gallery.layout(source, 0)


def upload(session: Session, user: User, kind: str = "post") -> int:
    media = MediaFile(user_id=user.id, kind=kind, width=5, height=2, content=b"test")
    session.add(media)
    session.flush()
    return media.id


def publish(client: TestClient, files: list[int], location: int | None = None) -> int:
    response = client.post("/api/profile/posts", json={"media_ids": files, "location_id": location, "caption": "Фото"})
    assert response.status_code == 201, response.text
    data = response.json()
    assert [media["media_id"] for media in data["media"]] == list(dict.fromkeys(files))
    return data["id"]


def test_page_groups_all_media_before_advancing_cursor(client: TestClient, org: Organization, session: Session) -> None:
    app.dependency_overrides[current_user] = lambda: org.owner
    path = f"/api/profile/{org.owner_id}/posts"
    assert client.get(path).json() == {"items": [], "next_cursor": None}
    files = [upload(session, org.owner) for _ in range(10)]
    oldest = publish(client, files[:1])
    middle = publish(client, [files[3], files[2], files[3], files[1]])
    newest = publish(client, files[::-1])
    first = client.get(path, params={"limit": 2}).json()
    assert first["next_cursor"] == middle
    assert [post["id"] for post in first["items"]] == [newest, middle]
    assert [[m["media_id"] for m in post["media"]] for post in first["items"]] == [files[::-1], files[3:0:-1]]
    last = client.get(path, params={"limit": 1, "cursor": middle}).json()
    assert [post["id"] for post in last["items"]] == [oldest]
    assert last["next_cursor"] is None
    assert client.get(path, params={"cursor": oldest}).json() == {"items": [], "next_cursor": None}
    changed = client.patch(f"/api/profile/posts/{middle}", json={"caption": "Новое фото"}).json()
    assert changed["caption"] == "Новое фото"
    assert [m["media_id"] for m in changed["media"]] == files[3:0:-1]


def test_gallery_fetches_media_metadata_in_one_query(client: TestClient, org: Organization, session: Session) -> None:
    app.dependency_overrides[current_user] = lambda: org.owner
    file_id = upload(session, org.owner)
    for _ in range(3):
        publish(client, [file_id])
    queries = []
    connection = session.connection()

    def capture(conn, cursor, statement, params, context, many):
        if statement.startswith("SELECT") and ("profile_posts" in statement or "media_files" in statement):
            queries.append(statement)

    event.listen(connection, "before_cursor_execute", capture)
    try:
        page = client.get(f"/api/profile/{org.owner_id}/posts").json()
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert len(page["items"]) == 3
    assert len(queries) == 1
    assert "media_files.content" not in queries[0]


def test_hidden_links_leave_gaps_and_empty_highlights_disappear(
    client: TestClient, org: Organization, session: Session
) -> None:
    director = org.owner
    active = Location(organization_id=org.id, name="East")
    hidden = Location(organization_id=org.id, name="West")
    users = [
        User(
            email=f"member{i}@example.org",
            password_hash="x",
            first_name="A",
            last_name="B",
            role="manager",
            member_organization_id=org.id,
        )
        for i in range(2)
    ]
    author, peer = users
    session.add_all([active, hidden, *users])
    session.flush()
    session.execute(
        manager_locations.insert(),
        [
            {"manager_id": user.id, "location_id": site.id}
            for user, site in [(author, active), (author, hidden), (peer, active)]
        ],
    )
    app.dependency_overrides[current_user] = lambda: author
    common = publish(client, [upload(session, author)])
    private = upload(session, author)
    secret = publish(client, [private], hidden.id)
    local = publish(client, [upload(session, author)], active.id)
    cover = upload(session, author, "highlight")
    path = f"/api/profile/{author.id}"
    body = {"title": "Примеры", "cover_media_id": cover, "post_ids": [local, secret, local, common]}
    created = client.post("/api/profile/highlights", json=body)
    assert created.status_code == 201, created.text
    assert created.json()["post_ids"] == [local, secret, common]
    assert client.get(path + "/highlights").json() == [created.json()]
    app.dependency_overrides[current_user] = lambda: peer
    result = client.get(path + "/highlights").json()
    assert result == [created.json() | {"post_ids": [local, common]}]
    assert client.get(f"/api/media/{private}").status_code == 404
    assert client.get(f"/api/media/{cover}").content == b"test"
    assert client.get(path).json()["counters"]["posts_count"] == 2
    assert client.get(path + "/posts", params={"location_id": hidden.id}).status_code == 403
    page = client.get(path + "/posts", params={"limit": 1, "cursor": local}).json()
    assert [p["id"] for p in page["items"]] == [common] and page["next_cursor"] is None
    app.dependency_overrides[current_user] = lambda: director
    for post in (local, common):
        assert client.delete(f"/api/profile/posts/{post}").status_code == 204
    assert client.get(path + "/highlights").json()[0]["post_ids"] == [secret]
    app.dependency_overrides[current_user] = lambda: peer
    assert client.get(path + "/highlights").json() == []
    assert client.get(f"/api/media/{cover}").status_code == 404


def test_invalid_selections_leave_no_partial_links(client: TestClient, org: Organization, session: Session) -> None:
    app.dependency_overrides[current_user] = lambda: org.owner
    post_file = upload(session, org.owner)
    cover = upload(session, org.owner, "highlight")
    result = client.post("/api/profile/posts", json={"media_ids": [post_file, post_file, cover]})
    assert result.status_code == 404
    assert session.scalar(select(func.count()).select_from(ProfilePost)) == 0
    post = publish(client, [post_file])
    bad = {"title": "Серия", "cover_media_id": cover, "post_ids": [post, post, 2**63 - 1]}
    assert client.post("/api/profile/highlights", json=bad).status_code == 404
    assert session.scalar(select(func.count()).select_from(ProfileHighlight)) == 0


def test_other_director_cannot_edit_or_read_gallery(client: TestClient, org: Organization, session: Session) -> None:
    app.dependency_overrides[current_user] = lambda: org.owner
    media = upload(session, org.owner)
    post = publish(client, [media])
    cover = upload(session, org.owner, "highlight")
    body = {"title": "Серия", "cover_media_id": cover, "post_ids": [post]}
    highlight = client.post("/api/profile/highlights", json=body).json()["id"]
    outsider = User(email="owner@example.org", password_hash="x", first_name="B", last_name="C")
    session.add(Organization(owner=outsider, name="Other", slug="other", unp="190000002"))
    session.flush()
    app.dependency_overrides[current_user] = lambda: outsider
    assert client.get(f"/api/profile/{org.owner_id}/posts").status_code == 404
    assert client.get(f"/api/profile/{org.owner_id}/highlights").status_code == 404
    assert client.delete(f"/api/profile/highlights/{highlight}").status_code == 404
    assert client.patch(f"/api/profile/posts/{post}", json={"caption": "Изменено"}).status_code == 404
    assert client.delete(f"/api/profile/posts/{post}").status_code == 404
    for key in (media, cover):
        assert client.get(f"/api/media/{key}").status_code == 404
    app.dependency_overrides[current_user] = lambda: org.owner
    assert client.get(f"/api/profile/{org.owner_id}/highlights").json()[0]["post_ids"] == [post]
