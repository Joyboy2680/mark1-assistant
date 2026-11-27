"""Telegram Bot API webhook schemas and internal domain records."""

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class TelegramChat(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    type: Optional[str] = None


class TelegramMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message_id: int
    chat: TelegramChat
    date: Optional[int] = None
    text: Optional[str] = None
    caption: Optional[str] = None


class TelegramCallbackQuery(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    data: Optional[str] = None
    message: Optional[TelegramMessage] = None


class TelegramUpdate(BaseModel):
    """Subset of Telegram Update object needed by Mark 1."""

    model_config = ConfigDict(extra="ignore")

    update_id: int
    message: Optional[TelegramMessage] = None
    edited_message: Optional[TelegramMessage] = None
    callback_query: Optional[TelegramCallbackQuery] = None

    @property
    def effective_chat_id(self) -> Optional[int]:
        if self.message is not None:
            return self.message.chat.id
        if self.callback_query is not None and self.callback_query.message is not None:
            return self.callback_query.message.chat.id
        if self.edited_message is not None:
            return self.edited_message.chat.id
        return None


TaskStatus = Literal["pending", "done", "canceled"]
TaskPriority = Literal["low", "normal", "high"]
ValidationStatus = Literal["fast_path", "valid", "validation_failed", "llm_error"]


class TaskRecord(BaseModel):
    """Typed representation of a row in `tasks`."""

    id: int
    inbox_log_id: Optional[int] = None
    title: str
    notes: Optional[str] = None
    status: TaskStatus = "pending"
    priority: TaskPriority = "normal"
    due_at: Optional[datetime] = None
    remind_at: Optional[datetime] = None
    reminder_sent_at: Optional[datetime] = None
    recurrence_rule: Optional[str] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class InboxLogCreate(BaseModel):
    """Input payload for inserting an audit entry in `inbox_logs`."""

    telegram_update_id: Optional[int] = None
    source: Literal["telegram", "web", "cron"] = "telegram"
    raw_text: str = Field(..., min_length=1)
    parsed_intent: Optional[str] = None
    parsed_payload: Optional[dict[str, Any]] = None
    validation_status: ValidationStatus = "fast_path"
    error_message: Optional[str] = None
    latency_ms: Optional[int] = None
