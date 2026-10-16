"""Sign-up of a business (organization + admin) or a marketplace customer."""
from __future__ import annotations

import uuid

from services.exceptions import ConflictError
from services.logging import get_logger

from .base import AbstractRegistrationService
from .common import to_response
from .models import BusinessRegister, CustomerRegister, UserResponse
from .records import BusinessRegistration, CustomerRegistration
from .repository import AbstractUserRepository
from .security import hash_password

log = get_logger(__name__)


class RegistrationService(AbstractRegistrationService):
    def __init__(self, users: AbstractUserRepository) -> None:
        self._users = users

    def register_business(self, data: BusinessRegister) -> UserResponse:
        self._ensure_free(data.email)
        legal_address = data.legal_address.model_dump() if data.legal_address else None
        raw = self._users.create_business_account(
            BusinessRegistration(
                user_id=uuid.uuid4(),
                organization_id=uuid.uuid4(),
                organization_name=data.organization_name,
                timezone=data.timezone,
                email=data.email,
                hashed_password=hash_password(data.password),
                address=data.address.model_dump(),
                legal_form=data.legal_form,
                unp=data.unp,
                legal_address=legal_address,
                registration_date=data.registration_date,
            )
        )
        log.info("business.registered", user_id=str(raw.id))
        return to_response(raw)

    def register_customer(self, data: CustomerRegister) -> UserResponse:
        """A phone number that already has a profile is rejected: until the phone is
        verified (SMS OTP, out of MVP scope) claiming an existing profile would let
        anyone read somebody else's booking history."""
        self._ensure_free(data.email)
        raw = self._users.create_customer_account(
            CustomerRegistration(
                user_id=uuid.uuid4(),
                customer_id=uuid.uuid4(),
                first_name=data.first_name,
                last_name=data.last_name,
                phone=data.phone,
                email=data.email,
                hashed_password=hash_password(data.password),
            )
        )
        log.info("customer.registered", user_id=str(raw.id))
        return to_response(raw)

    def _ensure_free(self, email: str) -> None:
        if self._users.get_by_email(email):
            raise ConflictError("Email already registered")
