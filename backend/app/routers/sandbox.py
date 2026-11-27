"""Interactive Web Sandbox router for testing the real Step 1 FastAPI + Webhook pipeline in a browser."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.repositories.postgres_repo import TaskRepositoryProtocol
from app.repositories.sqlite_repo import SqliteTaskRepository
from app.routers.telegram_webhook import get_task_repo, telegram_webhook
from app.schemas.telegram import TelegramUpdate
from app.services.telegram_client import TelegramClientProtocol
from app.utils.thai_datetime import format_bangkok_dt

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

router = APIRouter(tags=["sandbox"])


class SandboxChatRecorder:
    """In-memory transcript of simulated Telegram bubbles & inline keyboards, wrapping real TelegramClient."""

    def __init__(self, delegate: TelegramClientProtocol) -> None:
        self._delegate = delegate
        self.messages: list[dict[str, Any]] = []
        self.last_toast: Optional[str] = None
        self.next_update_id: int = 50001
        self.next_message_id: int = 1
        self.last_user_payload: Optional[dict[str, Any]] = None

    def allocate_update_id(self) -> int:
        uid = self.next_update_id
        self.next_update_id += 1
        return uid

    def allocate_message_id(self) -> int:
        mid = self.next_message_id
        self.next_message_id += 1
        return mid

    def record_user_bubble(self, text: str, update_id: int, message_id: int) -> None:
        self.messages.append(
            {
                "message_id": message_id,
                "role": "user",
                "html": text,
                "update_id": update_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "reply_markup": None,
            }
        )

    def reset(self) -> None:
        self.messages.clear()
        self.last_toast = None
        self.last_user_payload = None

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        mid = self.allocate_message_id()
        self.messages.append(
            {
                "message_id": mid,
                "role": "bot",
                "html": text,
                "reply_markup": reply_markup,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        )
        return await self._delegate.send_message(chat_id, text, reply_markup=reply_markup)

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        for msg in reversed(self.messages):
            if msg["message_id"] == message_id and msg["role"] == "bot":
                msg["html"] = text
                msg["reply_markup"] = reply_markup
                msg["edited"] = True
                break
        return await self._delegate.edit_message_text(
            chat_id, message_id, text, reply_markup=reply_markup
        )

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
    ) -> dict[str, Any]:
        self.last_toast = text
        return await self._delegate.answer_callback_query(callback_query_id, text)


class SandboxSendRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)


class SandboxCallbackRequest(BaseModel):
    message_id: int
    callback_data: str = Field(..., min_length=1, max_length=64)


class SandboxProbeRequest(BaseModel):
    probe_type: Literal["duplicate_update", "unauthorized_chat", "invalid_secret"]


def _get_recorder(request: Request) -> SandboxChatRecorder:
    recorder: Optional[SandboxChatRecorder] = getattr(request.app.state, "sandbox_recorder", None)
    if recorder is None:
        raise HTTPException(status_code=404, detail="Web Sandbox is disabled.")
    return recorder


@router.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def sandbox_index(settings: Settings = Depends(get_settings)) -> FileResponse:
    if not settings.enable_web_sandbox:
        raise HTTPException(status_code=404, detail="Web Sandbox is disabled.")
    return FileResponse(STATIC_DIR / "sandbox.html")


@router.get("/api/sandbox/state")
async def sandbox_state(
    request: Request,
    settings: Settings = Depends(get_settings),
    repo: TaskRepositoryProtocol = Depends(get_task_repo),
) -> dict[str, Any]:
    recorder = _get_recorder(request)
    now_utc = datetime.now(timezone.utc)
    tz = settings.tzinfo

    tasks = await repo.list_recent_tasks(limit=50)
    logs = await repo.list_recent_logs(limit=50)

    serialized_tasks = [
        {
            "id": t.id,
            "title": t.title,
            "status": t.status,
            "priority": t.priority,
            "due_at_bangkok": format_bangkok_dt(t.due_at, tz) if t.due_at else None,
            "due_at_utc": t.due_at.isoformat() if t.due_at else None,
            "completed_at_utc": t.completed_at.isoformat() if t.completed_at else None,
        }
        for t in tasks
    ]

    return {
        "server_time_bangkok": now_utc.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S %Z"),
        "timezone": settings.app_timezone,
        "db_engine": "SQLite (Local Sandbox)" if settings.is_sqlite else "PostgreSQL (Supabase)",
        "authorized_chat_id": settings.allowed_telegram_chat_id,
        "messages": recorder.messages,
        "tasks": serialized_tasks,
        "inbox_logs": logs,
        "can_replay_duplicate": recorder.last_user_payload is not None,
    }


@router.post("/api/sandbox/send")
async def sandbox_send_message(
    body: SandboxSendRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    repo: TaskRepositoryProtocol = Depends(get_task_repo),
) -> dict[str, Any]:
    recorder = _get_recorder(request)
    recorder.last_toast = None

    update_id = recorder.allocate_update_id()
    message_id = recorder.allocate_message_id()
    raw_payload = {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "chat": {"id": settings.allowed_telegram_chat_id, "type": "private"},
            "text": body.text,
        },
    }
    recorder.last_user_payload = raw_payload
    recorder.record_user_bubble(body.text, update_id=update_id, message_id=message_id)

    update_obj = TelegramUpdate.model_validate(raw_payload)
    webhook_result = await telegram_webhook(
        update=update_obj,
        settings=settings,
        repo=repo,
        telegram=recorder,
        clock=lambda: datetime.now(timezone.utc),
        x_telegram_bot_api_secret_token=settings.telegram_webhook_secret,
    )
    return {"webhook_response": webhook_result, "toast": recorder.last_toast}


@router.post("/api/sandbox/callback")
async def sandbox_tap_callback(
    body: SandboxCallbackRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    repo: TaskRepositoryProtocol = Depends(get_task_repo),
) -> dict[str, Any]:
    recorder = _get_recorder(request)
    recorder.last_toast = None

    update_id = recorder.allocate_update_id()
    update_obj = TelegramUpdate.model_validate(
        {
            "update_id": update_id,
            "callback_query": {
                "id": f"sandbox_cb_{update_id}",
                "data": body.callback_data,
                "message": {
                    "message_id": body.message_id,
                    "chat": {"id": settings.allowed_telegram_chat_id, "type": "private"},
                },
            },
        }
    )
    webhook_result = await telegram_webhook(
        update=update_obj,
        settings=settings,
        repo=repo,
        telegram=recorder,
        clock=lambda: datetime.now(timezone.utc),
        x_telegram_bot_api_secret_token=settings.telegram_webhook_secret,
    )
    return {"webhook_response": webhook_result, "toast": recorder.last_toast}


@router.post("/api/sandbox/probe")
async def sandbox_security_probe(
    body: SandboxProbeRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    repo: TaskRepositoryProtocol = Depends(get_task_repo),
) -> dict[str, Any]:
    recorder = _get_recorder(request)

    if body.probe_type == "duplicate_update":
        if recorder.last_user_payload is None:
            return {
                "http_status": 400,
                "result": {"detail": "ส่งข้อความอย่างน้อย 1 ครั้งก่อนเพื่อทดสอบส่งซ้ำ (Replay)"},
            }
        update_obj = TelegramUpdate.model_validate(recorder.last_user_payload)
        res = await telegram_webhook(
            update=update_obj,
            settings=settings,
            repo=repo,
            telegram=recorder,
            clock=lambda: datetime.now(timezone.utc),
            x_telegram_bot_api_secret_token=settings.telegram_webhook_secret,
        )
        return {"http_status": 200, "result": res}

    if body.probe_type == "unauthorized_chat":
        update_obj = TelegramUpdate.model_validate(
            {
                "update_id": recorder.allocate_update_id(),
                "message": {
                    "message_id": 999,
                    "chat": {"id": 77777777, "type": "private"},
                    "text": "/add แอบสั่งงานจากคนอื่น",
                },
            }
        )
        res = await telegram_webhook(
            update=update_obj,
            settings=settings,
            repo=repo,
            telegram=recorder,
            clock=lambda: datetime.now(timezone.utc),
            x_telegram_bot_api_secret_token=settings.telegram_webhook_secret,
        )
        return {"http_status": 200, "result": res}

    # invalid_secret
    try:
        update_obj = TelegramUpdate.model_validate({"update_id": recorder.allocate_update_id()})
        await telegram_webhook(
            update=update_obj,
            settings=settings,
            repo=repo,
            telegram=recorder,
            clock=lambda: datetime.now(timezone.utc),
            x_telegram_bot_api_secret_token="forged-wrong-secret-token",
        )
        return {"http_status": 200, "result": {"unexpected": True}}
    except HTTPException as exc:
        return {"http_status": exc.status_code, "result": {"detail": exc.detail}}


@router.post("/api/sandbox/reset")
async def sandbox_reset(
    request: Request,
    repo: TaskRepositoryProtocol = Depends(get_task_repo),
) -> dict[str, Any]:
    recorder = _get_recorder(request)
    recorder.reset()
    if isinstance(repo, SqliteTaskRepository):
        repo.reset_all()
    return {"ok": True}
