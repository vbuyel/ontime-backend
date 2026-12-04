from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import FileResponse

from app.api.deps import (
    BookingDep,
    BusinessCardDep,
    ClientsDep,
    CredentialsDep,
    OrgsDep,
    ReviewsDep,
    SessionDep,
    UsageDep,
    WaitlistDep,
    client_telegram_link,
    org_bot_username,
    unsubscribe_signer,
)
from app.api.schemas import (
    BookedOut,
    BookingIn,
    ClientReviewOut,
    CityOut,
    MoveIn,
    PhotoOut,
    PublicBookingOut,
    PublicCardStaffOut,
    PublicCategoryOut,
    PublicOrgOut,
    PublicReviewOut,
    PublicReviewsOut,
    PublicStaffOut,
    ReviewIn,
    ReviewPatch,
    PublicStaffOut,
    ReviewsPageOut,
    ServiceOut,
    SlotOut,
    TelegramLinkOut,
    UnsubscribedOut,
    WaitlistIn,
)
from app.config import settings
from app.domain.booking import ClientData
from app.domain.clock import MINSK
from app.domain.entities import Client, Organization, Review
from app.domain.errors import NotFound
from app.domain.services.booking import Booking
from app.domain.services.reviews import ReviewService

router = APIRouter(prefix="/public")


def public_org(slug: str, orgs: OrgsDep) -> Organization:
    return orgs.by_slug(slug)


PublicOrg = Annotated[Organization, Depends(public_org)]


def booking_out(booking: Booking, credentials: CredentialsDep) -> PublicBookingOut:
    record, client = booking.record, booking.record.client
    linked = client.telegram_chat_id is not None
    return PublicBookingOut(
        slug=booking.org.slug,
        service=record.service.title,
        service_id=record.service_id,
        staff=record.staff.name,
        staff_id=record.staff_id,
        starts_at=record.starts_at,
        ends_at=record.ends_at,
        telegram_link=telegram_link("c", client.id) if client.telegram_chat_id is None else None,
        telegram_link=telegram_link("c", client.id)
        if client.telegram_chat_id is None and client.deleted_at is None
        else None,
        telegram_link=None if linked else client_telegram_link(credentials, booking.org.id, client.id),
        telegram_linked=linked,
        confirm_by=None if record.confirmed_at else record.confirm_by,
    )


def client_review_out(review: Review) -> ClientReviewOut:
    return ClientReviewOut(
        id=review.id,
        rating=review.rating,
        text=review.text,
        status=review.status,
        can_edit=ReviewService.can_edit(review),
        created_at=review.created_at,
        published_at=review.published_at,
    )


@router.get("/bookings/{token}")
def get_booking(token: str, bookings: BookingDep, credentials: CredentialsDep) -> PublicBookingOut:
    return booking_out(bookings.get(token), credentials)


@router.post("/bookings/{token}/cancel", status_code=status.HTTP_204_NO_CONTENT)
def cancel_booking(token: str, bookings: BookingDep) -> None:
    bookings.cancel(token)


@router.post("/bookings/{token}/move")
def move_booking(token: str, body: MoveIn, bookings: BookingDep, credentials: CredentialsDep) -> PublicBookingOut:
    return booking_out(bookings.move(token, body.starts_at), credentials)


@router.get("/bookings/{token}/review")
def get_booking_review(token: str, reviews: ReviewsDep) -> ClientReviewOut:
    return client_review_out(reviews.get_by_token(token))


@router.post("/bookings/{token}/review", status_code=status.HTTP_201_CREATED)
def create_booking_review(token: str, body: ReviewIn, reviews: ReviewsDep) -> ClientReviewOut:
    return client_review_out(reviews.create(token, body.rating, body.text))


@router.patch("/bookings/{token}/review")
def update_booking_review(token: str, body: ReviewPatch, reviews: ReviewsDep) -> ClientReviewOut:
    return client_review_out(reviews.update(token, rating=body.rating, text=body.text))


@router.get("/unsubscribe/{token}")
def unsubscribe(token: str, session: SessionDep, clients: ClientsDep) -> UnsubscribedOut:
    """The link at the bottom of every marketing email (opened by the `/u/:token` page)."""
    data = unsubscribe_signer.loads(token)
    client = session.get(Client, data["c"]) if data else None
    if client is None:
        raise NotFound("Ссылка недействительна")
    clients.unsubscribe(id=client.id)
    return UnsubscribedOut(org_name=session.get_one(Organization, client.organization_id).name)


@router.get("/{slug}")
def get_org(org: PublicOrg, bookings: BookingDep, usage: UsageDep, credentials: CredentialsDep) -> PublicOrgOut:
    bot = org_bot_username(credentials, org.id)
    return PublicOrgOut(
        name=card.org.name,
        slug=card.org.slug,
        description=card.org.description,
        address=card.org.address,
        phone=card.org.phone,
        city=CityOut.model_validate(card.city) if card.city is not None else None,
        categories=[PublicCategoryOut.model_validate(cat) for cat in card.categories],
        photos=[
            PhotoOut(
                id=photo.id,
                url=f"/api/public/{card.org.slug}/photos/{photo.id}",
                position=photo.position,
                width=photo.width,
                height=photo.height,
            )
            for photo in card.photos
        ],
        services=[ServiceOut.model_validate(service) for service in card.services],
        staff=[PublicCardStaffOut.model_validate(member) for member in card.staff],
        rating=card.rating,
        reviews_count=card.reviews_count,
        ai_voice=usage.remaining_seconds(org) > 0,
        telegram_bot_url=f"https://t.me/{bot}" if bot else None,
    )


@router.get("/{slug}/reviews")
def get_reviews(
    org: PublicOrg,
    cards: BusinessCardDep,
    page: Annotated[int, Query(ge=1)] = 1,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> ReviewsPageOut:
    result = cards.list_reviews(org, page=page, limit=limit)
    return ReviewsPageOut(
        items=[PublicReviewOut.model_validate(item) for item in result.items],
        total=result.total,
        page=result.page,
        limit=result.limit,
        pages=result.pages,
    )


@router.get("/{slug}/photos/{photo_id}")
def get_photo(org: PublicOrg, photo_id: int, cards: BusinessCardDep) -> FileResponse:
    photo = cards.get_photo(org, photo_id)
    root = Path(settings.storage_path).resolve()
    file_path = (root / photo.storage_key).resolve()
    if not file_path.is_relative_to(root) or not file_path.is_file():
        raise NotFound("Фото не найдено")
    return FileResponse(file_path, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/{slug}/staff")
def get_staff(org: PublicOrg, service_id: int, bookings: BookingDep) -> list[PublicStaffOut]:
    return [PublicStaffOut.model_validate(member) for member in bookings.staff(org, service_id)]


@router.get("/{slug}/slots")
def get_slots(
    org: PublicOrg, service_id: int, day: date, bookings: BookingDep, staff_id: int | None = None
) -> list[SlotOut]:
    return [SlotOut.model_validate(slot) for slot in bookings.slots(org, service_id, staff_id, day)]


@router.post("/{slug}/bookings", status_code=status.HTTP_201_CREATED)
def book(org: PublicOrg, body: BookingIn, bookings: BookingDep) -> BookedOut:
    client = ClientData(body.name, body.phone, body.email)
    return BookedOut(token=bookings.book(org, body.service_id, body.staff_id, body.starts_at, client, body.marketing))


@router.post("/{slug}/waitlist", status_code=status.HTTP_201_CREATED)
def join_waitlist(
    org: PublicOrg, body: WaitlistIn, waitlist: WaitlistDep, credentials: CredentialsDep
) -> TelegramLinkOut:
    contacts = ClientData(body.name, body.phone, body.email)
    today = datetime.now(UTC).astimezone(MINSK).date()
    client = waitlist.join(
        org.id, body.service_id, body.staff_id, body.date, body.time_from, body.time_to, contacts, today
    )
    return TelegramLinkOut(telegram_link=telegram_link("c", client.id) if client.telegram_chat_id is None else None)


@router.get("/{slug}/reviews")
def list_org_reviews(org: PublicOrg, reviews: ReviewsDep, page: int = Query(1, ge=1)) -> PublicReviewsOut:
    result = reviews.public_list(org, page=page)
    return PublicReviewsOut(
        total=result.total,
        average_rating=result.average_rating,
        page=result.page,
        page_size=result.page_size,
        items=[
            PublicReviewOut(
                id=item.id,
                author_name=item.client.name if item.client is not None else "Клиент",
                rating=item.rating,
                text=item.text,
                created_at=item.created_at,
                published_at=item.published_at,
            )
            for item in result.items
        ],
    linked = client.telegram_chat_id is not None
    return TelegramLinkOut(
        telegram_link=None if linked else client_telegram_link(credentials, org.id, client.id),
        telegram_linked=linked,
    )
