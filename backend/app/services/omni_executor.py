"""Deterministic executor for validated `AssistantEnvelope` multi-tool actions."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.repositories.postgres_repo import TaskRepositoryProtocol
from app.schemas.ai_contract import AssistantEnvelope, ExtractedAction
from app.schemas.telegram import TaskRecord
from app.services.telegram_client import (
    TelegramClientProtocol,
    build_task_action_keyboard,
    escape_html,
)
from app.utils.safe_calc import evaluate_math_safely
from app.utils.thai_datetime import format_bangkok_dt


class InProcessSideStore:
    """Fallback store for expenses/memories when repository doesn't implement optional tables."""

    def __init__(self) -> None:
        self.expenses: list[dict[str, Any]] = []
        self.memories: list[dict[str, Any]] = []


_DEFAULT_SIDE_STORE = InProcessSideStore()


async def execute_assistant_envelope(
    envelope: AssistantEnvelope,
    *,
    chat_id: int,
    log_id: int,
    now_utc: datetime,
    tz: ZoneInfo,
    repo: TaskRepositoryProtocol,
    telegram: TelegramClientProtocol,
) -> dict[str, Any]:
    """Execute all validated actions in `envelope` deterministically and reply once cleanly."""
    reply_blocks: list[str] = []
    last_created_task: TaskRecord | None = None
    disambiguation_buttons: list[list[dict[str, str]]] = []
    executed_intents: list[str] = []

    for act in envelope.actions:
        executed_intents.append(act.intent)

        if act.intent == "CREATE_TASK":
            title = (act.title or "").strip() or "งานใหม่"
            due_dt = datetime.fromisoformat(act.due_at_iso) if act.due_at_iso else None
            prio = act.priority or "normal"
            created = await repo.create_task(
                title=title,
                priority=prio,
                due_at=due_dt,
                remind_at=due_dt,
                inbox_log_id=log_id,
            )
            last_created_task = created
            prio_icon = "🔴 ด่วน" if created.priority == "high" else "🔵 ปกติ"
            reply_blocks.append(
                f"✅ <b>บันทึกงาน #{created.id}</b>: {escape_html(created.title)}\n"
                f"   📅 {escape_html(format_bangkok_dt(created.due_at, tz))} | ⚡ {prio_icon}"
            )

        elif act.intent in ("COMPLETE_TASK", "RESCHEDULE_TASK", "CANCEL_TASK"):
            if act.confidence < 0.65:
                reply_blocks.append("⚠️ คำสั่งไม่ชัดเจนพอที่จะแก้ไขงาน กรุณาระบุ #ID งานให้ชัดเจนครับ")
                continue

            matched = await _resolve_target_tasks(act, repo=repo, now_utc=now_utc, tz=tz)
            if len(matched) == 0:
                kw = act.target_search_query or f"#{act.target_task_id}"
                reply_blocks.append(f"❌ ไม่พบงานค้างที่ตรงกับ <b>{escape_html(str(kw))}</b>")
            elif len(matched) > 1:
                reply_blocks.append(
                    f"🤔 พบงานที่ใกล้เคียงกัน {len(matched)} รายการ — กดเลือกงานที่ต้องการได้เลยครับ:"
                )
                for cand in matched[:4]:
                    op_code = "done" if act.intent == "COMPLETE_TASK" else "cancel"
                    disambiguation_buttons.append(
                        [
                            {
                                "text": f"{'✅' if op_code == 'done' else '🗑'} #{cand.id} {cand.title[:28]}",
                                "callback_data": f"act:{op_code}:{cand.id}",
                            }
                        ]
                    )
            else:
                target = matched[0]
                if act.intent == "COMPLETE_TASK":
                    await repo.complete_task(target.id, now_utc)
                    reply_blocks.append(f"✅ <b>ปิดงานสำเร็จ</b> — #{target.id} <s>{escape_html(target.title)}</s>")
                elif act.intent == "CANCEL_TASK":
                    await repo.cancel_task(target.id)
                    reply_blocks.append(f"🗑 <b>ยกเลิกงานแล้ว</b> — #{target.id} {escape_html(target.title)}")
                else:
                    if not act.due_at_iso:
                        reply_blocks.append(f"⚠️ กรุณาระบุวันเวลาใหม่สำหรับงาน #{target.id}")
                    else:
                        new_due = datetime.fromisoformat(act.due_at_iso)
                        updated = await repo.snooze_task(target.id, new_due)
                        if updated:
                            reply_blocks.append(
                                f"🗓 <b>เลื่อนเวลางาน #{updated.id}</b> ({escape_html(updated.title)})\n"
                                f"   ➡️ เป็น {escape_html(format_bangkok_dt(updated.due_at, tz))}"
                            )

        elif act.intent == "LIST_TASKS":
            mode = act.list_filter or "all_pending"
            tasks = await repo.list_pending_tasks(mode=mode, now_utc=now_utc, tz=tz)
            if not tasks:
                reply_blocks.append("🎉 ไม่มีงานค้างในหมวดนี้ครับ!")
            else:
                lines = [f"📋 <b>รายการงานที่ค้างอยู่ ({len(tasks)})</b>"]
                for t in tasks[:15]:
                    p_tag = "🔴 " if t.priority == "high" else ""
                    lines.append(
                        f"• <b>#{t.id}</b> {p_tag}{escape_html(t.title)} — <i>{escape_html(format_bangkok_dt(t.due_at, tz))}</i>"
                    )
                reply_blocks.append("\n".join(lines))

        elif act.intent == "LOG_EXPENSE":
            item = (act.expense_item or "รายจ่ายทั่วไป").strip()
            amt = float(act.amount or 0)
            cat = act.category or "general"
            _DEFAULT_SIDE_STORE.expenses.append(
                {"item": item, "amount": amt, "category": cat, "ts": now_utc.isoformat()}
            )
            total_today = sum(x["amount"] for x in _DEFAULT_SIDE_STORE.expenses)
            reply_blocks.append(
                f"💸 <b>บันทึกรายจ่าย</b>: {escape_html(item)} <b>{amt:,.2f} บาท</b> [{cat}]\n"
                f"   📊 รวมยอดที่บันทึกในเซสชันนี้: <b>{total_today:,.2f} บาท</b>"
            )

        elif act.intent == "SUMMARY_EXPENSES":
            exps = _DEFAULT_SIDE_STORE.expenses
            total = sum(x["amount"] for x in exps)
            if not exps:
                reply_blocks.append("💸 ยังไม่มีรายการใช้จ่ายที่บันทึกไว้ครับ")
            else:
                by_cat: dict[str, float] = {}
                for x in exps:
                    by_cat[x["category"]] = by_cat.get(x["category"], 0.0) + x["amount"]
                cat_lines = [f"• {k}: <b>{v:,.2f} บ.</b>" for k, v in by_cat.items()]
                reply_blocks.append(
                    f"📊 <b>สรุปรายจ่ายทั้งหมด ({len(exps)} รายการ) = {total:,.2f} บาท</b>\n"
                    + "\n".join(cat_lines)
                )

        elif act.intent == "SAVE_MEMORY":
            topic = (act.memory_topic or "บันทึก").strip()
            content = (act.memory_content or "").strip()
            _DEFAULT_SIDE_STORE.memories.append(
                {"topic": topic, "content": content, "ts": now_utc.isoformat()}
            )
            reply_blocks.append(f"🧠 <b>จดจำข้อมูลไว้แล้ว</b>: {escape_html(content)}")

        elif act.intent == "RECALL_MEMORY":
            q = (act.memory_topic or "").lower().strip()
            hits = [
                m for m in _DEFAULT_SIDE_STORE.memories
                if not q or q in m["content"].lower() or q in m["topic"].lower()
            ]
            if not hits:
                reply_blocks.append(f"🧠 ยังไม่พบโน้ตที่ตรงกับ <b>{escape_html(q)}</b> ในความจำครับ")
            else:
                reply_blocks.append(
                    "🧠 <b>ข้อมูลที่จำไว้:</b>\n"
                    + "\n".join(f"• {escape_html(h['content'])}" for h in hits[-5:])
                )

        elif act.intent == "CALCULATE":
            expr = act.math_expression or ""
            try:
                val = evaluate_math_safely(expr)
                formatted_val = f"{val:,.2f}".rstrip("0").rstrip(".")
                reply_blocks.append(f"🧮 <code>{escape_html(expr)}</code> = <b>{formatted_val}</b>")
            except ValueError as exc:
                reply_blocks.append(f"⚠️ คำนวณไม่ได้: {escape_html(str(exc))}")

        elif act.intent == "WEB_LOOKUP":
            reply_blocks.append(
                f"🌐 คำค้นเว็บ: <b>{escape_html(act.web_query or '')}</b> "
                "(เปิดผ่านหน้า Web Console เพื่อดู AI กดดึงข้อมูลสดจากเบราว์เซอร์ได้ทันที)"
            )

        elif act.intent == "CHAT_REPLY":
            if envelope.assistant_reply.strip():
                reply_blocks.append(escape_html(envelope.assistant_reply.strip()))

    if not reply_blocks and envelope.assistant_reply.strip():
        reply_blocks.append(escape_html(envelope.assistant_reply.strip()))

    final_html = "\n\n".join(reply_blocks) or "รับทราบครับ!"
    reply_markup: dict[str, Any] | None = None
    if disambiguation_buttons:
        reply_markup = {"inline_keyboard": disambiguation_buttons}
    elif last_created_task is not None and len(envelope.actions) == 1:
        reply_markup = build_task_action_keyboard(last_created_task.id)

    await telegram.send_message(chat_id, final_html, reply_markup=reply_markup)
    return {
        "status": "ok",
        "intent": executed_intents[0] if len(executed_intents) == 1 else "MULTI_ACTION",
        "intents": executed_intents,
        "task_id": last_created_task.id if last_created_task else None,
    }


async def _resolve_target_tasks(
    act: ExtractedAction,
    *,
    repo: TaskRepositoryProtocol,
    now_utc: datetime,
    tz: ZoneInfo,
) -> list[TaskRecord]:
    if act.target_task_id is not None:
        t = await repo.get_task(act.target_task_id)
        return [t] if t is not None else []

    kw = (act.target_search_query or "").strip().lower()
    if not kw:
        return []
    pending = await repo.list_pending_tasks(mode="all_pending", now_utc=now_utc, tz=tz, limit=50)
    return [t for t in pending if kw in t.title.lower()]
