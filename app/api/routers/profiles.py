from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.cabinet_schemas import Id
from app.api.deps import Access, Director
from app.api.profile_schemas import (
    Contacts,
    HighlightIn,
    HighlightOut,
    MediaOut,
    PostIn,
    PostOut,
    PostPatch,
    PostsPage,
    ProfileCounters,
    ProfileLocation,
    ProfileOut,
    ProfilePatch,
)
from app.domain.entities import MediaFile, ProfileHighlight, ProfilePost, User, UserProfile
from app.domain.errors import Forbidden
from app.domain.services.profiles import Profiles

router = APIRouter(prefix="/profile")


def profiles_service(access: Access) -> Profiles:
    return Profiles(access)


ProfilesDep = Annotated[Profiles, Depends(profiles_service)]


def media_url(media_id: int) -> str:
    return f"/api/media/{media_id}"


def media_out(media: MediaFile) -> MediaOut:
    return MediaOut(media_id=media.id, url=media_url(media.id), width=media.width, height=media.height)


def profile_out(profiles: Profiles, user: User, location_ids: list[int], location_id: int | None) -> ProfileOut:
    profile = profiles.session.get(UserProfile, user.id) or UserProfile()
    locations = profiles.locations(user, location_ids)
    staff_count, records_month, posts_count = profiles.counters(user, locations, location_ids, location_id)
    contacts = {"email": user.email, **(profile.contacts or {})}
    return ProfileOut(
        user_id=user.id,
        role=user.role,
        username=profile.username,
        full_name=f"{user.first_name} {user.last_name}",
        avatar_url=media_url(profile.avatar_media_id) if profile.avatar_media_id is not None else None,
        bio=profile.bio,
        status_text=profile.status_text,
        location_ids=[location.id for location in locations],
        locations=[ProfileLocation(id=row.id, name=row.name, address=row.address) for row in locations],
        counters=ProfileCounters(
            locations_count=len(locations),
            staff_count=staff_count,
            records_month=records_month,
            posts_count=posts_count,
        ),
        contacts=Contacts.model_validate(contacts),
        can_edit=profiles.can_edit(user),
    )


def post_out(post: ProfilePost) -> PostOut:
    return PostOut(
        id=post.id,
        user_id=post.user_id,
        location_id=post.location_id,
        caption=post.caption,
        created_at=post.created_at,
        media=[media_out(media) for media in post.media],
    )


def highlight_out(highlight: ProfileHighlight, post_ids: list[int]) -> HighlightOut:
    return HighlightOut(
        id=highlight.id,
        title=highlight.title,
        cover_url=media_url(highlight.cover_media_id),
        post_ids=post_ids,
        created_at=highlight.created_at,
    )


@router.get("/me")
def my_profile(profiles: ProfilesDep, location_id: Id | None = None) -> ProfileOut:
    ids = profiles.access.scoped_location_ids(location_id)
    return profile_out(profiles, profiles.user, ids, location_id)


@router.patch("/me")
def edit_my_profile(body: ProfilePatch, profiles: ProfilesDep) -> ProfileOut:
    profiles.update(profiles.user, body.model_dump(exclude_unset=True, mode="json"))
    return profile_out(profiles, profiles.user, profiles.access.location_ids(), None)


@router.get("/{user_id}")
def get_profile(user_id: Id, profiles: ProfilesDep, location_id: Id | None = None) -> ProfileOut:
    ids = profiles.access.scoped_location_ids(location_id)
    return profile_out(profiles, profiles.member(user_id, ids), ids, location_id)


@router.patch("/{user_id}")
def edit_manager_profile(user_id: Id, body: ProfilePatch, access: Director, profiles: ProfilesDep) -> ProfileOut:
    ids = access.location_ids()
    user = profiles.member(user_id, ids)
    if user.role != "manager":
        raise Forbidden("Здесь можно изменить только профиль менеджера")
    profiles.update(user, body.model_dump(exclude_unset=True, mode="json"))
    return profile_out(profiles, user, ids, None)


@router.get("/{user_id}/posts")
def list_posts(
    user_id: Id,
    profiles: ProfilesDep,
    location_id: Id | None = None,
    cursor: Id | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 12,
) -> PostsPage:
    ids = profiles.access.scoped_location_ids(location_id)
    profiles.member(user_id, ids)
    query = profiles.posts(user_id, ids, location_id)
    if cursor is not None:
        query = query.where(ProfilePost.id < cursor)
    posts = list(profiles.session.scalars(query.order_by(ProfilePost.id.desc()).limit(limit + 1)))
    return PostsPage(
        items=[post_out(post) for post in posts[:limit]],
        next_cursor=posts[limit - 1].id if len(posts) > limit else None,
    )


@router.post("/posts", status_code=status.HTTP_201_CREATED)
def create_post(body: PostIn, profiles: ProfilesDep) -> PostOut:
    return post_out(profiles.add_post(body.media_ids, body.caption, body.location_id))


@router.patch("/posts/{post_id}")
def update_post(post_id: Id, body: PostPatch, profiles: ProfilesDep) -> PostOut:
    post = profiles.owned_item(ProfilePost, post_id)
    changes = body.model_dump(exclude_unset=True)
    profiles.check_post_location(profiles.user, changes.get("location_id", post.location_id))
    for field, value in changes.items():
        setattr(post, field, value)
    profiles.session.commit()
    return post_out(post)


@router.delete("/posts/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_post(post_id: Id, profiles: ProfilesDep) -> None:
    profiles.session.delete(profiles.owned_item(ProfilePost, post_id))
    profiles.session.commit()


@router.get("/{user_id}/highlights")
def list_highlights(user_id: Id, profiles: ProfilesDep) -> list[HighlightOut]:
    ids = profiles.access.location_ids()
    profiles.member(user_id, ids)
    return [highlight_out(highlight, post_ids) for highlight, post_ids in profiles.highlights(user_id, ids)]


@router.post("/highlights", status_code=status.HTTP_201_CREATED)
def create_highlight(body: HighlightIn, profiles: ProfilesDep) -> HighlightOut:
    highlight = profiles.add_highlight(body.title, body.cover_media_id, body.post_ids)
    return highlight_out(highlight, list(dict.fromkeys(body.post_ids)))


@router.delete("/highlights/{highlight_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_highlight(highlight_id: Id, profiles: ProfilesDep) -> None:
    profiles.session.delete(profiles.owned_item(ProfileHighlight, highlight_id))
    profiles.session.commit()
