"""How each payment scenario splits the money (Strategy). See ``scenarios`` for the rules."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from core.config import settings

from .money import money, user_fee
from .scenarios import (
    DEFAULT_ACQUIRING_RATE,
    PaymentBreakdown,
    PaymentScenario,
    SplitReceiver,
    SplitReceiverType,
)

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class BreakdownInput:
    service: Decimal
    fee: Decimal
    rate: Decimal
    currency: str
    salon_id: str
    platform_id: str

    def platform_receiver(self, acquiring: Decimal, description: str) -> SplitReceiver:
        """The platform takes the fee and pays the whole acquiring fee."""
        return SplitReceiver(
            receiver_id=self.platform_id,
            receiver_type=SplitReceiverType.PLATFORM,
            amount=self.fee,
            fee=acquiring,
            fee_payer=True,
            description=description,
        )


class ScenarioPlan(ABC):
    scenario: PaymentScenario

    def breakdown(self, i: BreakdownInput) -> PaymentBreakdown:
        online = self.online_amount(i)
        acquiring = money(online * i.rate)
        shares: dict[str, Any] = {
            **_salon_share(i, online - i.fee),
            **self.descriptions(i, online, acquiring),
        }
        return PaymentBreakdown(
            scenario=self.scenario,
            currency=i.currency,
            service_amount=i.service,
            platform_fee_amount=i.fee,
            total_online_amount=online,
            acquiring_rate=i.rate,
            acquiring_fee_total=acquiring,
            platform_gross=i.fee,
            platform_net=money(i.fee - acquiring),
            receivers=[r.to_dict() for r in self.receivers(i, acquiring)],
            **shares,
        )

    @abstractmethod
    def online_amount(self, i: BreakdownInput) -> Decimal:
        """What is held on the client's card."""

    @abstractmethod
    def receivers(self, i: BreakdownInput, acquiring: Decimal) -> list[SplitReceiver]: ...

    @abstractmethod
    def descriptions(
        self, i: BreakdownInput, online: Decimal, acquiring: Decimal
    ) -> dict[str, str]:
        """``hold_description``, ``capture_description``, ``void_description``."""


def _salon_share(i: BreakdownInput, salon_online: Decimal) -> dict[str, Decimal]:
    """The salon always ends up with the full service price, online or at the venue."""
    return {
        "on_site_amount": i.service - salon_online,
        "salon_online_amount": salon_online,
        "salon_on_site_amount": i.service - salon_online,
        "salon_total_received": i.service,
    }


class OnSitePlan(ScenarioPlan):
    """Scenario A: only the platform fee online; the service is paid at the venue."""

    scenario = PaymentScenario.SCENARIO_A

    def online_amount(self, i: BreakdownInput) -> Decimal:
        return i.fee

    def receivers(self, i: BreakdownInput, acquiring: Decimal) -> list[SplitReceiver]:
        return [i.platform_receiver(acquiring, "Platform commission fee")]

    def descriptions(
        self, i: BreakdownInput, online: Decimal, acquiring: Decimal
    ) -> dict[str, str]:
        c = i.currency
        return {
            "hold_description": f"Hold platform fee {online} {c} on client's card.",
            "capture_description": (
                f"Capture {online} {c} to platform account (fee: {acquiring} {c})."
            ),
            "void_description": f"Release {online} {c} hold immediately upon rejection.",
        }


class PrepaidPlan(ScenarioPlan):
    """Scenario B: service plus fee online, captured with a split."""

    scenario = PaymentScenario.SCENARIO_B

    def online_amount(self, i: BreakdownInput) -> Decimal:
        return money(i.service + i.fee)

    def receivers(self, i: BreakdownInput, acquiring: Decimal) -> list[SplitReceiver]:
        # The salon gets 100% of the service price; the platform pays the acquiring fee.
        salon = SplitReceiver(
            receiver_id=i.salon_id,
            receiver_type=SplitReceiverType.SALON,
            amount=i.service,
            fee=ZERO,
            fee_payer=False,
            description="Service payment (100% to salon)",
        )
        return [salon, i.platform_receiver(acquiring, "Platform fee covering total acquiring fee")]

    def descriptions(
        self, i: BreakdownInput, online: Decimal, acquiring: Decimal
    ) -> dict[str, str]:
        c = i.currency
        return {
            "hold_description": f"Hold full amount {online} {c} on client's card.",
            "capture_description": (
                f"Capture {online} {c} with split: {i.service} {c} to Salon, "
                f"{i.fee} {c} to Platform (acquiring fee: {acquiring} {c})."
            ),
            "void_description": f"Release {online} {c} hold immediately upon rejection.",
        }


PLANS: dict[PaymentScenario, ScenarioPlan] = {
    PaymentScenario.SCENARIO_A: OnSitePlan(),
    PaymentScenario.SCENARIO_B: PrepaidPlan(),
}


def calculate_payment_breakdown(
    service_amount: Decimal | float | int | str,
    platform_fee_amount: Decimal | float | int | str | None = None,
    scenario: PaymentScenario | str = PaymentScenario.SCENARIO_A,
    acquiring_rate: Decimal | float = DEFAULT_ACQUIRING_RATE,
    salon_receiver_id: str = "SALON_ACCOUNT_IBAN",
    platform_receiver_id: str = "PLATFORM_ACCOUNT_IBAN",
    currency: str = "BYN",
) -> PaymentBreakdown:
    """Calculate exact economics, funds distribution, and split receivers for a booking."""
    service = money(service_amount)
    if isinstance(scenario, str):
        scenario = PaymentScenario.from_str(scenario)
    fee = _platform_fee(service, platform_fee_amount)
    rate = Decimal(str(acquiring_rate))
    receivers = (salon_receiver_id, platform_receiver_id)
    plan_input = BreakdownInput(service, fee, rate, currency, *receivers)
    return PLANS[scenario].breakdown(plan_input)


def _platform_fee(service: Decimal, given: Decimal | float | int | str | None) -> Decimal:
    """The given fee, or the user fee of the service price."""
    if given is not None:
        return money(given)
    return user_fee(service, settings.platform_fee_rate, settings.platform_fee_floor)
