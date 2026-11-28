"""Telegram Webhook endpoint with secret-token guard, Chat ID lock, and idempotent dispatch."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from fastapi import APIRouter, Depends, Header, Request

from app.config import Settings, get_settings
from app.repositories.postgres_repo import TaskRepositoryProtocol
from app.schemas.telegram import TelegramUpdate
from app.security import is_authorized_chat, verify_telegram_secret
from app.services.fast_path_service import FastPathService
from app.services.telegram_client import TelegramClientProtocol

logger = logging.getLogger(__name__)

router = APIRouter(tags=["telegram"])


def get_task_repo(request: Request) -> TaskRepositoryProtocol:
    repo: TaskRepositoryProtocol = request.app.state.task_repo
    return repo


def get_telegram_client(request: Request) -> TelegramClientProtocol:
    client: TelegramClientProtocol = request.app.state.telegram_client
    return client


def get_utc_clock() -> Callable[[], datetime]:
    return lambda: datetime.now(timezone.utc)


@router.post("/webhook/telegram")
async def telegram_webhook(
    update: TelegramUpdate,
    request: Request = None,  # type: ignore[assignment]
    settings: Settings = Depends(get_settings),
    repo: TaskRepositoryProtocol = Depends(get_task_repo),
    telegram: TelegramClientProtocol = Depends(get_telegram_client),
    clock: Callable[[], datetime] = Depends(get_utc_clock),
    x_telegram_bot_api_secret_token: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    """Receive Telegram Bot updates via HTTPS webhook."""
    verify_telegram_secret(settings, x_telegram_bot_api_secret_token)

    chat_id = update.effective_chat_id
    if not is_authorized_chat(chat_id, settings):
        logger.warning(
            "Ignored Telegram update_id=%s from unauthorized chat_id=%s",
            update.update_id,
            chat_id,
        )
        # Return 200 OK so Telegram does not retry unauthorized chats
        return {"ok": True, "status": "ignored_unauthorized_chat"}

    ai_parser = getattr(request.app.state, "ai_parser", None) if request is not None else None
    service = FastPathService(repo=repo, telegram=telegram, tz=settings.tzinfo, ai_parser=ai_parser)
    try:
        result = await service.process_update(update, now_utc=clock())
        return {"ok": True, **result}
    except Exception:
        logger.exception("Unhandled error processing Telegram update_id=%s", update.update_id)
        # Return 200 OK to prevent endless Telegram webhook retry loops while preserving error logs
        return {"ok": False, "status": "internal_error"}
