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
