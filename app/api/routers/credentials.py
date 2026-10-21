from typing import Any, Literal

from fastapi import APIRouter, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.api.deps import CredentialsDep, CurrentOrg
from app.api.schemas import CREDENTIAL_FORMS, CredentialOut

router = APIRouter(prefix="/credentials")

Kind = Literal["telegram_bot", "google", "smtp"]


@router.get("")
def list_credentials(org: CurrentOrg, credentials: CredentialsDep) -> list[CredentialOut]:
    return [CredentialOut.model_validate(credential) for credential in credentials.list(org)]


@router.put("/{kind}")
def save(
    kind: Literal["telegram_bot", "smtp"],
    body: dict[str, Any],
    org: CurrentOrg,
    credentials: CredentialsDep,
) -> CredentialOut:
    """Google connects through /integrations/google/connect."""
    try:
        form = CREDENTIAL_FORMS[kind].model_validate(body)
    except ValidationError as error:
        raise RequestValidationError(error.errors()) from error
    return CredentialOut.model_validate(credentials.save(org, kind, form.model_dump()))


@router.post("/{kind}/test", status_code=status.HTTP_204_NO_CONTENT)
def test(kind: Kind, org: CurrentOrg, credentials: CredentialsDep) -> None:
    credentials.test(org, kind)


@router.delete("/{kind}", status_code=status.HTTP_204_NO_CONTENT)
def delete(kind: Kind, org: CurrentOrg, credentials: CredentialsDep) -> None:
    credentials.delete(org, kind)
