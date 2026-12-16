from fastapi import APIRouter, status

from app.api.deps import BookingDep, CurrentOrg
from app.api.schemas import PendingRecordOut
from app.domain.entities import Record

router = APIRouter(prefix="/records")


def pending_out(record: Record) -> PendingRecordOut:
    return PendingRecordOut(
        id=record.id,
        starts_at=record.starts_at,
        confirm_by=record.confirm_by,
        service=record.service.title,
        staff=record.staff.name,
        client_id=record.client_id,
        client_name=record.client.name,
        client_phone=record.client.phone,
    )


@router.get("/pending")
def pending(org: CurrentOrg, bookings: BookingDep) -> list[PendingRecordOut]:
    return [pending_out(record) for record in bookings.pending(org)]


@router.post("/{record_id}/confirm", status_code=status.HTTP_204_NO_CONTENT)
def confirm(record_id: int, org: CurrentOrg, bookings: BookingDep) -> None:
    bookings.confirm(org, record_id)


@router.post("/{record_id}/decline", status_code=status.HTTP_204_NO_CONTENT)
def decline(record_id: int, org: CurrentOrg, bookings: BookingDep) -> None:
    bookings.decline(org, record_id)
