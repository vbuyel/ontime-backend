from collections.abc import Sequence
from datetime import datetime, time
from typing import Any

from sqlalchemy import Column, Row, Select, func, insert, or_, select
from sqlalchemy.orm import undefer

from app.domain import _profile_gallery
from app.domain.clock import MINSK
from app.domain.entities import (
    Location,
    MediaFile,
    MediaKind,
    ProfileHighlight,
    ProfilePost,
    Record,
    Staff,
    User,
    UserProfile,
    highlight_posts,
    manager_locations,
    profile_post_media,
    staff_locations,
)
from app.domain.errors import Forbidden, NotFound
from app.domain.services.analytics import period_days
from app.domain.services.cabinet_access import CabinetAccess, visible_locations


def grouped[T: (ProfilePost, ProfileHighlight), U](
    rows: Sequence[Row[tuple[T, int | None, U]]], limit: int | None = None
) -> tuple[list[tuple[T, list[U]]], int | None]:
    layout, cursor = _profile_gallery.layout([(parent.id, pos) for parent, pos, _ in rows], limit)
    return [(rows[first][0], [rows[i][2] for i in children]) for first, children in layout], cursor


class Profiles:
    def __init__(self, access: CabinetAccess) -> None:
        self.access = access
        self.session = access.session
        self.user = access.user
        org = access.organization
        self.organization_users = (User.id == org.owner_id) | (User.member_organization_id == org.id)

    def visible_users(self, location_ids: list[int]) -> Select[tuple[int]]:
        if self.user.role == "master":
            return select(User.id).where(User.id == self.user.id)
        if self.user.role == "director":
            return select(User.id).where(self.organization_users)
        members = User.member_organization_id == self.access.organization.id
        managers = select(manager_locations.c.manager_id).where(manager_locations.c.location_id.in_(location_ids))
        masters = (
            select(Staff.user_id)
            .join(staff_locations)
            .where(Staff.is_active, staff_locations.c.location_id.in_(location_ids))
        )
        shared = User.id.in_(managers) | User.id.in_(masters)
        return select(User.id).where((User.id == self.user.id) | (members & User.is_active & shared))

    def member(self, user_id: int, location_ids: list[int]) -> User:
        visible = self.visible_users(location_ids).where(User.id == user_id)
        user = self.session.scalar(visible.with_only_columns(User))
        if user is not None:
            return user
        if self.session.scalar(select(User.id).where(User.id == user_id, self.organization_users)) is None:
            raise NotFound("Профиль не найден")
        raise Forbidden("Нет доступа к этому профилю")

    def locations(self, user: User, location_ids: list[int]) -> list[Location]:
        query = visible_locations(user, self.access.organization).where(Location.id.in_(location_ids))
        return list(self.session.scalars(query))

    def can_edit(self, user: User) -> bool:
        return user.id == self.user.id or (self.user.role == "director" and user.role == "manager")

    def update(self, user: User, changes: dict[str, Any]) -> None:
        if not self.can_edit(user):
            raise Forbidden("Нет прав на редактирование профиля")
        self.session.scalar(select(User.id).where(User.id == user.id).with_for_update())
        profile = self.session.get(UserProfile, user.id)
        if profile is None:
            profile = UserProfile(user_id=user.id)
            self.session.add(profile)
        if changes.get("avatar_media_id") is not None:
            self.uploads([changes["avatar_media_id"]], "avatar", {self.user.id, user.id})
        if "contacts" in changes:
            contacts = changes.pop("contacts")
            profile.contacts = {} if contacts is None else {**(profile.contacts or {}), **contacts}
        for field, value in changes.items():
            setattr(profile, field, value)
        self.session.commit()

    def post_ids(self, author: int | None, locations: list[int], location_id: int | None = None) -> Select:
        user = ProfilePost.user_id
        scope = user == author if author is not None else user.in_(self.visible_users(locations))
        posts = select(ProfilePost.id).where(scope)
        if location_id is not None:
            return posts.where(ProfilePost.location_id == location_id)
        if self.user.role == "director":
            return posts
        return posts.where(or_(ProfilePost.location_id.is_(None), ProfilePost.location_id.in_(locations)))

    def page(
        self, user_id: int, location_id: int | None, cursor: int | None, limit: int
    ) -> tuple[list[tuple[ProfilePost, list[MediaFile]]], int | None]:
        ids = self.access.scoped_location_ids(location_id)
        self.member(user_id, ids)
        posts = self.post_ids(user_id, ids, location_id)
        if cursor is not None:
            posts = posts.where(ProfilePost.id < cursor)
        links = profile_post_media.c
        query = (
            select(ProfilePost, links.position, MediaFile)
            .outerjoin(profile_post_media, links.post_id == ProfilePost.id)
            .outerjoin(MediaFile, MediaFile.id == links.media_id)
            .where(ProfilePost.id.in_(posts.order_by(ProfilePost.id.desc()).limit(limit + 1)))
        )
        return grouped(self.session.execute(query).all(), limit)

    def _publish(self, item: ProfilePost | ProfileHighlight, owner: Column, child: Column, ids: list[int]) -> None:
        self.session.add(item)
        self.session.flush()
        self.session.execute(
            insert(owner.table).values({owner: item.id}),
            [{child.name: key, "position": pos} for pos, key in enumerate(ids)],
        )
        self.session.commit()

    def add_post(self, media_ids: list[int], caption: str, location_id: int | None) -> ProfilePost:
        if location_id is not None:
            self.access.scoped_location_ids(location_id)
        ids = self.uploads(media_ids, "post", {self.user.id})
        post = ProfilePost(user_id=self.user.id, caption=caption, location_id=location_id)
        self._publish(post, profile_post_media.c.post_id, profile_post_media.c.media_id, ids)
        return post

    def owned_item[T: (ProfilePost, ProfileHighlight)](self, model: type[T], id_: int) -> T:
        query = select(model).join(User).where(model.id == id_, self.organization_users).with_for_update(of=model)
        item = self.session.scalar(query)
        if item is None:
            raise NotFound("Публикация или подборка не найдена")
        if item.user_id != self.user.id and self.user.role != "director":
            raise Forbidden()
        return item

    def highlights(self, user_id: int, location_ids: list[int]) -> list[tuple[ProfileHighlight, list[int]]]:
        posts = self.post_ids(user_id, location_ids)
        links = highlight_posts.c
        query = (
            select(ProfileHighlight, links.position, links.post_id)
            .join(highlight_posts)
            .where(ProfileHighlight.user_id == user_id, links.post_id.in_(posts))
        )
        return grouped(self.session.execute(query).all())[0]

    def add_highlight(self, title: str, cover_media_id: int, post_ids: list[int]) -> tuple[ProfileHighlight, list[int]]:
        self.uploads([cover_media_id], "highlight", {self.user.id})
        posts = self.post_ids(self.user.id, self.access.location_ids())
        visible = self.session.scalars(posts.where(ProfilePost.id.in_(post_ids)).with_for_update())
        ids = _profile_gallery.select_ids(post_ids, set(visible))
        if ids is None:
            raise NotFound("Публикация не найдена")
        highlight = ProfileHighlight(user_id=self.user.id, title=title, cover_media_id=cover_media_id)
        self._publish(highlight, highlight_posts.c.highlight_id, highlight_posts.c.post_id, ids)
        return highlight, ids

    def uploads(self, media_ids: list[int], kind: MediaKind, owners: set[int]) -> list[int]:
        files = select(MediaFile.id).where(
            MediaFile.id.in_(media_ids), MediaFile.kind == kind, MediaFile.user_id.in_(owners)
        )
        ids = _profile_gallery.select_ids(media_ids, set(self.session.scalars(files)))
        if ids is None:
            raise NotFound("Файл не найден")
        return ids

    def media(self, media_id: int) -> MediaFile:
        locations = self.access.location_ids()
        users = self.visible_users(locations)
        posts = self.post_ids(None, locations)
        avatar = select(UserProfile.user_id).where(
            UserProfile.avatar_media_id == media_id, UserProfile.user_id.in_(users)
        )
        photo = posts.join(profile_post_media).where(profile_post_media.c.media_id == media_id)
        cover = posts.join(highlight_posts).join(ProfileHighlight).where(ProfileHighlight.cover_media_id == media_id)
        allowed = or_(MediaFile.user_id == self.user.id, avatar.exists(), photo.exists(), cover.exists())
        query = select(MediaFile).where(MediaFile.id == media_id, allowed).options(undefer(MediaFile.content))
        media = self.session.scalar(query)
        if media is None:
            raise NotFound("Файл не найден")
        return media

    def counters(
        self, user: User, locations: list[Location], visible_ids: list[int], location_id: int | None
    ) -> tuple[int, int, int]:
        ids = [location.id for location in locations]
        whole_org = self.user.role == user.role == "director" and location_id is None
        first, after = period_days("month", datetime.now(MINSK).date())
        start, end = (datetime.combine(day, time(), MINSK) for day in (first, after))
        staff = select(Staff.id).where(Staff.organization_id == self.access.organization.id)
        if user.role == "master":
            staff = staff.where(Staff.user_id == user.id)
        records = select(func.count()).where(
            Record.staff_id.in_(staff), Record.starts_at >= start, Record.starts_at < end
        )
        if not whole_org:
            staff = staff.where(
                Staff.id.in_(select(staff_locations.c.staff_id).where(staff_locations.c.location_id.in_(ids)))
            )
            records = records.where(Record.location_id.in_(ids))
        posts = self.post_ids(user.id, visible_ids, location_id).with_only_columns(func.count(ProfilePost.id))
        return (
            self.session.scalar(select(func.count()).select_from(staff.where(Staff.is_active).subquery())) or 0,
            self.session.scalar(records) or 0,
            self.session.scalar(posts) or 0,
        )
