from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import ClientsDep, CurrentOrg
from app.api.schemas import ClientCardOut, ClientPatch, ClientSummaryOut, ClientTagIn, ClientTagsOut
from fastapi import APIRouter, status

from app.api.deps import ClientsDep, CredentialsDep, CurrentOrg, client_telegram_link
from app.api.schemas import ClientTelegramOut

router = APIRouter(prefix="/clients")


@router.get("")
def list_clients(
    org: CurrentOrg,
    clients: ClientsDep,
    q: str | None = None,
    tag: str | None = None,
    has_consent: bool | None = None,
    inactive_days: Annotated[int | None, Query(ge=1, le=3650)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ClientSummaryOut]:
    rows = clients.list_clients(
        org, q=q, tag=tag, has_consent=has_consent, inactive_days=inactive_days, limit=limit, offset=offset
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
def block_client(client_id: int, org: CurrentOrg, clients: ClientsDep) -> ClientCardOut:
    return ClientCardOut.model_validate(clients.block(org, client_id))


@router.post("/{client_id}/unblock")
def unblock_client(client_id: int, org: CurrentOrg, clients: ClientsDep) -> ClientCardOut:
    return ClientCardOut.model_validate(clients.unblock(org, client_id))


@router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_client(client_id: int, org: CurrentOrg, clients: ClientsDep) -> None:
    clients.delete(org, client_id)
@router.get("/{client_id}/telegram")
def get_client_telegram(
    client_id: int, org: CurrentOrg, clients: ClientsDep, credentials: CredentialsDep
) -> ClientTelegramOut:
    client = clients.get(org.id, client_id)
    return ClientTelegramOut(
        client_id=client.id,
        telegram_linked=client.telegram_chat_id is not None,
        url=client_telegram_link(credentials, org.id, client.id),
    )


@router.delete("/{client_id}/telegram", status_code=status.HTTP_204_NO_CONTENT)
def unlink_client_telegram(client_id: int, org: CurrentOrg, clients: ClientsDep) -> None:
    clients.unlink_telegram(org.id, client_id)
@router.get("")
def list_clients(org: CurrentOrg, clients: ClientsDep, blocked: bool | None = None) -> list[ClientOut]:
    return [ClientOut.model_validate(client) for client in clients.list_clients(org.id, blocked=blocked)]


@router.post("/{client_id}/block")
def block_client(client_id: int, org: CurrentOrg, clients: ClientsDep, body: BlockClientIn | None = None) -> ClientOut:
    reason = body.reason if body is not None else None
    return ClientOut.model_validate(clients.block(org.id, client_id, reason=reason))


@router.post("/{client_id}/unblock")
def unblock_client(client_id: int, org: CurrentOrg, clients: ClientsDep) -> ClientOut:
    return ClientOut.model_validate(clients.unblock(org.id, client_id))
