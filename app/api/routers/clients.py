from fastapi import APIRouter, status

from app.api.deps import ClientsDep, CredentialsDep, CurrentOrg, client_telegram_link
from app.api.schemas import ClientTelegramOut

router = APIRouter(prefix="/clients")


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
