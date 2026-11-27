"""Single-user security guards for Telegram webhook requests."""

import hmac
from typing import Optional

from fastapi import Header, HTTPException, status

from app.config import Settings


def verify_telegram_secret(
    settings: Settings,
    x_telegram_bot_api_secret_token: Optional[str] = Header(default=None),
) -> None:
    """Verify Telegram's webhook secret token in constant time."""
    if not x_telegram_bot_api_secret_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Telegram-Bot-Api-Secret-Token header.",
        )

    is_valid = hmac.compare_digest(
        x_telegram_bot_api_secret_token.encode("utf-8"),
        settings.telegram_webhook_secret.encode("utf-8"),
    )
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid X-Telegram-Bot-Api-Secret-Token header.",
        )


def is_authorized_chat(chat_id: Optional[int], settings: Settings) -> bool:
    """Return True strictly when the incoming Telegram chat matches ALLOWED_TELEGRAM_CHAT_ID."""
    return chat_id is not None and chat_id == settings.allowed_telegram_chat_id
