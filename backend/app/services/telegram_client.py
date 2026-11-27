"""Outbound Telegram Bot API client with HTML-safe formatting and Inline Keyboards."""

from __future__ import annotations

import html
import logging
from typing import Any, Optional, Protocol

import httpx

logger = logging.getLogger(__name__)


def build_task_action_keyboard(task_id: int) -> dict[str, Any]:
    """Build low-friction inline action buttons (<= 64-byte callback_data)."""
    return {
        "inline_keyboard": [
            [
                {"text": "✅ เสร็จ", "callback_data": f"act:done:{task_id}"},
                {"text": "💤 +15 นาที", "callback_data": f"act:snooze15m:{task_id}"},
                {"text": "💤 +1 ชม.", "callback_data": f"act:snooze1h:{task_id}"},
                {"text": "🗑 ยกเลิก", "callback_data": f"act:cancel:{task_id}"},
            ]
        ]
    }


def escape_html(value: str) -> str:
    """Escape dynamic text safely for Telegram HTML parse_mode."""
    return html.escape(value, quote=False)


class TelegramClientProtocol(Protocol):
    """Interface for outbound Telegram messaging."""

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]: ...

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]: ...

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
    ) -> dict[str, Any]: ...


class TelegramBotClient:
    """Async httpx client for Telegram Bot API."""

    def __init__(
        self,
        bot_token: str,
        http_client: httpx.AsyncClient,
        *,
        dry_run: bool = False,
    ) -> None:
        self._base_url = f"https://api.telegram.org/bot{bot_token}"
        self._http = http_client
        self._dry_run = dry_run

    async def _post(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self._dry_run:
            logger.info("[TELEGRAM_DRY_RUN] %s payload=%s", method, payload)
            return {"ok": True, "dry_run": True, "method": method, "payload": payload}

        resp = await self._http.post(
            f"{self._base_url}/{method}",
            json=payload,
            timeout=10.0,
        )
        if resp.status_code >= 400:
            logger.error(
                "Telegram API error method=%s status=%s body=%s",
                method,
                resp.status_code,
                resp.text,
            )
            resp.raise_for_status()
        return dict(resp.json())

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return await self._post("sendMessage", payload)

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return await self._post("editMessageText", payload)

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        return await self._post("answerCallbackQuery", payload)
