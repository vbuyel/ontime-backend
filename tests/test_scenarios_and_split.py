"""Unit tests for Scenario A (Platform Fee Only), Scenario B (Split Payment),

Belarusian acquiring blank, and Platform Financial structure rules.
"""
from decimal import Decimal

from services.billing.pricing import organization_quote, pricing_manifest
from services.payments.belarus_gateway import BePaidGateway, HoldRequest
from services.payments.ports import InvalidSignature
from services.payments.scenario_plans import calculate_payment_breakdown
from services.payments.scenarios import (
    PaymentScenario,
    SplitReceiverType,
)


def test_scenario_a_economics():
    """Scenario A: 100 BYN service, 2 BYN platform fee.

    - Online hold: 2 BYN
    - Acquiring fee 2.5%: 0.05 BYN
    - Platform net income: 1.95 BYN
    - Salon receives: 100 BYN on site directly
    """
    breakdown = calculate_payment_breakdown(
        service_amount=Decimal("100.00"),
        platform_fee_amount=Decimal("2.00"),
        scenario=PaymentScenario.SCENARIO_A,
        acquiring_rate=Decimal("0.025"),
        currency="BYN",
    )

    assert breakdown.scenario == PaymentScenario.SCENARIO_A
    assert breakdown.service_amount == Decimal("100.00")
    assert breakdown.platform_fee_amount == Decimal("2.00")
    assert breakdown.total_online_amount == Decimal("2.00")
    assert breakdown.on_site_amount == Decimal("100.00")
    assert breakdown.acquiring_fee_total == Decimal("0.05")
    assert breakdown.platform_gross == Decimal("2.00")
    assert breakdown.platform_net == Decimal("1.95")
    assert breakdown.salon_online_amount == Decimal("0.00")
    assert breakdown.salon_on_site_amount == Decimal("100.00")
    assert breakdown.salon_total_received == Decimal("100.00")
    assert len(breakdown.receivers) == 1
    assert breakdown.receivers[0]["amount"] == "2.00"
    assert breakdown.receivers[0]["fee"] == "0.05"
    assert breakdown.receivers[0]["fee_payer"] is True


def test_scenario_b_economics_and_split():
    """Scenario B: 100 BYN service, 10 BYN platform fee.

    - Online hold: 110 BYN
    - Acquiring fee 2.5% of 110 BYN: 2.75 BYN
    - Salon receives: 100 BYN (100% of service price, 0 fee deducted)
    - Platform receives: 10 BYN - 2.75 BYN = 7.25 BYN
    - Split receivers:
      * Receiver 1 (Salon): Amount = 100.00, Fee = 0.00
      * Receiver 2 (Platform): Amount = 10.00, Fee = 2.75
    """
    breakdown = calculate_payment_breakdown(
        service_amount=Decimal("100.00"),
        platform_fee_amount=Decimal("10.00"),
        scenario=PaymentScenario.SCENARIO_B,
        acquiring_rate=Decimal("0.025"),
        salon_receiver_id="BY00UNBS00000000000000000001",
        platform_receiver_id="BY00UNBS00000000000000000002",
        currency="BYN",
    )

    assert breakdown.scenario == PaymentScenario.SCENARIO_B
    assert breakdown.service_amount == Decimal("100.00")
    assert breakdown.platform_fee_amount == Decimal("10.00")
    assert breakdown.total_online_amount == Decimal("110.00")
    assert breakdown.on_site_amount == Decimal("0.00")
    assert breakdown.acquiring_fee_total == Decimal("2.75")
    assert breakdown.platform_gross == Decimal("10.00")
    assert breakdown.platform_net == Decimal("7.25")
    assert breakdown.salon_online_amount == Decimal("100.00")
    assert breakdown.salon_total_received == Decimal("100.00")

    assert len(breakdown.receivers) == 2
    r_salon = breakdown.receivers[0]
    assert r_salon["receiver_id"] == "BY00UNBS00000000000000000001"
    assert r_salon["receiver_type"] == SplitReceiverType.SALON.value
    assert r_salon["amount"] == "100.00"
    assert r_salon["fee"] == "0.00"
    assert r_salon["fee_payer"] is False

    r_platform = breakdown.receivers[1]
    assert r_platform["receiver_id"] == "BY00UNBS00000000000000000002"
    assert r_platform["receiver_type"] == SplitReceiverType.PLATFORM.value
    assert r_platform["amount"] == "10.00"
    assert r_platform["fee"] == "2.75"
    assert r_platform["fee_payer"] is True


def test_financial_structure_organization():
    """Organization Pricing:

    - Base: $15 (per administrator)
    - Each master: $3
    - Each service: $0.5
    """
    # 0 masters, 0 services -> $15
    quote_0 = organization_quote(personnel_count=0, service_count=0)
    assert quote_0["base_amount"] == Decimal("15.00")
    assert quote_0["personnel_amount"] == Decimal("0.00")
    assert quote_0["service_amount"] == Decimal("0.00")
    assert quote_0["monthly_amount"] == Decimal("15.00")

    # 4 masters, 10 services -> $15 + 4*$3 + 10*$0.5 = 15 + 12 + 5 = $32.00
    quote = organization_quote(personnel_count=4, service_count=10)
    assert quote["base_amount"] == Decimal("15.00")
    assert quote["personnel_count"] == 4
    assert quote["personnel_unit_amount"] == Decimal("3.00")
    assert quote["personnel_amount"] == Decimal("12.00")
    assert quote["service_count"] == 10
    assert quote["service_unit_amount"] == Decimal("0.50")
    assert quote["service_amount"] == Decimal("5.00")
    assert quote["monthly_amount"] == Decimal("32.00")


def test_pricing_manifest():
    manifest = pricing_manifest()
    assert manifest["organization"]["base_amount"] == Decimal("15.00")
    assert manifest["organization"]["personnel_unit_amount"] == Decimal("3.00")
    assert manifest["organization"]["service_unit_amount"] == Decimal("0.50")
    assert manifest["client"]["ai_result"]["amount"] == Decimal("29.99")
    assert manifest["client"]["ai_result"]["currency"] == "BYN"
    assert "scenario_a" in manifest["client"]["service_payment_scenarios"]
    assert "scenario_b" in manifest["client"]["service_payment_scenarios"]


def test_bepaid_gateway_blank_operations():
    gateway = BePaidGateway(shop_id="test_shop", secret_key="test_secret")

    # 1. Hold
    hold_intent = gateway.create_hold(
        HoldRequest(
            amount=Decimal("110.00"),
            currency="BYN",
            customer_email="client@test.by",
            customer_name="Ivan Ivanov",
            description="Booking test",
            return_url="http://localhost:3000/booking/done",
            notification_url="http://localhost:8000/api/v1/webhooks/bepaid",
            metadata={"booking_id": "123"},
            idempotency_key="hold:123",
        )
    )
    assert hold_intent.id.startswith("bepaid_token_")
    assert hold_intent.status == "requires_payment_method"

    # 2. Capture split
    breakdown = calculate_payment_breakdown(
        service_amount=Decimal("100.00"),
        platform_fee_amount=Decimal("10.00"),
        scenario=PaymentScenario.SCENARIO_B,
    )
    cap_intent = gateway.capture_split(
        hold_token=hold_intent.id,
        amount=breakdown.total_online_amount,
        currency="BYN",
        receivers=breakdown.receivers,
        idempotency_key="cap:123",
    )
    assert cap_intent.status == "succeeded"

    # 3. Void hold
    void_res = gateway.void_hold(hold_token=hold_intent.id, reason="Admin rejected")
    assert void_res is True

    # 4. Webhook verification
    import hashlib
    import hmac

    payload = b'{"event":"payment.succeeded"}'
    valid_sig = hmac.new(b"test_secret", payload, hashlib.sha256).hexdigest()
    verified = gateway.verify_webhook(payload, valid_sig)
    assert verified["event"] == "payment.succeeded"

    try:
        gateway.verify_webhook(payload, "invalid_signature")
        assert False, "Should raise InvalidSignature"
    except InvalidSignature:
        pass
