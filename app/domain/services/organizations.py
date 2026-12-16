import logging
import re
from itertools import chain, count
from typing import Any

from slugify import slugify
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.entities import Location, Organization, User
from app.domain.errors import Conflict, DomainError, NotFound, RegistryUnavailable, UnpNotFound
from app.domain.ports import CompanyInfo, CompanyRegistry
from app.domain.services.auth import EMAIL_TAKEN, AuthService
from app.domain.services.workflows import WorkflowService

log = logging.getLogger(__name__)


class OrganizationService:
    def __init__(self, session: Session, registry: CompanyRegistry, workflows: WorkflowService) -> None:
        self.session = session
        self.registry = registry
        self.workflows = workflows

    def lookup_unp(self, unp: str) -> CompanyInfo:
        if not re.fullmatch(r"[0-9]{9}", unp):
            raise DomainError("УНП должен состоять из 9 цифр")
        company = self.registry.lookup(unp)
        if company is None:
            raise UnpNotFound
        return company

    def by_slug(self, slug: str) -> Organization:
        org = self.session.scalar(select(Organization).filter_by(slug=slug))
        if org is None:
            raise NotFound("Организация не найдена")
        return org

    def signup(
        self,
        org_name: str,
        unp: str,
        last_name: str,
        first_name: str,
        email: str,
        password: str,
        address: str,
        phone: str,
    ) -> User:
        if self.session.scalar(select(User.id).filter_by(email=email)):
            raise Conflict(EMAIL_TAKEN)
        if self.session.scalar(select(Organization.id).filter_by(unp=unp)):
            raise Conflict("Организация с таким УНП уже зарегистрирована")
        try:
            self.lookup_unp(unp)
            verified = True
        except RegistryUnavailable:
            verified = False
        user = User(
            email=email, password_hash=AuthService.hash_password(password), first_name=first_name, last_name=last_name
        )
        org = Organization(
            owner=user,
            name=org_name,
            slug=self._unique_slug(org_name),
            unp=unp,
            unp_verified=verified,
            address=address,
            phone=phone,
        )
        self.session.add(org)
        self.session.flush()
        self.session.add(Location(organization_id=org.id, name="Основная точка", address=address, phone=phone))
        self.workflows.install_templates(org)
        self.session.commit()
        return user

    def update_settings(self, org: Organization, changes: dict[str, Any]) -> None:
        slug = changes.get("slug", org.slug)
        if slug != org.slug and self.session.scalar(select(Organization.id).filter_by(slug=slug)):
            raise Conflict("Этот адрес страницы уже занят")
        for field, value in changes.items():
            setattr(org, field, value)
        self.session.commit()

    def retry_unverified(self) -> None:
        for org in self.session.scalars(select(Organization).filter_by(unp_verified=False)):
            try:
                org.unp_verified = self.registry.lookup(org.unp) is not None
            except RegistryUnavailable:
                break
            if not org.unp_verified:
                log.warning("UNP %s of organization %s is not in the registry", org.unp, org.id)
        self.session.commit()

    def _unique_slug(self, name: str) -> str:
        base = slugify(name, max_length=34)
        if len(base) < 3:
            base = f"org-{base}".strip("-")
        taken = set(self.session.scalars(select(Organization.slug).where(Organization.slug.startswith(base))))
        return next(slug for slug in chain([base], (f"{base}-{n}" for n in count(2))) if slug not in taken)
