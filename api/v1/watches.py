"""Slot-watch API v1: "tell me when this busy time becomes free"."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from api.dependencies import get_watch_service
from api.guards import CUSTOMER, require_role
from services.auth.models import CurrentUser
from services.exceptions import PermissionDeniedError
from services.watches import AbstractWatchService, SlotWatch, SlotWatchCreate

router = APIRouter(prefix="/slot-watches", tags=["slot-watches"])


def _customer_id(user: CurrentUser) -> str:
    if user.customer_id is None:
        raise PermissionDeniedError("Insufficient permissions")
    return user.customer_id


@router.post("", response_model=SlotWatch, status_code=201)
def create_watch(
    data: SlotWatchCreate,
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    service: AbstractWatchService = Depends(get_watch_service),
) -> SlotWatch:
    """Ask to be told when the wanted date and time frees up.

    ``window_start`` / ``window_end`` (timezone-aware) are the wanted times: the same value
    for one exact slot, or a range of at most a day ("Friday evening"). The client is told
    by Telegram (if linked) and e-mail the moment a bookable slot appears in the window.
    409 when a slot in the window is free right now, 429 after 10 active watches.
    """
    return service.create(_customer_id(user), data)


@router.get("", response_model=list[SlotWatch])
def list_watches(
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    service: AbstractWatchService = Depends(get_watch_service),
) -> list[SlotWatch]:
    """The caller's own watches, newest first."""
    return service.list_for_customer(_customer_id(user))


@router.delete("/{watch_id}", status_code=204)
def cancel_watch(
    watch_id: uuid.UUID,
    user: CurrentUser = Depends(require_role(CUSTOMER)),
    service: AbstractWatchService = Depends(get_watch_service),
) -> None:
    """Stop waiting. 404 for somebody else's or an already finished watch."""
    service.cancel(_customer_id(user), str(watch_id))
