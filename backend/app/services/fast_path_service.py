"""Deterministic Fast-Path router for slash commands, `+` quick-add, and inline button callbacks."""

from __future__ import annotations

import re
import time as time_mod
from datetime import datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from app.repositories.postgres_repo import ListFilterMode, TaskRepositoryProtocol
from app.schemas.telegram import (
    InboxLogCreate,
    TaskRecord,
    TelegramCallbackQuery,
    TelegramMessage,
    TelegramUpdate,
)
from app.services.telegram_client import (
    TelegramClientProtocol,
    build_task_action_keyboard,
    escape_html,
)
from app.utils.thai_datetime import format_bangkok_dt, parse_task_quick_input

_PRIORITY_BADGE = {
    "high": "🔴 ด่วน",
    "normal": "🔵 ปกติ",
    "low": "⚪ ไม่ด่วน",
}


def _parse_task_id_arg(arg: str) -> Optional[int]:
    match = re.match(r"^#?(\d+)\b", arg.strip())
    return int(match.group(1)) if match else None


def _format_task_card(task: TaskRecord, tz: ZoneInfo, *, header: str) -> str:
    due_str = format_bangkok_dt(task.due_at, tz)
    prio_str = _PRIORITY_BADGE.get(task.priority, task.priority)
    return (
        f"{header}\n"
        f"<b>#{task.id} {escape_html(task.title)}</b>\n"
        f"📅 กำหนด: {escape_html(due_str)}\n"
        f"⚡ ความสำคัญ: {prio_str}"
    )


def _format_task_list(
    tasks: list[TaskRecord],
    *,
    heading: str,
    now_utc: datetime,
    tz: ZoneInfo,
) -> str:
    if not tasks:
        return f"<b>{escape_html(heading)}</b>\n🎉 ไม่มีงานค้างในรายการนี้"

    lines = [f"<b>{escape_html(heading)} ({len(tasks)})</b>"]
    for t in tasks:
        overdue_prefix = ""
        if t.due_at is not None and t.due_at < now_utc:
            overdue_prefix = "⚠️ [เลยกำหนด] "
        prio_icon = "🔴 " if t.priority == "high" else ""
        due_part = f" — <i>{escape_html(format_bangkok_dt(t.due_at, tz))}</i>" if t.due_at else ""
        lines.append(f"• <b>#{t.id}</b> {overdue_prefix}{prio_icon}{escape_html(t.title)}{due_part}")

    lines.append("\n💡 พิมพ์ <code>/done &lt;id&gt;</code> เพื่อปิดงาน หรือ <code>+ งานใหม่ พรุ่งนี้ 10:00</code>")
    return "\n".join(lines)


HELP_MESSAGE_HTML = (
    "<b>🤖 Personal Assistant Mark 1 (Step 1: Fast-Path)</b>\n\n"
    "<b>เพิ่มงานด่วน (รองรับภาษาไทย + เวลาสัมพัทธ์):</b>\n"
    "• <code>/add จ่ายค่าไฟ พรุ่งนี้ 10:00 !ด่วน</code>\n"
    "• <code>+ ส่งรายงาน ศุกร์หน้า บ่าย 2 ครึ่ง</code>\n"
    "• <code>+ ปิดเตาอบ อีก 2 ชั่วโมง</code>\n"
    "• <code>+ นัดหมอฟัน มะรืน 14:30</code>\n\n"
    "<b>ดูและจัดการงาน:</b>\n"
    "• <code>/today</code> หรือ <code>/วันนี้</code> — งานวันนี้ + งานค้าง\n"
    "• <code>/list</code> หรือ <code>/งาน</code> — งานที่ยังไม่เสร็จทั้งหมด\n"
    "• <code>/overdue</code> — เฉพาะงานที่เลยกำหนด\n"
    "• <code>/done 12</code> — ทำเครื่องหมายงาน #12 ว่าเสร็จแล้ว\n"
    "• <code>/cancel 12</code> — ยกเลิกงาน #12"
)


def normalize_spoken_thai_command(raw_text: str) -> Optional[str]:
    """Map natural spoken Thai voice utterances into deterministic Fast-Path commands."""
    cleaned = re.sub(r"\s+", " ", raw_text).strip()
    if not cleaned:
        return None

    # 1. Spoken list queries
    if re.match(r"^(?:ขอ)?(?:ดู|เช็ค)?งานวันนี้(?:หน่อย|มีอะไรบ้าง|บ้าง)?$", cleaned):
        return "/today"
    if re.match(r"^(?:ขอ)?(?:ดู|เช็ค)?(?:งานทั้งหมด|รายการงาน)(?:หน่อย|บ้าง)?$", cleaned):
        return "/list"
    if re.match(r"^(?:ขอ)?(?:ดู|เช็ค)?(?:งานค้าง|งานเลยกำหนด)(?:หน่อย|บ้าง)?$", cleaned):
        return "/overdue"

    # 2. Spoken completion / cancellation (`ปิดงานที่ 1`, `งานหมายเลข 2 เสร็จแล้ว`, `ยกเลิกงาน 3`)
    m_done_1 = re.match(r"^(?:ปิดงาน|จบงาน)(?:ที่|หมายเลข|เบอร์)?\s*#?(\d+)(?:\s*ด้วย)?$", cleaned)
    if m_done_1:
        return f"/done {m_done_1.group(1)}"

    m_done_2 = re.match(r"^งาน(?:ที่|หมายเลข|เบอร์)?\s*#?(\d+)\s*เสร็จ(?:แล้ว|เรียบร้อย)?$", cleaned)
    if m_done_2:
        return f"/done {m_done_2.group(1)}"

    m_cancel = re.match(r"^ยกเลิกงาน(?:ที่|หมายเลข|เบอร์)?\s*#?(\d+)(?:\s*ด้วย)?$", cleaned)
    if m_cancel:
        return f"/cancel {m_cancel.group(1)}"

    # 3. Spoken task creation (`เพิ่มงาน ...`, `จดงาน ...`, `ช่วยเตือน ...`, `เตือนว่า ...`)
    m_add = re.match(r"^(?:ช่วย)?(?:เพิ่มงาน|จดงาน|สร้างงาน|เตือน(?:ให้|ว่า)?)\s+(.+)$", cleaned)
    if m_add:
        body = m_add.group(1).strip()
        # Convert natural spoken trailing priority (`งานด่วน`, `ด่วนมาก`, `ด่วน`) into `!ด่วน`
        body = re.sub(r"\s+(?:แบบ)?(?:งานด่วน|ด่วนมาก|ด่วน)$", " !ด่วน", body)
        return f"+ {body}"

    return None


class FastPathService:
    """Executes zero-LLM deterministic task operations and logs every action to `inbox_logs`."""

    def __init__(
        self,
        repo: TaskRepositoryProtocol,
        telegram: TelegramClientProtocol,
        tz: ZoneInfo,
        ai_parser: Optional[Any] = None,
    ) -> None:
        self._repo = repo
        self._telegram = telegram
        self._tz = tz
        self._ai_parser = ai_parser

    async def process_update(self, update: TelegramUpdate, now_utc: datetime) -> dict[str, Any]:
        started = time_mod.perf_counter()

        if update.callback_query is not None:
            return await self._handle_callback(update.update_id, update.callback_query, now_utc, started)

        message = update.message or update.edited_message
        if message is None:
            return {"status": "ignored_empty_update"}

        raw_text = (message.text or message.caption or "").strip()
        if not raw_text:
            return {"status": "ignored_non_text"}

        log_id = await self._repo.insert_inbox_log(
            InboxLogCreate(
                telegram_update_id=update.update_id,
                source="telegram",
                raw_text=raw_text,
                validation_status="fast_path",
            )
        )
        if log_id is None:
            return {"status": "duplicate_update_ignored", "update_id": update.update_id}

        return await self._dispatch_message(message, raw_text, log_id, now_utc, started)

    async def _dispatch_message(
        self,
        message: TelegramMessage,
        raw_text: str,
        log_id: int,
        now_utc: datetime,
        started: float,
    ) -> dict[str, Any]:
        chat_id = message.chat.id

        if not raw_text.startswith(("/", "+")):
            spoken_mapped = normalize_spoken_thai_command(raw_text)
            if spoken_mapped is not None:
                raw_text = spoken_mapped

        # Shorthand `+ <task>` maps directly to `/add <task>`
        if raw_text.startswith("+") and len(raw_text) > 1:
            arg_text = raw_text[1:].strip()
            return await self._cmd_add(chat_id, arg_text, log_id, now_utc, started)

        if not raw_text.startswith("/"):
            from app.services.gemini_parser import parse_natural_thai_locally
            from app.services.omni_executor import execute_assistant_envelope

            if self._ai_parser is not None:
                envelope = await self._ai_parser.parse(raw_text, now_utc=now_utc, tz=self._tz)
            else:
                envelope = parse_natural_thai_locally(raw_text, now_utc=now_utc, tz=self._tz)

            exec_result = await execute_assistant_envelope(
                envelope,
                chat_id=chat_id,
                log_id=log_id,
                now_utc=now_utc,
                tz=self._tz,
                repo=self._repo,
                telegram=self._telegram,
            )
            latency_ms = int((time_mod.perf_counter() - started) * 1000)
            await self._repo.update_inbox_log_result(
                log_id,
                parsed_intent=str(exec_result["intent"]),
                parsed_payload=envelope.model_dump(),
                validation_status="valid",
                latency_ms=latency_ms,
            )
            return exec_result

        # Split `/command@botname args`
        parts = raw_text.split(maxsplit=1)
        cmd_token = parts[0].split("@", maxsplit=1)[0].lower()
        arg_text = parts[1].strip() if len(parts) > 1 else ""

        if cmd_token in ("/start", "/help"):
            latency_ms = int((time_mod.perf_counter() - started) * 1000)
            await self._repo.update_inbox_log_result(
                log_id,
                parsed_intent="HELP",
                validation_status="fast_path",
                latency_ms=latency_ms,
            )
            await self._telegram.send_message(chat_id, HELP_MESSAGE_HTML)
            return {"status": "ok", "intent": "HELP"}

        if cmd_token in ("/add", "/เพิ่ม"):
            return await self._cmd_add(chat_id, arg_text, log_id, now_utc, started)

        if cmd_token in ("/today", "/วันนี้"):
            return await self._cmd_list(chat_id, "today", "📌 งานวันนี้และงานค้าง", log_id, now_utc, started)

        if cmd_token in ("/list", "/all", "/งาน"):
            return await self._cmd_list(chat_id, "all_pending", "📋 งานที่ยังไม่เสร็จทั้งหมด", log_id, now_utc, started)

        if cmd_token in ("/overdue", "/ค้าง"):
            return await self._cmd_list(chat_id, "overdue", "⚠️ งานที่เลยกำหนด", log_id, now_utc, started)

        if cmd_token in ("/done", "/เสร็จ"):
            return await self._cmd_mutate_status(chat_id, arg_text, "done", log_id, now_utc, started)

        if cmd_token in ("/cancel", "/ยกเลิก"):
            return await self._cmd_mutate_status(chat_id, arg_text, "cancel", log_id, now_utc, started)

        latency_ms = int((time_mod.perf_counter() - started) * 1000)
        await self._repo.update_inbox_log_result(
            log_id,
            parsed_intent="UNKNOWN_COMMAND",
            error_message=f"Unsupported command: {cmd_token}",
            validation_status="validation_failed",
            latency_ms=latency_ms,
        )
        await self._telegram.send_message(
            chat_id,
            f"❓ ไม่รู้จักคำสั่ง <code>{escape_html(cmd_token)}</code> — พิมพ์ <code>/help</code> เพื่อดูวิธีใช้",
        )
        return {"status": "unknown_command", "command": cmd_token}

    async def _cmd_add(
        self,
        chat_id: int,
        arg_text: str,
        log_id: int,
        now_utc: datetime,
        started: float,
    ) -> dict[str, Any]:
        if not arg_text:
            latency_ms = int((time_mod.perf_counter() - started) * 1000)
            await self._repo.update_inbox_log_result(
                log_id,
                parsed_intent="CREATE_TASK",
                validation_status="validation_failed",
                error_message="Empty /add argument",
                latency_ms=latency_ms,
            )
            await self._telegram.send_message(
                chat_id,
                "⚠️ กรุณาระบุชื่องาน เช่น <code>/add จ่ายค่าเน็ต พรุ่งนี้ 10:00</code>",
            )
            return {"status": "validation_error", "reason": "empty_title"}

        parsed = parse_task_quick_input(arg_text, now_utc=now_utc, tz=self._tz)
        task = await self._repo.create_task(
            title=parsed.title,
            priority=parsed.priority,
            due_at=parsed.due_at_utc,
            remind_at=parsed.remind_at_utc,
            inbox_log_id=log_id,
        )

        latency_ms = int((time_mod.perf_counter() - started) * 1000)
        await self._repo.update_inbox_log_result(
            log_id,
            parsed_intent="CREATE_TASK",
            parsed_payload={
                "task_id": task.id,
                "title": task.title,
                "priority": task.priority,
                "due_at_utc": task.due_at.isoformat() if task.due_at else None,
            },
            validation_status="fast_path",
            latency_ms=latency_ms,
        )

        await self._telegram.send_message(
            chat_id,
            _format_task_card(task, self._tz, header="✅ <b>บันทึกงานเรียบร้อย</b>"),
            reply_markup=build_task_action_keyboard(task.id),
        )
        return {"status": "ok", "intent": "CREATE_TASK", "task_id": task.id}

    async def _cmd_list(
        self,
        chat_id: int,
        mode: ListFilterMode,
        heading: str,
        log_id: int,
        now_utc: datetime,
        started: float,
    ) -> dict[str, Any]:
        tasks = await self._repo.list_pending_tasks(mode=mode, now_utc=now_utc, tz=self._tz)
        latency_ms = int((time_mod.perf_counter() - started) * 1000)
        await self._repo.update_inbox_log_result(
            log_id,
            parsed_intent=f"LIST_TASKS_{mode.upper()}",
            parsed_payload={"count": len(tasks)},
            validation_status="fast_path",
            latency_ms=latency_ms,
        )
        await self._telegram.send_message(
            chat_id,
            _format_task_list(tasks, heading=heading, now_utc=now_utc, tz=self._tz),
        )
        return {"status": "ok", "intent": f"LIST_TASKS_{mode.upper()}", "count": len(tasks)}

    async def _cmd_mutate_status(
        self,
        chat_id: int,
        arg_text: str,
        action: str,
        log_id: int,
        now_utc: datetime,
        started: float,
    ) -> dict[str, Any]:
        task_id = _parse_task_id_arg(arg_text)
        if task_id is None:
            latency_ms = int((time_mod.perf_counter() - started) * 1000)
            await self._repo.update_inbox_log_result(
                log_id,
                parsed_intent=f"{action.upper()}_TASK",
                validation_status="validation_failed",
                error_message="Missing or invalid numeric task ID",
                latency_ms=latency_ms,
            )
            await self._telegram.send_message(
                chat_id,
                f"⚠️ กรุณาระบุหมายเลขงาน เช่น <code>/{action} 12</code>",
            )
            return {"status": "validation_error", "reason": "invalid_task_id"}

        if action == "done":
            updated = await self._repo.complete_task(task_id, now_utc)
            intent_name = "COMPLETE_TASK"
            header = "✅ <b>ปิดงานสำเร็จ</b>"
        else:
            updated = await self._repo.cancel_task(task_id)
            intent_name = "CANCEL_TASK"
            header = "🗑 <b>ยกเลิกงานแล้ว</b>"

        latency_ms = int((time_mod.perf_counter() - started) * 1000)
        if updated is None:
            await self._repo.update_inbox_log_result(
                log_id,
                parsed_intent=intent_name,
                validation_status="validation_failed",
                error_message=f"Task #{task_id} not found",
                latency_ms=latency_ms,
            )
            await self._telegram.send_message(chat_id, f"❌ ไม่พบงานหมายเลข <b>#{task_id}</b>")
            return {"status": "not_found", "task_id": task_id}

        await self._repo.update_inbox_log_result(
            log_id,
            parsed_intent=intent_name,
            parsed_payload={"task_id": updated.id, "status": updated.status},
            validation_status="fast_path",
            latency_ms=latency_ms,
        )
        await self._telegram.send_message(
            chat_id,
            f"{header} — <b>#{updated.id}</b> {escape_html(updated.title)}",
        )
        return {"status": "ok", "intent": intent_name, "task_id": updated.id}

    async def _handle_callback(
        self,
        update_id: int,
        cb: TelegramCallbackQuery,
        now_utc: datetime,
        started: float,
    ) -> dict[str, Any]:
        raw_data = (cb.data or "").strip()
        log_id = await self._repo.insert_inbox_log(
            InboxLogCreate(
                telegram_update_id=update_id,
                source="telegram",
                raw_text=f"[callback] {raw_data}",
                validation_status="fast_path",
            )
        )
        if log_id is None:
            return {"status": "duplicate_update_ignored", "update_id": update_id}

        match = re.match(r"^act:(done|cancel|snooze15m|snooze1h):(\d+)$", raw_data)
        if not match or cb.message is None:
            await self._telegram.answer_callback_query(cb.id, "คำสั่งปุ่มไม่ถูกต้อง")
            return {"status": "invalid_callback"}

        op, task_id_str = match.group(1), match.group(2)
        task_id = int(task_id_str)
        chat_id = cb.message.chat.id
        message_id = cb.message.message_id

        existing = await self._repo.get_task(task_id)
        if existing is None:
            await self._telegram.answer_callback_query(cb.id, f"ไม่พบงาน #{task_id}")
            return {"status": "not_found", "task_id": task_id}

        if op == "done":
            updated = await self._repo.complete_task(task_id, now_utc)
            toast = f"ปิดงาน #{task_id} แล้ว ✅"
            intent_name = "CALLBACK_COMPLETE_TASK"
            new_text = (
                f"✅ <b>เสร็จแล้ว</b> — <s>#{task_id} {escape_html(existing.title)}</s>"
            )
            markup = None
        elif op == "cancel":
            updated = await self._repo.cancel_task(task_id)
            toast = f"ยกเลิกงาน #{task_id} แล้ว 🗑"
            intent_name = "CALLBACK_CANCEL_TASK"
            new_text = f"🗑 <b>ยกเลิกแล้ว</b> — <s>#{task_id} {escape_html(existing.title)}</s>"
            markup = None
        else:
            delta = timedelta(minutes=15) if op == "snooze15m" else timedelta(hours=1)
            anchor = existing.due_at if (existing.due_at and existing.due_at > now_utc) else now_utc
            new_due = (anchor + delta).replace(second=0, microsecond=0)
            updated = await self._repo.snooze_task(task_id, new_due)
            assert updated is not None
            toast = f"เลื่อนไป {format_bangkok_dt(updated.due_at, self._tz)}"
            intent_name = "CALLBACK_SNOOZE_TASK"
            new_text = _format_task_card(updated, self._tz, header="💤 <b>เลื่อนเวลางานแล้ว</b>")
            markup = build_task_action_keyboard(task_id)

        latency_ms = int((time_mod.perf_counter() - started) * 1000)
        await self._repo.update_inbox_log_result(
            log_id,
            parsed_intent=intent_name,
            parsed_payload={
                "task_id": task_id,
                "op": op,
                "status": updated.status if updated else None,
                "due_at_utc": updated.due_at.isoformat() if (updated and updated.due_at) else None,
            },
            validation_status="fast_path",
            latency_ms=latency_ms,
        )

        await self._telegram.answer_callback_query(cb.id, toast)
        await self._telegram.edit_message_text(
            chat_id,
            message_id,
            new_text,
            reply_markup=markup,
        )
        return {"status": "ok", "intent": intent_name, "task_id": task_id}
