from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import ClientsDep, CredentialsDep, CurrentOrg, client_telegram_link
from app.api.schemas import (
    BlockClientIn,
    ClientCardOut,
    ClientPatch,
    ClientSummaryOut,
    ClientTagIn,
    ClientTagsOut,
    ClientTelegramOut,
)

router = APIRouter(prefix="/clients")


@router.get("")
def list_clients(
    org: CurrentOrg,
    clients: ClientsDep,
    q: str | None = None,
    tag: str | None = None,
    has_consent: bool | None = None,
    blocked: bool | None = None,
    inactive_days: Annotated[int | None, Query(ge=1, le=3650)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ClientSummaryOut]:
    rows = clients.list_clients(
        org,
        q=q,
        tag=tag,
        has_consent=has_consent,
        blocked=blocked,
        inactive_days=inactive_days,
        limit=limit,
        offset=offset,
    )
    return [ClientSummaryOut.model_validate(row) for row in rows]


@router.get("/{client_id}")
def get_client(client_id: int, org: CurrentOrg, clients: ClientsDep) -> ClientCardOut:
    return ClientCardOut.model_validate(clients.get_card(org, client_id))


@router.patch("/{client_id}")
def update_client(client_id: int, body: ClientPatch, org: CurrentOrg, clients: ClientsDep) -> ClientCardOut:
    fields = body.model_dump(include=body.model_fields_set)
    return ClientCardOut.model_validate(clients.update(org, client_id, fields))


@router.post("/{client_id}/tags")
def add_tag(client_id: int, body: ClientTagIn, org: CurrentOrg, clients: ClientsDep) -> ClientTagsOut:
    return ClientTagsOut(tags=clients.add_tag(org, client_id, body.tag))


@router.delete("/{client_id}/tags/{tag:path}")
def remove_tag(client_id: int, tag: str, org: CurrentOrg, clients: ClientsDep) -> ClientTagsOut:
    return ClientTagsOut(tags=clients.remove_tag(org, client_id, tag))


@router.post("/{client_id}/block")
def block_client(
    client_id: int, org: CurrentOrg, clients: ClientsDep, body: BlockClientIn | None = None
) -> ClientCardOut:
    return ClientCardOut.model_validate(clients.block(org.id, client_id, body.reason if body else None))


@router.post("/{client_id}/unblock")
def unblock_client(client_id: int, org: CurrentOrg, clients: ClientsDep) -> ClientCardOut:
    return ClientCardOut.model_validate(clients.unblock(org.id, client_id))


@router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_client(client_id: int, org: CurrentOrg, clients: ClientsDep) -> None:
    clients.delete(org, client_id)


@router.get("/{client_id}/telegram")
def get_client_telegram(
    client_id: int, org: CurrentOrg, clients: ClientsDep, credentials: CredentialsDep
) -> ClientTelegramOut:
    client = clients.owned(org, client_id)
    return ClientTelegramOut(
        client_id=client.id,
        telegram_linked=client.telegram_chat_id is not None,
        url=client_telegram_link(credentials, org.id, client.id),
    )


@router.delete("/{client_id}/telegram", status_code=status.HTTP_204_NO_CONTENT)
def unlink_client_telegram(client_id: int, org: CurrentOrg, clients: ClientsDep) -> None:
    clients.unlink_telegram(org, client_id)
