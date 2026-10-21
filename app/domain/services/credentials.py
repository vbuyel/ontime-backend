from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.entities import Credential, Organization
from app.domain.errors import Conflict, NotFound
from app.domain.ports import CredentialConnector, CredentialVault


class CredentialService:
    """Connected accounts of an organization. Secrets are sealed by the vault and never returned to the API."""

    def __init__(self, session: Session, vault: CredentialVault, connectors: Mapping[str, CredentialConnector]) -> None:
        self.session = session
        self.vault = vault
        self.connectors = connectors

    def list(self, org: Organization) -> list[Credential]:
        return list(self.session.scalars(select(Credential).filter_by(organization_id=org.id)))

    def save(self, org: Organization, kind: str, form: dict[str, Any]) -> Credential:
        external_id, secret = self.connectors[kind].connect(form)
        owner = self.session.scalar(select(Credential.organization_id).filter_by(kind=kind, external_id=external_id))
        if owner not in (None, org.id):
            raise Conflict("Этот аккаунт уже подключён к другой организации")
        credential = self._find(org.id, kind) or Credential(organization_id=org.id, kind=kind)
        credential.external_id, credential.secret = external_id, self.vault.seal(secret)
        self.session.add(credential)
        self.session.commit()
        return credential

    def test(self, org: Organization, kind: str) -> None:
        self.connectors[kind].test(self.secret(org.id, kind))

    def delete(self, org: Organization, kind: str) -> None:
        self.session.delete(self._get(org.id, kind))
        self.session.commit()

    def secret(self, org_id: int, kind: str) -> dict[str, Any]:
        return self.vault.open(self._get(org_id, kind).secret)

    def own(self, org_id: int, kind: str) -> dict[str, Any] | None:
        """The secret of the organization's own account, None when it uses OnTime's shared one."""
        credential = self._find(org_id, kind)
        return self.vault.open(credential.secret) if credential else None

    def find(self, kind: str, external_id: str) -> tuple[int, dict[str, Any]] | None:
        """Organization and secret of the account an inbound webhook came from."""
        credential = self.session.scalar(select(Credential).filter_by(kind=kind, external_id=external_id))
        return (credential.organization_id, self.vault.open(credential.secret)) if credential else None

    def _find(self, org_id: int, kind: str) -> Credential | None:
        return self.session.scalar(select(Credential).filter_by(organization_id=org_id, kind=kind))

    def _get(self, org_id: int, kind: str) -> Credential:
        credential = self._find(org_id, kind)
        if credential is None:
            raise NotFound("Подключение не найдено")
        return credential
