from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import (
    BookingDep,
    ClientsDep,
    OrgsDep,
    SessionDep,
    UsageDep,
    WaitlistDep,
    telegram_link,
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


def booking_out(booking: Booking) -> PublicBookingOut:
    record, client = booking.record, booking.record.client
    return PublicBookingOut(
        slug=booking.org.slug,
        service=record.service.title,
        service_id=record.service_id,
        staff=record.staff.name,
        staff_id=record.staff_id,
        starts_at=record.starts_at,
        telegram_link=telegram_link("c", client.id)
        if client.telegram_chat_id is None and client.deleted_at is None
        else None,
        confirm_by=None if record.confirmed_at else record.confirm_by,
    )


@router.get("/bookings/{token}")
def get_booking(token: str, bookings: BookingDep) -> PublicBookingOut:
    return booking_out(bookings.get(token))


@router.post("/bookings/{token}/cancel", status_code=status.HTTP_204_NO_CONTENT)
def cancel_booking(token: str, bookings: BookingDep) -> None:
    bookings.cancel(token)


@router.post("/bookings/{token}/move")
def move_booking(token: str, body: MoveIn, bookings: BookingDep) -> PublicBookingOut:
    return booking_out(bookings.move(token, body.starts_at))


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
def get_org(org: PublicOrg, bookings: BookingDep, usage: UsageDep) -> PublicOrgOut:
    return PublicOrgOut(
        name=org.name,
        slug=org.slug,
        services=[ServiceOut.model_validate(service) for service in bookings.services(org)],
        ai_voice=usage.remaining_seconds(org) > 0,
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
def join_waitlist(org: PublicOrg, body: WaitlistIn, waitlist: WaitlistDep) -> TelegramLinkOut:
    contacts = ClientData(body.name, body.phone, body.email)
    today = datetime.now(UTC).astimezone(MINSK).date()
    client = waitlist.join(
        org.id, body.service_id, body.staff_id, body.date, body.time_from, body.time_to, contacts, today
    )
    return TelegramLinkOut(telegram_link=telegram_link("c", client.id) if client.telegram_chat_id is None else None)
