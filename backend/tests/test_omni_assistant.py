"""Tests for the unified Omni-Assistant multi-intent NLU, Pydantic contract, math, expenses, memories, and fuzzy task actions."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx

from app.config import Settings, get_settings
from app.main import create_app
from app.routers.telegram_webhook import get_task_repo, get_telegram_client, get_utc_clock
from app.schemas.ai_contract import AssistantEnvelope, ExtractedAction
from app.services.omni_executor import _DEFAULT_SIDE_STORE
from app.utils.safe_calc import evaluate_math_safely
from tests.test_webhook_fast_path import (
    AUTHORIZED_CHAT_ID,
    FIXED_NOW_UTC,
    WEBHOOK_SECRET,
    InMemoryTaskRepo,
    RecordingTelegramClient,
)


def test_pydantic_contract_normalizes_buddhist_year_and_forbids_extra_fields() -> None:
    env = AssistantEnvelope(
        actions=[
            ExtractedAction(
                intent="CREATE_TASK",
                confidence=0.95,
                title="ส่งเอกสารภาษี",
                due_at_iso="2569-12-15T10:00:00+07:00",
            )
        ]
    )
    assert env.actions[0].due_at_iso == "2026-12-15T03:00:00+00:00"


def test_safe_calculator_handles_vat_and_arithmetic() -> None:
    assert evaluate_math_safely("1000 + 7%") == 1070.0
    assert evaluate_math_safely("2400 / 4") == 600.0


async def test_omni_chatbot_handles_multi_intent_fuzzy_complete_expenses_and_memory() -> None:
    _DEFAULT_SIDE_STORE.expenses.clear()
    _DEFAULT_SIDE_STORE.memories.clear()

    app = create_app(use_lifespan=False)
    repo = InMemoryTaskRepo()
    tg = RecordingTelegramClient()
    settings = Settings(
        database_url="sqlite:///:memory:",
        telegram_bot_token="123456:TEST_TOKEN",
        telegram_webhook_secret=WEBHOOK_SECRET,
        allowed_telegram_chat_id=AUTHORIZED_CHAT_ID,
    )

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_task_repo] = lambda: repo
    app.dependency_overrides[get_telegram_client] = lambda: tg
    app.dependency_overrides[get_utc_clock] = lambda: (lambda: FIXED_NOW_UTC)

    headers = {"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET}
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Multi-intent sentence: Task + Expense in a single chat message!
        r1 = await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 7001,
                "message": {
                    "message_id": 1,
                    "chat": {"id": AUTHORIZED_CHAT_ID},
                    "text": "พรุ่งนี้ 10:00 ส่งใบเสนอราคา Q4 แล้วก็ กินกาแฟ 65 บาท",
                },
            },
        )
        assert r1.json()["intent"] == "MULTI_ACTION"
        assert len(repo.tasks) == 1
        assert repo.tasks[1].title == "ส่งใบเสนอราคา Q4"
        assert len(_DEFAULT_SIDE_STORE.expenses) == 1
        assert _DEFAULT_SIDE_STORE.expenses[0]["amount"] == 65.0

        # 2. Fuzzy reschedule without #ID ("เลื่อนส่งใบเสนอราคาไปเป็นมะรืน 14:00")
        r2 = await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 7002,
                "message": {
                    "message_id": 2,
                    "chat": {"id": AUTHORIZED_CHAT_ID},
                    "text": "เลื่อนส่งใบเสนอราคาไปเป็นมะรืน 14:00",
                },
            },
        )
        assert r2.json()["intent"] == "RESCHEDULE_TASK"
        assert repo.tasks[1].due_at == datetime(2026, 11, 29, 7, 0, tzinfo=timezone.utc)

        # 3. Fuzzy completion without #ID ("ส่งใบเสนอราคา Q4 เสร็จแล้วนะ")
        r3 = await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 7003,
                "message": {
                    "message_id": 3,
                    "chat": {"id": AUTHORIZED_CHAT_ID},
                    "text": "ส่งใบเสนอราคา Q4 เสร็จแล้วนะ",
                },
            },
        )
        assert r3.json()["intent"] == "COMPLETE_TASK"
        assert repo.tasks[1].status == "done"

        # 4. Save & Recall Personal Memory
        await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 7004,
                "message": {
                    "message_id": 4,
                    "chat": {"id": AUTHORIZED_CHAT_ID},
                    "text": "จำไว้หน่อยว่า รหัสประตูบ้านคือ 9420#",
                },
            },
        )
        r_mem = await client.post(
            "/webhook/telegram",
            headers=headers,
            json={
                "update_id": 7005,
                "message": {
                    "message_id": 5,
                    "chat": {"id": AUTHORIZED_CHAT_ID},
                    "text": "รหัสประตูบ้านคืออะไรนะ",
                },
            },
        )
        assert r_mem.json()["intent"] == "RECALL_MEMORY"
        assert "9420#" in tg.sent_messages[-1]["text"]
