"""Payment Scenarios and Split Payment Engine (Сценарии оплаты и сплитование).

Business Logic:
===============

### Сценарий А (Scenario A): Оплата ТОЛЬКО комиссии платформы (Услуга на месте)
* Клиент выбирает услугу (напр. 100 BYN).
* Платформа добавляет комиссию (напр. 2 BYN). Итого онлайн: 2 BYN.
* На этапе бронирования эквайер холдирует 2 BYN.
* Администратор подтверждает -> Capture 2 BYN.
* Клиент платит 100 BYN в салоне (терминал, наличные, ЕРИП).
* Администратор отклоняет -> Void/Release холда моментально.
* Экономика:
  - Транзакция: 2 BYN
  - Эквайринг (напр. 2.5%): 0.05 BYN
  - Доход платформы: 1.95 BYN
  - Салон: получает 100 BYN на месте, не участвует в онлайн-эквайринге.

### Сценарий Б (Scenario B): Оплата услуги и комиссии за один раз (Сплитование)
* Клиент выбирает услугу (напр. 100 BYN) + комиссия платформы (напр. 10 BYN). Итого: 110 BYN.
* На этапе бронирования эквайер холдирует 110 BYN.
* Администратор подтверждает -> Capture 110 BYN со сплитом (два IBAN / расчетных счета).
* Экономика:
  - Холдируется: 110 BYN
  - Эквайринг (2.5% от 110 BYN): 2.75 BYN
  - Салон получает: 100 BYN ровно (100% стоимости услуги, без вычета банковской комиссии).
  - Платформа получает: 10 BYN - 2.75 BYN = 7.25 BYN.
* Администратор отклоняет -> Void/Release холда 110 BYN моментально.
* Сплит в API (BePaid, WebPay, Bank Acquiring):
  - Receiver 1 (Салон): Amount = 100.00, Fee = 0.00
  - Receiver 2 (Платформа): Amount = 10.00, Fee = 2.75

### Финансы (Pricing):
* Организация:
  - База: $15 (за администратора)
  - Каждый мастер: $3
  - Каждая услуга: $0.5
* Клиент:
  - Каждая услуга: ПС (Сценарий А или Сценарий Б)
  - AI Result: 29.99 BYN/мес (опционально)
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from core.config import settings
from services.payments.money import money, to_minor, user_fee


class PaymentScenario(str, Enum):
    """Supported payment scenarios."""

    SCENARIO_A = "on_site"  # Commission only online, service paid at venue
    SCENARIO_B = "prepaid"  # Full payment online with split capture

    @classmethod
    def from_str(cls, value: str) -> PaymentScenario:
        normalized = value.strip().lower()
        if normalized in ("scenario_a", "on_site", "a"):
            return cls.SCENARIO_A
        if normalized in ("scenario_b", "prepaid", "b", "split"):
            return cls.SCENARIO_B
        raise ValueError(f"Unknown payment scenario: {value}")


class SplitReceiverType(str, Enum):
    SALON = "salon"
    PLATFORM = "platform"


@dataclass(frozen=True)
class SplitReceiver:
    """A party in a split transaction (Receiver in BePaid / WebPay)."""

    receiver_id: str
    receiver_type: SplitReceiverType
    amount: Decimal
    fee: Decimal
    fee_payer: bool
    description: str

    @property
    def amount_minor(self) -> int:
        return to_minor(self.amount)

    @property
    def fee_minor(self) -> int:
        return to_minor(self.fee)

    def to_bepaid_receiver(self) -> dict[str, Any]:
        """Format for BePaid / WebPay split payment payload."""
        return {
            "id": self.receiver_id,
            "type": self.receiver_type.value,
            "amount": self.amount_minor,
            "fee": self.fee_minor,
            "fee_payer": self.fee_payer,
            "description": self.description,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "receiver_id": self.receiver_id,
            "receiver_type": self.receiver_type.value,
            "amount": str(self.amount),
            "fee": str(self.fee),
            "fee_payer": self.fee_payer,
            "description": self.description,
        }


class PaymentBreakdown(BaseModel):
    """Detailed financial breakdown and split plan for a booking payment."""

    scenario: PaymentScenario
    currency: str = "BYN"
    service_amount: Decimal
    platform_fee_amount: Decimal
    total_online_amount: Decimal
    on_site_amount: Decimal
    acquiring_rate: Decimal
    acquiring_fee_total: Decimal
    platform_gross: Decimal
    platform_net: Decimal
    salon_online_amount: Decimal
    salon_on_site_amount: Decimal
    salon_total_received: Decimal
    receivers: list[dict[str, Any]] = Field(default_factory=list)
    hold_description: str
    capture_description: str
    void_description: str

    model_config = {"arbitrary_types_allowed": True}


DEFAULT_ACQUIRING_RATE = Decimal("0.025")  # 2.5%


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
    svc_amt = money(service_amount)
    acq_rate = Decimal(str(acquiring_rate))

    if isinstance(scenario, str):
        scenario = PaymentScenario.from_str(scenario)

    if platform_fee_amount is None:
        fee_amt = user_fee(svc_amt, settings.platform_fee_rate, settings.platform_fee_floor)
    else:
        fee_amt = money(platform_fee_amount)

    if scenario == PaymentScenario.SCENARIO_A:
        # Scenario A: Platform fee only online, service paid at venue
        online_hold = fee_amt
        on_site = svc_amt
        acq_fee = money(online_hold * acq_rate)
        plat_net = money(online_hold - acq_fee)

        receivers = [
            SplitReceiver(
                receiver_id=platform_receiver_id,
                receiver_type=SplitReceiverType.PLATFORM,
                amount=fee_amt,
                fee=acq_fee,
                fee_payer=True,
                description="Platform commission fee",
            )
        ]

        return PaymentBreakdown(
            scenario=scenario,
            currency=currency,
            service_amount=svc_amt,
            platform_fee_amount=fee_amt,
            total_online_amount=online_hold,
            on_site_amount=on_site,
            acquiring_rate=acq_rate,
            acquiring_fee_total=acq_fee,
            platform_gross=fee_amt,
            platform_net=plat_net,
            salon_online_amount=Decimal("0.00"),
            salon_on_site_amount=svc_amt,
            salon_total_received=svc_amt,
            receivers=[r.to_dict() for r in receivers],
            hold_description=f"Hold platform fee {online_hold} {currency} on client's card.",
            capture_description=f"Capture {online_hold} {currency} to platform account (fee: {acq_fee} {currency}).",
            void_description=f"Release {online_hold} {currency} hold immediately upon rejection.",
        )

    # Scenario B: Full service + platform fee online with split capture
    total_online = money(svc_amt + fee_amt)
    on_site = Decimal("0.00")
    acq_fee = money(total_online * acq_rate)
    plat_net = money(fee_amt - acq_fee)

    # Receiver 1: Salon gets 100% of service price, 0 acquiring fee deducted
    # Receiver 2: Platform gets fee minus entire acquiring fee
    receiver_salon = SplitReceiver(
        receiver_id=salon_receiver_id,
        receiver_type=SplitReceiverType.SALON,
        amount=svc_amt,
        fee=Decimal("0.00"),
        fee_payer=False,
        description="Service payment (100% to salon)",
    )
    receiver_platform = SplitReceiver(
        receiver_id=platform_receiver_id,
        receiver_type=SplitReceiverType.PLATFORM,
        amount=fee_amt,
        fee=acq_fee,
        fee_payer=True,
        description="Platform fee covering total acquiring fee",
    )

    return PaymentBreakdown(
        scenario=scenario,
        currency=currency,
        service_amount=svc_amt,
        platform_fee_amount=fee_amt,
        total_online_amount=total_online,
        on_site_amount=on_site,
        acquiring_rate=acq_rate,
        acquiring_fee_total=acq_fee,
        platform_gross=fee_amt,
        platform_net=plat_net,
        salon_online_amount=svc_amt,
        salon_on_site_amount=Decimal("0.00"),
        salon_total_received=svc_amt,
        receivers=[receiver_salon.to_dict(), receiver_platform.to_dict()],
        hold_description=f"Hold full amount {total_online} {currency} on client's card.",
        capture_description=(
            f"Capture {total_online} {currency} with split: {svc_amt} {currency} to Salon, "
            f"{fee_amt} {currency} to Platform (acquiring fee: {acq_fee} {currency})."
        ),
        void_description=f"Release {total_online} {currency} hold immediately upon rejection.",
    )
