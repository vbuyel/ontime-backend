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

from services.payments.money import to_minor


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
