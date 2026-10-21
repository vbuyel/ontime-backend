"""`python -m app.api.telegram set-webhook` points the shared bot at PUBLIC_BASE_URL (for local dev, a cloudflared
tunnel). A business's own bot gets its webhook when the owner connects it."""

import sys

from app.api.deps import shared_bot_id, telegram
from app.config import settings

if __name__ == "__main__":
    if sys.argv[1:] != ["set-webhook"]:
        sys.exit("usage: python -m app.api.telegram set-webhook")
    telegram.set_webhook(f"{settings.public_base_url}/api/telegram/{shared_bot_id}", settings.telegram_webhook_secret)
    print("Webhook set")
