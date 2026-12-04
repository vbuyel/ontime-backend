from datetime import datetime, time
from typing import Any

from sqlalchemy import Select, func, insert, or_, select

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


class Profiles:
    def __init__(self, access: CabinetAccess) -> None:
        self.access = access
        self.session = access.session
        self.user = access.user

    def visible_users(self, location_ids: list[int]) -> Select[tuple[int]]:
        if self.user.role == "master":
            return select(User.id).where(User.id == self.user.id)
        members = User.member_organization_id == self.access.organization.id
        if self.user.role == "director":
            return select(User.id).where(or_(User.id == self.user.id, members))
        managers = select(manager_locations.c.manager_id).where(manager_locations.c.location_id.in_(location_ids))
        masters = (
            select(Staff.user_id)
            .join(staff_locations)
            .where(Staff.is_active, staff_locations.c.location_id.in_(location_ids))
        )
        return select(User.id).where(
            or_(
                User.id == self.user.id,
                members & User.is_active & or_(User.id.in_(managers), User.id.in_(masters)),
            )
        )

    def member(self, user_id: int, location_ids: list[int]) -> User:
        user = self.session.get(User, user_id)
        if user is None or (
            user.id != self.access.organization.owner_id and user.member_organization_id != self.access.organization.id
        ):
            raise NotFound("Профиль не найден")
        visible = self.session.scalar(self.visible_users(location_ids).where(User.id == user.id))
        if visible is None:
            raise Forbidden("Нет доступа к этому профилю")
        return user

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

    def posts(self, user_id: int, location_ids: list[int], location_id: int | None = None) -> Select:
        query = select(ProfilePost).where(ProfilePost.user_id == user_id)
        if location_id is not None:
            return query.where(ProfilePost.location_id == location_id)
        if self.user.role == "director":
            return query
        return query.where(or_(ProfilePost.location_id.is_(None), ProfilePost.location_id.in_(location_ids)))

    def check_post_location(self, user: User, location_id: int | None) -> None:
        if location_id is not None and not self.session.scalar(
            visible_locations(user, self.access.organization).where(Location.id == location_id)
        ):
            raise Forbidden("Нет доступа к этой точке")

    def add_post(self, media_ids: list[int], caption: str, location_id: int | None) -> ProfilePost:
        self.check_post_location(self.user, location_id)
        self.uploads(media_ids, "post", {self.user.id})
        post = ProfilePost(user_id=self.user.id, caption=caption, location_id=location_id)
        self.session.add(post)
        self.session.flush()
        self.session.execute(
            insert(profile_post_media),
            [
                {"post_id": post.id, "media_id": id_, "position": pos}
                for pos, id_ in enumerate(dict.fromkeys(media_ids))
            ],
        )
        self.session.commit()
        return post

    def owned_item[T: (ProfilePost, ProfileHighlight)](self, model: type[T], id_: int) -> T:
        item = self.session.scalar(select(model).where(model.id == id_).with_for_update())
        if item is None:
            raise NotFound("Публикация или подборка не найдена")
        if item.user_id == self.user.id:
            return item
        user = self.session.get(User, item.user_id)
        if user.member_organization_id != self.access.organization.id and user.id != self.access.organization.owner_id:
            raise NotFound("Публикация или подборка не найдена")
        if self.user.role != "director":
            raise Forbidden()
        return item

    def highlights(self, user_id: int, location_ids: list[int]) -> list[tuple[ProfileHighlight, list[int]]]:
        posts = self.posts(user_id, location_ids).with_only_columns(ProfilePost.id)
        rows = self.session.execute(
            select(ProfileHighlight, highlight_posts.c.post_id)
            .join(highlight_posts)
            .where(ProfileHighlight.user_id == user_id, highlight_posts.c.post_id.in_(posts))
            .order_by(ProfileHighlight.id.desc(), highlight_posts.c.position)
        )
        highlights: dict[ProfileHighlight, list[int]] = {}
        for highlight, post_id in rows:
            highlights.setdefault(highlight, []).append(post_id)
        return list(highlights.items())

    def add_highlight(self, title: str, cover_media_id: int, post_ids: list[int]) -> ProfileHighlight:
        self.uploads([cover_media_id], "highlight", {self.user.id})
        posts = self.posts(self.user.id, self.access.location_ids()).with_only_columns(ProfilePost.id)
        visible = set(self.session.scalars(posts.where(ProfilePost.id.in_(post_ids)).with_for_update()))
        if visible != set(post_ids):
            raise NotFound("Публикация не найдена")
        highlight = ProfileHighlight(user_id=self.user.id, title=title, cover_media_id=cover_media_id)
        self.session.add(highlight)
        self.session.flush()
        self.session.execute(
            insert(highlight_posts),
            [
                {"highlight_id": highlight.id, "post_id": id_, "position": pos}
                for pos, id_ in enumerate(dict.fromkeys(post_ids))
            ],
        )
        self.session.commit()
        return highlight

    def uploads(self, media_ids: list[int], kind: MediaKind, owners: set[int]) -> None:
        available = set(
            self.session.scalars(
                select(MediaFile.id).where(
                    MediaFile.id.in_(media_ids), MediaFile.kind == kind, MediaFile.user_id.in_(owners)
                )
            )
        )
        if available != set(media_ids):
            raise NotFound("Файл не найден")

    def media(self, media_id: int) -> MediaFile:
        media = self.session.get(MediaFile, media_id)
        if media is None:
            raise NotFound("Файл не найден")
        if media.user_id == self.user.id:
            return media
        location_ids = self.access.location_ids()
        users = self.visible_users(location_ids)
        post_filters = [ProfilePost.user_id.in_(users)]
        if self.user.role != "director":
            post_filters.append(or_(ProfilePost.location_id.is_(None), ProfilePost.location_id.in_(location_ids)))
        avatar = select(UserProfile.user_id).where(
            UserProfile.user_id.in_(users), UserProfile.avatar_media_id == media_id
        )
        post = (
            select(ProfilePost.id)
            .join(profile_post_media)
            .where(*post_filters, profile_post_media.c.media_id == media_id)
        )
        highlight = (
            select(ProfileHighlight.id)
            .join(highlight_posts)
            .join(ProfilePost)
            .where(*post_filters, ProfileHighlight.cover_media_id == media_id)
        )
        if not self.session.scalar(select(or_(avatar.exists(), post.exists(), highlight.exists()))):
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
        posts = self.posts(user.id, visible_ids, location_id).with_only_columns(func.count(ProfilePost.id))
        return (
            self.session.scalar(select(func.count()).select_from(staff.where(Staff.is_active).subquery())) or 0,
            self.session.scalar(records) or 0,
            self.session.scalar(posts) or 0,
        )
