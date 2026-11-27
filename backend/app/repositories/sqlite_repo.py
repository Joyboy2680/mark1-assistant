"""Zero-dependency SQLite repository for local sandbox verification (same contract as Postgres)."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Optional
from zoneinfo import ZoneInfo

from app.repositories.postgres_repo import ListFilterMode
from app.schemas.telegram import InboxLogCreate, TaskPriority, TaskRecord


def _to_iso_utc(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat()


def _from_iso_utc(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    return datetime.fromisoformat(val).astimezone(timezone.utc)


class SqliteTaskRepository:
    """Thread-safe local SQLite repository mirroring `001_init_schema.sql` semantics."""

    def __init__(self, database_url: str) -> None:
        raw_path = database_url.removeprefix("sqlite:///")
        if raw_path != ":memory:":
            db_file = Path(raw_path)
            db_file.parent.mkdir(parents=True, exist_ok=True)
            self._db_target = str(db_file)
        else:
            self._db_target = ":memory:"

        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._db_target, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                PRAGMA foreign_keys = ON;

                CREATE TABLE IF NOT EXISTS inbox_logs (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_update_id  INTEGER UNIQUE,
                    source              TEXT NOT NULL DEFAULT 'telegram',
                    raw_text            TEXT NOT NULL,
                    parsed_intent       TEXT,
                    parsed_payload      TEXT,
                    validation_status   TEXT NOT NULL,
                    error_message       TEXT,
                    latency_ms          INTEGER,
                    created_at          TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    inbox_log_id        INTEGER REFERENCES inbox_logs(id) ON DELETE SET NULL,
                    title               TEXT NOT NULL,
                    notes               TEXT,
                    status              TEXT NOT NULL DEFAULT 'pending',
                    priority            TEXT NOT NULL DEFAULT 'normal',
                    due_at              TEXT,
                    remind_at           TEXT,
                    reminder_sent_at    TEXT,
                    recurrence_rule     TEXT,
                    completed_at        TEXT,
                    created_at          TEXT NOT NULL,
                    updated_at          TEXT NOT NULL
                );
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def reset_all(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM tasks;")
            self._conn.execute("DELETE FROM inbox_logs;")
            self._conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('tasks', 'inbox_logs');")

    def _row_to_task(self, row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            id=int(row["id"]),
            inbox_log_id=row["inbox_log_id"],
            title=row["title"],
            notes=row["notes"],
            status=row["status"],
            priority=row["priority"],
            due_at=_from_iso_utc(row["due_at"]),
            remind_at=_from_iso_utc(row["remind_at"]),
            reminder_sent_at=_from_iso_utc(row["reminder_sent_at"]),
            recurrence_rule=row["recurrence_rule"],
            completed_at=_from_iso_utc(row["completed_at"]),
            created_at=_from_iso_utc(row["created_at"]) or datetime.now(timezone.utc),
            updated_at=_from_iso_utc(row["updated_at"]) or datetime.now(timezone.utc),
        )

    async def insert_inbox_log(self, entry: InboxLogCreate) -> Optional[int]:
        now_iso = _to_iso_utc(datetime.now(timezone.utc))
        payload_str = (
            json.dumps(entry.parsed_payload, ensure_ascii=False)
            if entry.parsed_payload is not None
            else None
        )
        with self._lock:
            try:
                with self._conn:
                    cur = self._conn.execute(
                        """
                        INSERT INTO inbox_logs (
                            telegram_update_id, source, raw_text, parsed_intent,
                            parsed_payload, validation_status, error_message, latency_ms, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            entry.telegram_update_id,
                            entry.source,
                            entry.raw_text,
                            entry.parsed_intent,
                            payload_str,
                            entry.validation_status,
                            entry.error_message,
                            entry.latency_ms,
                            now_iso,
                        ),
                    )
                    return int(cur.lastrowid) if cur.lastrowid is not None else None
            except sqlite3.IntegrityError:
                return None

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
        payload_str = (
            json.dumps(parsed_payload, ensure_ascii=False)
            if parsed_payload is not None
            else None
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE inbox_logs
                SET parsed_intent = ?,
                    parsed_payload = ?,
                    validation_status = ?,
                    error_message = ?,
                    latency_ms = ?
                WHERE id = ?;
                """,
                (parsed_intent, payload_str, validation_status, error_message, latency_ms, log_id),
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
        now_iso = _to_iso_utc(datetime.now(timezone.utc))
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO tasks (
                    inbox_log_id, title, notes, status, priority,
                    due_at, remind_at, created_at, updated_at
                )
                VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?);
                """,
                (
                    inbox_log_id,
                    title.strip(),
                    notes,
                    priority,
                    _to_iso_utc(due_at),
                    _to_iso_utc(remind_at),
                    now_iso,
                    now_iso,
                ),
            )
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ?;", (cur.lastrowid,)
            ).fetchone()
            assert row is not None
            return self._row_to_task(row)

    async def get_task(self, task_id: int) -> Optional[TaskRecord]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            return self._row_to_task(row) if row else None

    async def list_pending_tasks(
        self,
        *,
        mode: ListFilterMode,
        now_utc: datetime,
        tz: ZoneInfo,
        limit: int = 30,
    ) -> list[TaskRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tasks WHERE status = 'pending';"
            ).fetchall()

        tasks = [self._row_to_task(r) for r in rows]
        if mode == "today":
            local_today = now_utc.astimezone(tz).date()
            cutoff_utc = datetime.combine(
                local_today + timedelta(days=1), time(0, 0), tzinfo=tz
            ).astimezone(timezone.utc)
            tasks = [t for t in tasks if t.due_at is None or t.due_at < cutoff_utc]
        elif mode == "overdue":
            tasks = [t for t in tasks if t.due_at is not None and t.due_at < now_utc]

        prio_order = {"high": 1, "normal": 2, "low": 3}
        tasks.sort(
            key=lambda t: (
                t.due_at is None,
                t.due_at or now_utc,
                prio_order.get(t.priority, 2),
                t.id,
            )
        )
        return tasks[:limit]

    async def complete_task(self, task_id: int, now_utc: datetime) -> Optional[TaskRecord]:
        now_iso = _to_iso_utc(now_utc)
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE tasks
                SET status = 'done',
                    completed_at = COALESCE(completed_at, ?),
                    updated_at = ?
                WHERE id = ?;
                """,
                (now_iso, now_iso, task_id),
            )
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            return self._row_to_task(row) if row else None

    async def cancel_task(self, task_id: int) -> Optional[TaskRecord]:
        now_iso = _to_iso_utc(datetime.now(timezone.utc))
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE tasks SET status = 'canceled', updated_at = ? WHERE id = ?;",
                (now_iso, task_id),
            )
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            return self._row_to_task(row) if row else None

    async def snooze_task(self, task_id: int, new_due_utc: datetime) -> Optional[TaskRecord]:
        due_iso = _to_iso_utc(new_due_utc)
        now_iso = _to_iso_utc(datetime.now(timezone.utc))
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE tasks
                SET status = 'pending',
                    due_at = ?,
                    remind_at = ?,
                    reminder_sent_at = NULL,
                    updated_at = ?
                WHERE id = ?;
                """,
                (due_iso, due_iso, now_iso, task_id),
            )
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?;", (task_id,)).fetchone()
            return self._row_to_task(row) if row else None

    async def list_recent_tasks(self, limit: int = 50) -> list[TaskRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tasks ORDER BY id DESC LIMIT ?;", (limit,)
            ).fetchall()
            return [self._row_to_task(r) for r in rows]

    async def list_recent_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM inbox_logs ORDER BY id DESC LIMIT ?;", (limit,)
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            if d.get("parsed_payload"):
                try:
                    d["parsed_payload"] = json.loads(d["parsed_payload"])
                except json.JSONDecodeError:
                    pass
            out.append(d)
        return out
