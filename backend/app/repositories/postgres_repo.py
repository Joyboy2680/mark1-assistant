"""PostgreSQL repository for deterministic task CRUD and inbox_logs auditing."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any, Literal, Optional, Protocol
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.schemas.telegram import InboxLogCreate, TaskPriority, TaskRecord

ListFilterMode = Literal["today", "all_pending", "overdue"]


class TaskRepositoryProtocol(Protocol):
    """Structural interface implemented by PostgresRepository (and test fakes)."""

    async def insert_inbox_log(self, entry: InboxLogCreate) -> Optional[int]:
        """Insert into inbox_logs. Returns None if telegram_update_id already exists."""
        ...

    async def update_inbox_log_result(
        self,
        log_id: int,
        *,
        parsed_intent: str,
        parsed_payload: Optional[dict[str, Any]] = None,
        validation_status: Literal["fast_path", "valid", "validation_failed", "llm_error"] = "fast_path",
        error_message: Optional[str] = None,
        latency_ms: Optional[int] = None,
    ) -> None: ...

    async def create_task(
        self,
        *,
        title: str,
        priority: TaskPriority = "normal",
        due_at: Optional[datetime] = None,
        remind_at: Optional[datetime] = None,
        notes: Optional[str] = None,
        inbox_log_id: Optional[int] = None,
    ) -> TaskRecord: ...

    async def get_task(self, task_id: int) -> Optional[TaskRecord]: ...

    async def list_pending_tasks(
        self,
        *,
        mode: ListFilterMode,
        now_utc: datetime,
        tz: ZoneInfo,
        limit: int = 30,
    ) -> list[TaskRecord]: ...

    async def complete_task(self, task_id: int, now_utc: datetime) -> Optional[TaskRecord]: ...

    async def cancel_task(self, task_id: int) -> Optional[TaskRecord]: ...

    async def snooze_task(self, task_id: int, new_due_utc: datetime) -> Optional[TaskRecord]: ...

    async def list_recent_tasks(self, limit: int = 50) -> list[TaskRecord]: ...

    async def list_recent_logs(self, limit: int = 50) -> list[dict[str, Any]]: ...


class PostgresTaskRepository:
    """Production PostgreSQL repository backed by psycopg3 AsyncConnectionPool."""

    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool

    async def insert_inbox_log(self, entry: InboxLogCreate) -> Optional[int]:
        query = """
            INSERT INTO inbox_logs (
                telegram_update_id,
                source,
                raw_text,
                parsed_intent,
                parsed_payload,
                validation_status,
                error_message,
                latency_ms
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (telegram_update_id) DO NOTHING
            RETURNING id;
        """
        payload_json = Jsonb(entry.parsed_payload) if entry.parsed_payload is not None else None
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    query,
                    (
                        entry.telegram_update_id,
                        entry.source,
                        entry.raw_text,
                        entry.parsed_intent,
                        payload_json,
                        entry.validation_status,
                        entry.error_message,
                        entry.latency_ms,
                    ),
                )
                row = await cur.fetchone()
                return int(row["id"]) if row else None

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
        query = """
            UPDATE inbox_logs
            SET parsed_intent = %s,
                parsed_payload = %s,
                validation_status = %s,
                error_message = %s,
                latency_ms = %s
            WHERE id = %s;
        """
        payload_json = Jsonb(parsed_payload) if parsed_payload is not None else None
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    query,
                    (
                        parsed_intent,
                        payload_json,
                        validation_status,
                        error_message,
                        latency_ms,
                        log_id,
                    ),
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
        query = """
            INSERT INTO tasks (
                inbox_log_id,
                title,
                notes,
                priority,
                due_at,
                remind_at
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING *;
        """
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    query,
                    (inbox_log_id, title.strip(), notes, priority, due_at, remind_at),
                )
                row = await cur.fetchone()
                if row is None:
                    raise RuntimeError("Failed to insert task row.")
                return TaskRecord.model_validate(row)

    async def get_task(self, task_id: int) -> Optional[TaskRecord]:
        query = "SELECT * FROM tasks WHERE id = %s;"
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (task_id,))
                row = await cur.fetchone()
                return TaskRecord.model_validate(row) if row else None

    async def list_pending_tasks(
        self,
        *,
        mode: ListFilterMode,
        now_utc: datetime,
        tz: ZoneInfo,
        limit: int = 30,
    ) -> list[TaskRecord]:
        priority_rank_sql = """
            CASE priority
                WHEN 'high' THEN 1
                WHEN 'normal' THEN 2
                ELSE 3
            END
        """

        if mode == "today":
            local_today = now_utc.astimezone(tz).date()
            end_of_today_local = datetime.combine(
                local_today + timedelta(days=1),
                time(0, 0),
                tzinfo=tz,
            )
            end_of_today_utc = end_of_today_local.astimezone(timezone.utc)
            query = f"""
                SELECT *
                FROM tasks
                WHERE status = 'pending'
                  AND (due_at IS NULL OR due_at < %s)
                ORDER BY due_at ASC NULLS LAST, {priority_rank_sql} ASC, id ASC
                LIMIT %s;
            """
            params: tuple[Any, ...] = (end_of_today_utc, limit)
        elif mode == "overdue":
            query = f"""
                SELECT *
                FROM tasks
                WHERE status = 'pending'
                  AND due_at IS NOT NULL
                  AND due_at < %s
                ORDER BY due_at ASC, {priority_rank_sql} ASC, id ASC
                LIMIT %s;
            """
            params = (now_utc, limit)
        else:
            query = f"""
                SELECT *
                FROM tasks
                WHERE status = 'pending'
                ORDER BY due_at ASC NULLS LAST, {priority_rank_sql} ASC, id ASC
                LIMIT %s;
            """
            params = (limit,)

        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, params)
                rows = await cur.fetchall()
                return [TaskRecord.model_validate(r) for r in rows]

    async def complete_task(self, task_id: int, now_utc: datetime) -> Optional[TaskRecord]:
        query = """
            UPDATE tasks
            SET status = 'done',
                completed_at = COALESCE(completed_at, %s)
            WHERE id = %s
            RETURNING *;
        """
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (now_utc, task_id))
                row = await cur.fetchone()
                return TaskRecord.model_validate(row) if row else None

    async def cancel_task(self, task_id: int) -> Optional[TaskRecord]:
        query = """
            UPDATE tasks
            SET status = 'canceled'
            WHERE id = %s
            RETURNING *;
        """
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (task_id,))
                row = await cur.fetchone()
                return TaskRecord.model_validate(row) if row else None

    async def snooze_task(self, task_id: int, new_due_utc: datetime) -> Optional[TaskRecord]:
        query = """
            UPDATE tasks
            SET status = 'pending',
                due_at = %s,
                remind_at = %s,
                reminder_sent_at = NULL
            WHERE id = %s
            RETURNING *;
        """
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (new_due_utc, new_due_utc, task_id))
                row = await cur.fetchone()
                return TaskRecord.model_validate(row) if row else None

    async def list_recent_tasks(self, limit: int = 50) -> list[TaskRecord]:
        query = "SELECT * FROM tasks ORDER BY id DESC LIMIT %s;"
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (limit,))
                rows = await cur.fetchall()
                return [TaskRecord.model_validate(r) for r in rows]

    async def list_recent_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        query = "SELECT * FROM inbox_logs ORDER BY id DESC LIMIT %s;"
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, (limit,))
                rows = await cur.fetchall()
                return [dict(r) for r in rows]
