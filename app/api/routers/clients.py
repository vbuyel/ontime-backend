from fastapi import APIRouter

from app.api.deps import ClientsDep, CurrentOrg
from app.api.schemas import BlockClientIn, ClientOut

router = APIRouter(prefix="/clients")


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
