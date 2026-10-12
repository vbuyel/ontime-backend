"""Inbound webhooks (Stripe, Telegram). Public, authenticated by signature/secret."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from api.dependencies import get_stripe_webhook_service, get_telegram_service
from services.messaging.telegram import valid_secret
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


@router.post("/telegram")
async def telegram_webhook(request: Request, telegram=Depends(get_telegram_service)) -> dict:
    if not valid_secret(request.headers.get("x-telegram-bot-api-secret-token")):
        raise HTTPException(status_code=403, detail="Invalid secret")
    try:
        update = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Malformed body") from None
    if not isinstance(update, dict):
        raise HTTPException(status_code=400, detail="Malformed body")
    # Stored and acknowledged at once; the Bot API calls happen in the worker.
    telegram.receive(update)
    return {"ok": True}
