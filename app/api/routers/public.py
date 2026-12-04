from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import (
    BookingDep,
    ClientsDep,
    CredentialsDep,
    OrgsDep,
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
    MoveIn,
    PublicBookingOut,
    PublicOrgOut,
    PublicStaffOut,
    ServiceOut,
    SlotOut,
    TelegramLinkOut,
    UnsubscribedOut,
    WaitlistIn,
)
from app.domain.booking import ClientData
from app.domain.clock import MINSK
from app.domain.entities import Client, Organization
from app.domain.errors import NotFound
from app.domain.services.booking import Booking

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
        telegram_link=None if linked else client_telegram_link(credentials, booking.org.id, client.id),
        telegram_linked=linked,
        confirm_by=None if record.confirmed_at else record.confirm_by,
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
        name=org.name,
        slug=org.slug,
        services=[ServiceOut.model_validate(service) for service in bookings.services(org)],
        ai_voice=usage.remaining_seconds(org) > 0,
        telegram_bot_url=f"https://t.me/{bot}" if bot else None,
    )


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
    linked = client.telegram_chat_id is not None
    return TelegramLinkOut(
        telegram_link=None if linked else client_telegram_link(credentials, org.id, client.id),
        telegram_linked=linked,
    )
