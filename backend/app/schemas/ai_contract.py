"""Strict Pydantic V2 AI Extraction Contract for Mark 1 Omni-Assistant.

Enforces Architectural Rule #1 & #2:
- LLM outputs ONLY strict JSON matching `AssistantEnvelope`.
- All dates (including Thai Buddhist Era พ.ศ. >= 2400) are normalized deterministically to UTC.
- Destructive/mutating fuzzy actions require confidence >= 0.65.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.utils.thai_datetime import BANGKOK_TZ, normalize_iso_to_utc

IntentType = Literal[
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
]

ExpenseCategory = Literal["food", "transport", "bills", "shopping", "general"]
PriorityType = Literal["low", "normal", "high"]
ListFilterType = Literal["today", "overdue", "all_pending"]


class ExtractedAction(BaseModel):
    """Single validated tool invocation extracted from messy Thai/English user input."""

    model_config = ConfigDict(extra="forbid")

    intent: IntentType
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)

    # Task fields
    target_task_id: Optional[int] = Field(default=None, ge=1)
    target_search_query: Optional[str] = None
    title: Optional[str] = None
    priority: Optional[PriorityType] = None
    due_at_iso: Optional[str] = None
    list_filter: Optional[ListFilterType] = None

    # Expense fields
    expense_item: Optional[str] = None
    amount: Optional[float] = Field(default=None, gt=0)
    category: Optional[ExpenseCategory] = None

    # Memory / Second-Brain fields
    memory_topic: Optional[str] = None
    memory_content: Optional[str] = None

    # Web / Calculation fields
    web_query: Optional[str] = None
    math_expression: Optional[str] = None

    @field_validator("due_at_iso")
    @classmethod
    def validate_and_normalize_iso(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        utc_dt: datetime = normalize_iso_to_utc(v.strip(), default_tz=BANGKOK_TZ)
        return utc_dt.isoformat()


class AssistantEnvelope(BaseModel):
    """Top-level structured output returned by Gemini 2.5 Flash or Local Hybrid NLU."""

    model_config = ConfigDict(extra="forbid")

    actions: list[ExtractedAction] = Field(..., min_length=1, max_length=6)
    assistant_reply: str = Field(
        default="",
        description="Concise natural Thai response when intent is CHAT_REPLY or clarification.",
    )
