"""Stripe Connect (5.2): the business's own account for prepaid visits."""
from __future__ import annotations

from typing import Any

from core.config import settings
from services.exceptions import NotFoundError
from services.payments.ports import PaymentGateway
from services.payments.webhooks_base import StripeEventConsumer

from .base import AbstractConnectService
from .repository import AbstractBillingRepository
from .stripe_status import parse_uuid


class ConnectService(AbstractConnectService, StripeEventConsumer):
    event_types = ("account.updated",)

    def __init__(self, store: AbstractBillingRepository, gateway: PaymentGateway) -> None:
        self._store = store
        self._gateway = gateway

    def onboarding_link(self, organization_id: str, admin_email: str | None) -> str:
        org_id = parse_uuid(organization_id)
        org = self._store.get_organization(org_id)
        if org is None:
            raise NotFoundError("Organization not found")
        account = org.stripe_account_id
        if not account:
            created = self._gateway.create_connect_account(
                email=admin_email,
                metadata={"organization_id": organization_id},
                idempotency_key=f"connect-account:{organization_id}",
            )
            account = self._store.set_stripe_account(org_id, created)
        return self._gateway.create_account_link(
            account_id=account,
            refresh_url=f"{settings.frontend_url}/billing/connect?refresh=1",
            return_url=f"{settings.frontend_url}/billing/connect?done=1",
        )

    def connect_status(self, organization_id: str) -> dict[str, bool]:
        org = self._store.get_organization(parse_uuid(organization_id))
        if org is None:
            raise NotFoundError("Organization not found")
        return {
            "connected": bool(org.stripe_account_id),
            "charges_enabled": org.charges_enabled,
            "payouts_enabled": org.payouts_enabled,
        }

    def consume(self, event_type: str, obj: dict[str, Any]) -> None:
        self._store.update_connect_status(
            obj["id"],
            charges=bool(obj.get("charges_enabled")),
            payouts=bool(obj.get("payouts_enabled")),
        )
