"""End-to-end tests for the Step 1 Web Sandbox API and SqliteTaskRepository."""

from __future__ import annotations

import httpx

from app.config import Settings, get_settings
from app.main import create_app
from app.repositories.sqlite_repo import SqliteTaskRepository
from app.routers.sandbox import SandboxChatRecorder
from app.routers.telegram_webhook import get_task_repo, get_telegram_client
from app.services.telegram_client import TelegramBotClient


async def test_web_sandbox_sqlite_end_to_end() -> None:
    app = create_app(use_lifespan=False)
    sqlite_repo = SqliteTaskRepository("sqlite:///:memory:")
    settings = Settings(
        database_url="sqlite:///:memory:",
        telegram_bot_token="123456:SANDBOX_TEST_TOKEN",
        telegram_webhook_secret="sandbox-secret-token-12345",
        allowed_telegram_chat_id=424242,
        telegram_dry_run=True,
        enable_web_sandbox=True,
    )

    async with httpx.AsyncClient() as outbound_http:
        tg_client = TelegramBotClient(
            bot_token=settings.telegram_bot_token,
            http_client=outbound_http,
            dry_run=True,
        )
        app.state.sandbox_recorder = SandboxChatRecorder(tg_client)
        app.state.task_repo = sqlite_repo
        app.state.telegram_client = tg_client

        app.dependency_overrides[get_settings] = lambda: settings
        app.dependency_overrides[get_task_repo] = lambda: sqlite_repo
        app.dependency_overrides[get_telegram_client] = lambda: tg_client

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Serve HTML console at /
            r_html = await client.get("/")
            assert r_html.status_code == 200
            assert "Personal Assistant Mark 1" in r_html.text

            # 2. Send Thai relative-date task through /api/sandbox/send
            r_send = await client.post(
                "/api/sandbox/send",
                json={"text": "+ นัดหมอฟัน มะรืน บ่าย 2 ครึ่ง !ด่วน"},
            )
            assert r_send.status_code == 200
            assert r_send.json()["webhook_response"]["task_id"] == 1

            # 3. Probe duplicate update_id -> idempotent skip
            r_probe = await client.post(
                "/api/sandbox/probe",
                json={"probe_type": "duplicate_update"},
            )
            assert r_probe.json()["result"]["status"] == "duplicate_update_ignored"

            # 4. Inspect state -> 1 task, 1 inbox_log, 2 chat bubbles (user + bot)
            r_state = await client.get("/api/sandbox/state")
            state = r_state.json()
            assert len(state["tasks"]) == 1
            assert state["tasks"][0]["title"] == "นัดหมอฟัน"
            assert state["tasks"][0]["priority"] == "high"
            assert len(state["inbox_logs"]) == 1
            assert len(state["messages"]) == 2

    sqlite_repo.close()
