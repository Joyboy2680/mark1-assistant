"""One-command helper to register or inspect your Telegram Bot HTTPS webhook."""

from __future__ import annotations

import argparse
import sys

import httpx

from app.config import get_settings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Register Mark 1 Telegram webhook with secret_token protection."
    )
    parser.add_argument(
        "--public-base-url",
        required=True,
        help="Public HTTPS origin (e.g., https://mark1-api.onrender.com)",
    )
    args = parser.parse_args()

    base_url = args.public_base_url.rstrip("/")
    if not base_url.startswith("https://"):
        print("Error: --public-base-url must start with https://", file=sys.stderr)
        return 1

    settings = get_settings()
    webhook_url = f"{base_url}/webhook/telegram"
    api_base = f"https://api.telegram.org/bot{settings.telegram_bot_token}"

    resp = httpx.post(
        f"{api_base}/setWebhook",
        json={
            "url": webhook_url,
            "secret_token": settings.telegram_webhook_secret,
            "allowed_updates": ["message", "edited_message", "callback_query"],
            "drop_pending_updates": False,
        },
        timeout=15.0,
    )
    print(f"setWebhook HTTP {resp.status_code}: {resp.text}")
    resp.raise_for_status()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
