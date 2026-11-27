"""End-to-end HTTP integration tests for the Step 1 FastAPI Telegram Webhook spine."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any, Literal, Optional
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.config import Settings, get_settings
from app.main import create_app
from app.repositories.postgres_repo import ListFilterMode
from app.routers.telegram_webhook import get_task_repo, get_telegram_client, get_utc_clock
from app.schemas.telegram import InboxLogCreate, TaskPriority, TaskRecord

FIXED_NOW_UTC = datetime(2026, 11, 27, 8, 0, 0, tzinfo=timezone.utc)  # Fri 15:00+07:00
AUTHORIZED_CHAT_ID = 99887766
WEBHOOK_SECRET = "super-secret-webhook-token-mark1"


class InMemoryTaskRepo:
    """Deterministic in-memory repository implementing TaskRepositoryProtocol for HTTP tests."""

    def __init__(self) -> None:
        self.logs: dict[int, dict[str, Any]] = {}
        self.seen_update_ids: set[int] = set()
        self.tasks: dict[int, TaskRecord] = {}
        self._next_log_id = 1
        self._next_task_id = 1

    async def insert_inbox_log(self, entry: InboxLogCreate) -> Optional[int]:
        if entry.telegram_update_id is not None:
            if entry.telegram_update_id in self.seen_update_ids:
                return None
            self.seen_update_ids.add(entry.telegram_update_id)

        log_id = self._next_log_id
        self._next_log_id += 1
        self.logs[log_id] = entry.model_dump()
        return log_id

    async def update_inbox_log_result(
        self,
        log_id: int,
        *,
        parsed_intent: str,
        parsed_payload: Optional[dict[str, Any]] = None,
        validation_status: Literal["fast_path", "valid", "validation_failed", "llm_error"] = "fast_path",
        error_message: Optional[str] = None,
        latency_ms: Optional[int] = None,
    ) -> None:
        self.logs[log_id].update(
            {
                "parsed_intent": parsed_intent,
                "parsed_payload": parsed_payload,
                "validation_status": validation_status,
                "error_message": error_message,
                "latency_ms": latency_ms,
            }
        )

    async def create_task(
        self,
        *,
        title: str,
        priority: TaskPriority = "normal",
        due_at: Optional[datetime] = None,
        remind_at: Optional[datetime] = None,
        notes: Optional[str] = None,
        inbox_log_id: Optional[int] = None,
    ) -> TaskRecord:
        tid = self._next_task_id
        self._next_task_id += 1
        rec = TaskRecord(
            id=tid,
            inbox_log_id=inbox_log_id,
            title=title,
            notes=notes,
            priority=priority,
            status="pending",
            due_at=due_at,
            remind_at=remind_at,
            created_at=FIXED_NOW_UTC,
            updated_at=FIXED_NOW_UTC,
        )
        self.tasks[tid] = rec
        return rec

    async def get_task(self, task_id: int) -> Optional[TaskRecord]:
        return self.tasks.get(task_id)

    async def list_pending_tasks(
        self,
        *,
        mode: ListFilterMode,
        now_utc: datetime,
        tz: ZoneInfo,
        limit: int = 30,
    ) -> list[TaskRecord]:
        pending = [t for t in self.tasks.values() if t.status == "pending"]
        if mode == "today":
            local_today = now_utc.astimezone(tz).date()
            cutoff = datetime.combine(
                local_today + timedelta(days=1), time(0, 0), tzinfo=tz
            ).astimezone(timezone.utc)
            pending = [t for t in pending if t.due_at is None or t.due_at < cutoff]
        elif mode == "overdue":
            pending = [t for t in pending if t.due_at is not None and t.due_at < now_utc]
        return sorted(pending, key=lambda t: (t.due_at is None, t.due_at or now_utc, t.id))[:limit]

    async def complete_task(self, task_id: int, now_utc: datetime) -> Optional[TaskRecord]:
        t = self.tasks.get(task_id)
        if not t:
            return None
        updated = t.model_copy(update={"status": "done", "completed_at": now_utc})
        self.tasks[task_id] = updated
        return updated

    async def cancel_task(self, task_id: int) -> Optional[TaskRecord]:
        t = self.tasks.get(task_id)
        if not t:
            return None
        updated = t.model_copy(update={"status": "canceled"})
        self.tasks[task_id] = updated
        return updated

    async def snooze_task(self, task_id: int, new_due_utc: datetime) -> Optional[TaskRecord]:
        t = self.tasks.get(task_id)
        if not t:
            return None
        updated = t.model_copy(
            update={
                "status": "pending",
                "due_at": new_due_utc,
                "remind_at": new_due_utc,
                "reminder_sent_at": None,
            }
        )
        self.tasks[task_id] = updated
        return updated

    async def list_recent_tasks(self, limit: int = 50) -> list[TaskRecord]:
        return sorted(self.tasks.values(), key=lambda t: t.id, reverse=True)[:limit]

    async def list_recent_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        return [
            {"id": lid, **data}
            for lid, data in sorted(self.logs.items(), key=lambda x: x[0], reverse=True)[:limit]
        ]


class RecordingTelegramClient:
    """Captures all outbound messages, edits, and callback toasts."""

    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []
        self.edited_messages: list[dict[str, Any]] = []
        self.callback_toasts: list[dict[str, Any]] = []

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        entry = {"chat_id": chat_id, "text": text, "reply_markup": reply_markup}
        self.sent_messages.append(entry)
        return {"ok": True}

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        entry = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "reply_markup": reply_markup,
        }
        self.edited_messages.append(entry)
        return {"ok": True}

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
    ) -> dict[str, Any]:
        self.callback_toasts.append({"id": callback_query_id, "text": text})
        return {"ok": True}


@pytest.fixture()
def test_env() -> tuple[Any, InMemoryTaskRepo, RecordingTelegramClient]:
    app = create_app(use_lifespan=False)
    repo = InMemoryTaskRepo()
    tg = RecordingTelegramClient()
    settings = Settings(
        database_url="postgresql://postgres:pw@localhost:5432/postgres",
        telegram_bot_token="123456:TEST_TOKEN_VALUE",
        telegram_webhook_secret=WEBHOOK_SECRET,
        allowed_telegram_chat_id=AUTHORIZED_CHAT_ID,
        app_timezone="Asia/Bangkok",
    )

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_task_repo] = lambda: repo
    app.dependency_overrides[get_telegram_client] = lambda: tg
    app.dependency_overrides[get_utc_clock] = lambda: (lambda: FIXED_NOW_UTC)
    return app, repo, tg


async def test_webhook_security_and_unauthorized_chat_filtering(
    test_env: tuple[Any, InMemoryTaskRepo, RecordingTelegramClient],
) -> None:
    app, repo, tg = test_env
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Missing secret header -> 401
        r1 = await client.post("/webhook/telegram", json={"update_id": 1})
        assert r1.status_code == 401

        # 2. Wrong secret header -> 403
        r2 = await client.post(
            "/webhook/telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            json={"update_id": 1},
        )
        assert r2.status_code == 403

        # 3. Valid secret, wrong chat_id -> 200 ignored, zero DB logs
        r3 = await client.post(
            "/webhook/telegram",
            headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET},
            json={
                "update_id": 10,
                "message": {"message_id": 1, "chat": {"id": 111111}, "text": "/add hack"},
            },
        )
        assert r3.status_code == 200
        assert r3.json()["status"] == "ignored_unauthorized_chat"
        assert len(repo.tasks) == 0
        assert len(tg.sent_messages) == 0


async def test_end_to_end_add_dedupe_today_snooze_and_done_callback(
    test_env: tuple[Any, InMemoryTaskRepo, RecordingTelegramClient],
) -> None:
    app, repo, tg = test_env
    headers = {"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET}
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Add a task for today ("อีก 2 ชั่วโมง" from 15:00+07:00 -> 17:00+07:00 == 10:00 UTC)
        add_payload = {
            "update_id": 1001,
            "message": {
                "message_id": 50,
                "chat": {"id": AUTHORIZED_CHAT_ID},
                "text": "/add ปิดเตาอบ อีก 2 ชั่วโมง !ด่วน",
            },
        }
        r_add = await client.post("/webhook/telegram", headers=headers, json=add_payload)
        assert r_add.status_code == 200
        assert r_add.json()["task_id"] == 1
        assert repo.tasks[1].title == "ปิดเตาอบ"
        assert repo.tasks[1].priority == "high"
        assert repo.tasks[1].due_at == datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
        assert tg.sent_messages[-1]["reply_markup"] is not None

        # 2. Replay identical update_id=1001 -> idempotent skip
        r_dup = await client.post("/webhook/telegram", headers=headers, json=add_payload)
        assert r_dup.json()["status"] == "duplicate_update_ignored"
        assert len(repo.tasks) == 1

        # 3. Add a task for tomorrow via `+ ` shorthand ("พรุ่งนี้ 10:00")
        r_tmr = await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 1002,
                "message": {
                    "message_id": 51,
                    "chat": {"id": AUTHORIZED_CHAT_ID},
                    "text": "+ จ่ายค่าเน็ต พรุ่งนี้ 10:00",
                },
            },
        )
        assert r_tmr.json()["task_id"] == 2

        # 4. Run `/today` -> only task #1 appears (task #2 is tomorrow in Asia/Bangkok)
        r_today = await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 1003,
                "message": {
                    "message_id": 52,
                    "chat": {"id": AUTHORIZED_CHAT_ID},
                    "text": "/today",
                },
            },
        )
        assert r_today.json()["count"] == 1
        assert "#1" in tg.sent_messages[-1]["text"]
        assert "#2" not in tg.sent_messages[-1]["text"]

        # 5. Tap inline button `[💤 +1 ชม.]` (`act:snooze1h:1`) -> shifts 10:00 UTC to 11:00 UTC
        r_snooze = await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 1004,
                "callback_query": {
                    "id": "cb_1",
                    "data": "act:snooze1h:1",
                    "message": {"message_id": 99, "chat": {"id": AUTHORIZED_CHAT_ID}},
                },
            },
        )
        assert r_snooze.json()["intent"] == "CALLBACK_SNOOZE_TASK"
        assert repo.tasks[1].due_at == datetime(2026, 11, 27, 11, 0, tzinfo=timezone.utc)

        # 6. Tap inline button `[✅ เสร็จ]` (`act:done:1`) -> marks task #1 done
        r_done_cb = await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 1005,
                "callback_query": {
                    "id": "cb_2",
                    "data": "act:done:1",
                    "message": {"message_id": 99, "chat": {"id": AUTHORIZED_CHAT_ID}},
                },
            },
        )
        assert r_done_cb.json()["intent"] == "CALLBACK_COMPLETE_TASK"
        assert repo.tasks[1].status == "done"
        assert repo.tasks[1].completed_at == FIXED_NOW_UTC
        assert "<s>#1 ปิดเตาอบ</s>" in tg.edited_messages[-1]["text"]

        # 7. Spoken Thai voice command ("เพิ่มงาน โทรหาคุณแม่ พรุ่งนี้ 9 โมงเช้า งานด่วน")
        r_voice_add = await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 1006,
                "message": {
                    "message_id": 53,
                    "chat": {"id": AUTHORIZED_CHAT_ID},
                    "text": "เพิ่มงาน โทรหาคุณแม่ พรุ่งนี้ 9 โมงเช้า งานด่วน",
                },
            },
        )
        assert r_voice_add.json()["intent"] == "CREATE_TASK"
        assert repo.tasks[3].title == "โทรหาคุณแม่"
        assert repo.tasks[3].priority == "high"

        # 8. Spoken Thai completion ("งานที่ 3 เสร็จแล้ว")
        r_voice_done = await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 1007,
                "message": {
                    "message_id": 54,
                    "chat": {"id": AUTHORIZED_CHAT_ID},
                    "text": "งานที่ 3 เสร็จแล้ว",
                },
            },
        )
        assert r_voice_done.json()["intent"] == "COMPLETE_TASK"
        assert repo.tasks[3].status == "done"
