from fastapi import APIRouter, Response, status

from app.api.deps import SESSION_COOKIE, ClientAccountsDep, CurrentClientUser
from app.api.schemas import ClientAccountOut, ClientAccountPatch

router = APIRouter(prefix="/client/account")


@router.get("")
def get_client_account(user: CurrentClientUser) -> ClientAccountOut:
    return ClientAccountOut.model_validate(user)


@router.patch("")
def update_client_account(
    body: ClientAccountPatch, user: CurrentClientUser, client_accounts: ClientAccountsDep
) -> ClientAccountOut:
    updated = client_accounts.update(user, body.model_dump(exclude_unset=True))
    return ClientAccountOut.model_validate(updated)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_client_account(response: Response, user: CurrentClientUser, client_accounts: ClientAccountsDep) -> None:
    client_accounts.delete(user)
    response.delete_cookie(SESSION_COOKIE)
