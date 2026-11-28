"""Gemini 2.5 Flash Structured Parser + Deterministic Hybrid Thai NLU Fallback."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

import httpx

from app.schemas.ai_contract import AssistantEnvelope, ExpenseCategory, ExtractedAction
from app.utils.thai_datetime import BANGKOK_TZ, parse_task_quick_input

_FOOD_KEYWORDS = ("ข้าว", "กาแฟ", "ชา", "มื้อ", "ก๋วยเตี๋ยว", "น้ำ", "ขนม", "อาหาร", "บุฟเฟต์", "ส้มตำ", "ไก่")
_TRANSPORT_KEYWORDS = ("แท็กซี่", "วิน", "รถไฟ", "bts", "mrt", "น้ำมัน", "ทางด่วน", "grab", "ค่ารถ")
_BILLS_KEYWORDS = ("ค่าไฟ", "ค่าน้ำ", "ค่าเน็ต", "ค่าเช่า", "บัตรเครดิต", "บิล", "ค่าโทรศัพท์")
_SHOPPING_KEYWORDS = ("ซื้อของ", "เสื้อ", "รองเท้า", "shopee", "lazada", "ของใช้")

GEMINI_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "required": ["actions", "assistant_reply"],
    "properties": {
        "actions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "required": ["intent", "confidence"],
                "properties": {
                    "intent": {
                        "type": "STRING",
                        "enum": [
                            "CREATE_TASK",
                            "COMPLETE_TASK",
                            "RESCHEDULE_TASK",
                            "CANCEL_TASK",
                            "LIST_TASKS",
                            "LOG_EXPENSE",
                            "SUMMARY_EXPENSES",
                            "SAVE_MEMORY",
                            "RECALL_MEMORY",
                            "WEB_LOOKUP",
                            "CALCULATE",
                            "CHAT_REPLY",
                        ],
                    },
                    "confidence": {"type": "NUMBER"},
                    "target_task_id": {"type": "INTEGER", "nullable": True},
                    "target_search_query": {"type": "STRING", "nullable": True},
                    "title": {"type": "STRING", "nullable": True},
                    "priority": {
                        "type": "STRING",
                        "enum": ["low", "normal", "high"],
                        "nullable": True,
                    },
                    "due_at_iso": {"type": "STRING", "nullable": True},
                    "list_filter": {
                        "type": "STRING",
                        "enum": ["today", "overdue", "all_pending"],
                        "nullable": True,
                    },
                    "expense_item": {"type": "STRING", "nullable": True},
                    "amount": {"type": "NUMBER", "nullable": True},
                    "category": {
                        "type": "STRING",
                        "enum": ["food", "transport", "bills", "shopping", "general"],
                        "nullable": True,
                    },
                    "memory_topic": {"type": "STRING", "nullable": True},
                    "memory_content": {"type": "STRING", "nullable": True},
                    "web_query": {"type": "STRING", "nullable": True},
                    "math_expression": {"type": "STRING", "nullable": True},
                },
            },
        },
        "assistant_reply": {"type": "STRING"},
    },
}


def guess_expense_category(item_text: str) -> ExpenseCategory:
    low = item_text.lower()
    if any(k in low for k in _FOOD_KEYWORDS):
        return "food"
    if any(k in low for k in _TRANSPORT_KEYWORDS):
        return "transport"
    if any(k in low for k in _BILLS_KEYWORDS):
        return "bills"
    if any(k in low for k in _SHOPPING_KEYWORDS):
        return "shopping"
    return "general"


def parse_natural_thai_locally(
    raw_text: str,
    *,
    now_utc: datetime,
    tz: ZoneInfo = BANGKOK_TZ,
) -> AssistantEnvelope:
    """Zero-cost deterministic multi-intent Thai/English parser (works without GEMINI_API_KEY)."""
    text = raw_text.strip()
    actions: list[ExtractedAction] = []

    # Split multi-clause sentences (`... แล้วก็ ...`, `... กับช่วย ...`, `... และช่วย ...`)
    clauses = [
        c.strip()
        for c in re.split(r"(?:\s+แล้ว(?:ก็|ช่วย)?\s+|\s+และช่วย\s+|\n+)", text)
        if c.strip()
    ]

    for clause in clauses:
        low = clause.lower()

        # 1. Save Memory / Note (`จำไว้ว่า ...`, `จดโน้ต ...`, `บันทึกไว้หน่อยว่า ...`)
        m_mem_save = re.match(
            r"^(?:ช่วย)?(?:จำไว้(?:หน่อย)?(?:ว่า)?|จดโน้ต(?:ว่า)?|เมมไว้(?:ว่า)?)\s*(.+)$",
            clause,
        )
        if m_mem_save:
            body = m_mem_save.group(1).strip()
            topic = body.split()[0][:40] if body else "บันทึกทั่วไป"
            actions.append(
                ExtractedAction(
                    intent="SAVE_MEMORY",
                    confidence=0.95,
                    memory_topic=topic,
                    memory_content=body,
                )
            )
            continue

        # 2. Recall Memory (`รหัส ... อะไรนะ`, `ที่เคยจำเรื่อง ...`, `ค้นโน้ต ...`)
        m_mem_get = re.match(
            r"^(?:ค้นโน้ต|ดูโน้ต|ที่จำไว้เรื่อง)\s*(.+)$|^(.+?)\s*(?:คืออะไรนะ|อะไรนะ)$",
            clause,
        )
        if m_mem_get:
            q = (m_mem_get.group(1) or m_mem_get.group(2) or "").strip()
            actions.append(
                ExtractedAction(
                    intent="RECALL_MEMORY",
                    confidence=0.88,
                    memory_topic=q,
                )
            )
            continue

        # 3. Expense Summary (`สรุปรายจ่าย`, `วันนี้ใช้เงินไปเท่าไหร่`)
        if re.search(r"(สรุปรายจ่าย|ยอดรายจ่าย|ใช้เงินไปเท่าไหร่|จ่ายไปเท่าไหร่)", low):
            actions.append(ExtractedAction(intent="SUMMARY_EXPENSES", confidence=0.95))
            continue

        # 4. Expense Logging (`กินกาแฟ 65 บาท`, `จ่ายค่าแท็กซี่ 120 บ.`, `ข้าวมันไก่ 60 บาท`)
        expense_matches = list(
            re.finditer(
                r"([^\d,+/-]+?)\s*(\d+(?:,\d{3})*(?:\.\d{1,2})?)\s*(?:บาท|บ\.|thb)(?!\s*พรุ่งนี้|\s*มะรืน|\s*ศุกร์)",
                clause,
                re.IGNORECASE,
            )
        )
        if expense_matches and not re.search(r"(เตือน|พรุ่งนี้|มะรืน|สัปดาห์หน้า|ศุกร์หน้า)", low):
            for em in expense_matches:
                item_clean = re.sub(
                    r"^(?:เมื่อกี้|วันนี้|เพิ่ง)?\s*(?:ซื้อ|กิน|จ่ายค่า|จ่าย|เติม)?\s*",
                    "",
                    em.group(1).strip(),
                ).strip(" ,-") or "รายจ่ายทั่วไป"
                amt = float(em.group(2).replace(",", ""))
                actions.append(
                    ExtractedAction(
                        intent="LOG_EXPENSE",
                        confidence=0.92,
                        expense_item=item_clean,
                        amount=amt,
                        category=guess_expense_category(item_clean),
                    )
                )
            continue

        # 5. Pure Math / Split Bill (`คิดเลข 1840 / 3`, `1250 + 7%`, `หารค่าข้าว 2400 4 คน`)
        m_split = re.search(r"หาร(?:ค่า\S+)?\s*(\d+(?:\.\d+)?)\s*(?:บาท\s*)?(?:กัน\s*)?(\d+)\s*คน", low)
        if m_split:
            actions.append(
                ExtractedAction(
                    intent="CALCULATE",
                    confidence=0.96,
                    math_expression=f"{m_split.group(1)} / {m_split.group(2)}",
                )
            )
            continue

        m_math = re.match(r"^(?:คิดเลข|คำนวณ)?\s*([\d\s().+\-*/%]+?)(?:\s*=|\s*เท่ากับเท่าไหร่|\s*ได้เท่าไหร่)?$", low)
        if m_math and any(op in m_math.group(1) for op in ("+", "-", "*", "/", "%")):
            actions.append(
                ExtractedAction(
                    intent="CALCULATE",
                    confidence=0.96,
                    math_expression=m_math.group(1).strip(),
                )
            )
            continue

        # 6. Complete Task by keyword or ID (`ส่งรายงานเสร็จแล้ว`, `จ่ายค่าไฟแล้วนะ`)
        m_complete = re.match(
            r"^(?:ทำ|จัดการ)?(.+?)(?:เสร็จแล้ว|เรียบร้อยแล้ว|จ่ายแล้ว)(?:นะ|ครับ|ค่ะ)?$",
            clause,
        )
        if m_complete:
            target = m_complete.group(1).strip()
            id_m = re.match(r"^(?:#|งาน(?:ที่|หมายเลข)?\s*)(\d+)$|^(\d+)$", target)
            explicit_id = int(id_m.group(1) or id_m.group(2)) if id_m else None
            actions.append(
                ExtractedAction(
                    intent="COMPLETE_TASK",
                    confidence=0.88,
                    target_task_id=explicit_id,
                    target_search_query=None if explicit_id else target,
                )
            )
            continue

        # 7. Reschedule Task (`เลื่อนนัดหมอฟันไปพรุ่งนี้ 14:00`, `เลื่อนส่งรายงานเป็นศุกร์หน้า บ่าย 2`)
        m_resched = re.match(r"^เลื่อน(?:งาน|นัด)?\s*(.+?)\s*(?:ไปเป็น|ไป|เป็น)\s*(.+)$", clause)
        if m_resched:
            target_kw = m_resched.group(1).strip()
            when_str = m_resched.group(2).strip()
            parsed_when = parse_task_quick_input(f"temp {when_str}", now_utc=now_utc, tz=tz)
            if parsed_when.due_at_utc is not None:
                id_m = re.match(r"^(?:#|งาน(?:ที่|หมายเลข)?\s*)(\d+)$|^(\d+)$", target_kw)
                explicit_id = int(id_m.group(1) or id_m.group(2)) if id_m else None
                actions.append(
                    ExtractedAction(
                        intent="RESCHEDULE_TASK",
                        confidence=0.87,
                        target_task_id=explicit_id,
                        target_search_query=None if explicit_id else target_kw,
                        due_at_iso=parsed_when.due_at_utc.isoformat(),
                    )
                )
                continue

        # 8. List Tasks (`มีงานอะไรค้างบ้าง`, `วันนี้ต้องทำอะไรบ้าง`)
        if re.search(r"(มีงานอะไร|ต้องทำอะไรบ้าง|เช็คงาน|ดูตารางงาน|งานค้าง)", low):
            flt = "overdue" if "เลยกำหนด" in low else "today" if "วันนี้" in low else "all_pending"
            actions.append(
                ExtractedAction(intent="LIST_TASKS", confidence=0.94, list_filter=flt)
            )
            continue

        # 9. Web Lookup (`อากาศ`, `ค่าเงิน`, `ค้นเว็บ`, `หาข้อมูลเรื่อง`)
        if re.search(r"(อากาศ|ค่าเงิน|เรท|ค้นเว็บ|หาข้อมูล|wikipedia|วิกิ)", low):
            actions.append(
                ExtractedAction(intent="WEB_LOOKUP", confidence=0.9, web_query=clause)
            )
            continue

        # 10. Default Task Creation when temporal cue or action verb is present
        cleaned_task = re.sub(
            r"^(?:ช่วย)?(?:เตือน(?:ให้|ว่า)?|เพิ่มงาน|จดงาน|อย่าลืม)\s*",
            "",
            clause,
        ).strip()
        cleaned_task = re.sub(r"\s+(?:แบบ)?(?:งานด่วน|ด่วนมาก|ด่วน)$", " !ด่วน", cleaned_task)
        parsed = parse_task_quick_input(cleaned_task, now_utc=now_utc, tz=tz)
        actions.append(
            ExtractedAction(
                intent="CREATE_TASK",
                confidence=0.85,
                title=parsed.title,
                priority=parsed.priority,
                due_at_iso=parsed.due_at_utc.isoformat() if parsed.due_at_utc else None,
            )
        )

    return AssistantEnvelope(actions=actions, assistant_reply="")


class GeminiStructuredParser:
    """Calls Gemini 2.5 Flash with strict `responseSchema` and falls back cleanly if unconfigured."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        api_key: Optional[str] = None,
        model: str = "gemini-2.5-flash",
    ) -> None:
        self._http = http_client
        self._api_key = (api_key or "").strip()
        self._model = model

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key)

    async def parse(
        self,
        raw_text: str,
        *,
        now_utc: datetime,
        tz: ZoneInfo = BANGKOK_TZ,
    ) -> AssistantEnvelope:
        if not self.is_configured:
            return parse_natural_thai_locally(raw_text, now_utc=now_utc, tz=tz)

        now_local = now_utc.astimezone(tz)
        system_prompt = (
            "You are the NLU router for Personal Assistant Mark 1 (Single-User Thai/English assistant).\n"
            f"Current datetime: {now_local.isoformat()} ({now_local.strftime('%A')}, Asia/Bangkok UTC+7).\n"
            "Rules:\n"
            "1. Extract 1..6 structured actions matching the schema.\n"
            "2. Convert all relative Thai/English dates ('พรุ่งนี้', 'มะรืน', 'ศุกร์หน้า', 'อีก 2 ชั่วโมง') "
            "into Gregorian CE ISO-8601 strings with +07:00 offset in `due_at_iso`.\n"
            "3. Never calculate math yourself: set intent='CALCULATE' and put the arithmetic in `math_expression`.\n"
            "4. For general Q&A, translation, drafting, or coding requests, set intent='CHAT_REPLY' "
            "and write a concise, helpful Thai answer in `assistant_reply`."
        )

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._model}:generateContent?key={self._api_key}"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": raw_text}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "responseSchema": GEMINI_RESPONSE_SCHEMA,
            },
        }
        resp = await self._http.post(url, json=payload, timeout=12.0)
        resp.raise_for_status()
        data = resp.json()
        raw_json_str = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed_dict = json.loads(raw_json_str)
        return AssistantEnvelope.model_validate(parsed_dict)
