"""Inbound webhooks (Stripe, Viber, Telegram). Public, authenticated by signature/secret."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request

from api.dependencies import (
    get_stripe_webhook_service,
    get_telegram_service,
    get_viber_service,
)
from core.config import settings
from services.messaging.telegram import valid_secret
from services.messaging.viber import valid_signature
from services.payments.protocols import InvalidSignature

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/stripe")
async def stripe_webhook(request: Request, webhooks=Depends(get_stripe_webhook_service)) -> dict:
    """Verify the signature, store the event (idempotent by event id) and return 200 fast.
    The event is processed by the worker."""
    payload = await request.body()
    try:
        created = webhooks.receive(payload, request.headers.get("stripe-signature"))
    except InvalidSignature:
        raise HTTPException(status_code=400, detail="Invalid signature") from None
    return {"received": True, "duplicate": not created}


@router.post("/viber")
async def viber_webhook(request: Request, viber=Depends(get_viber_service)) -> dict:
    body = await request.body()
    if not valid_signature(
        body, request.headers.get("x-viber-content-signature"), settings.viber_auth_token
    ):
        raise HTTPException(status_code=403, detail="Invalid signature")
    try:
        viber.handle_webhook(json.loads(body))
    except ValueError:
        raise HTTPException(status_code=400, detail="Malformed body") from None
    return {"status": 0}


@router.post("/telegram")
async def telegram_webhook(request: Request, telegram=Depends(get_telegram_service)) -> dict:
    if not valid_secret(request.headers.get("x-telegram-bot-api-secret-token")):
        raise HTTPException(status_code=403, detail="Invalid secret")
    try:
        update = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Malformed body") from None
    telegram.handle_update(update)
    return {"ok": True}
