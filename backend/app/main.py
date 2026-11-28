"""FastAPI application entrypoint for Personal Assistant Mark 1."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator

import httpx
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.db import check_db_health, create_db_pool
from app.repositories.postgres_repo import PostgresTaskRepository
from app.repositories.sqlite_repo import SqliteTaskRepository
from app.routers.sandbox import SandboxChatRecorder, router as sandbox_router
from app.routers.telegram_webhook import router as telegram_router
from app.routers.web_operator import router as web_operator_router
from app.services.gemini_parser import GeminiStructuredParser
from app.services.telegram_client import TelegramBotClient

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage database repository and shared outbound httpx client lifecycle."""
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    http_client = httpx.AsyncClient()
    app.state.http_client = http_client
    app.state.ai_parser = GeminiStructuredParser(
        http_client=http_client,
        api_key=settings.gemini_api_key,
        model=settings.gemini_model,
    )
    tg_client = TelegramBotClient(
        bot_token=settings.telegram_bot_token,
        http_client=http_client,
        dry_run=settings.telegram_dry_run,
    )
    app.state.telegram_client = tg_client

    if settings.enable_web_sandbox:
        app.state.sandbox_recorder = SandboxChatRecorder(tg_client)

    db_pool = None
    sqlite_repo = None
    if settings.is_sqlite:
        sqlite_repo = SqliteTaskRepository(settings.database_url)
        app.state.db_pool = None
        app.state.task_repo = sqlite_repo
    else:
        db_pool = create_db_pool(settings.database_url)
        await db_pool.open()
        app.state.db_pool = db_pool
        app.state.task_repo = PostgresTaskRepository(db_pool)

    try:
        yield
    finally:
        await http_client.aclose()
        if db_pool is not None:
            await db_pool.close()
        if sqlite_repo is not None:
            sqlite_repo.close()


def create_app(*, use_lifespan: bool = True) -> FastAPI:
    app = FastAPI(
        title="Personal Assistant Mark 1",
        version="0.1.0",
        docs_url="/docs",
        lifespan=lifespan if use_lifespan else None,
    )
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    app.include_router(telegram_router)
    app.include_router(sandbox_router)
    app.include_router(web_operator_router)

    @app.get("/health", tags=["system"])
    async def health(request: Request) -> dict[str, object]:
        settings = get_settings()
        if settings.is_sqlite:
            db_ok = getattr(request.app.state, "task_repo", None) is not None
        else:
            pool = getattr(request.app.state, "db_pool", None)
            db_ok = await check_db_health(pool)
        now_bkk = datetime.now(timezone.utc).astimezone(settings.tzinfo)
        return {
            "status": "ok" if db_ok else "degraded",
            "step": 1,
            "database": "connected" if db_ok else "disconnected",
            "engine": "sqlite" if settings.is_sqlite else "postgresql",
            "timezone": settings.app_timezone,
            "bangkok_time": now_bkk.isoformat(),
        }

    return app


app = create_app()
