"""Interactive CLI verifier for testing Thai/English relative date-time parsing."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

from app.utils.thai_datetime import BANGKOK_TZ, format_bangkok_dt, parse_task_quick_input

SAMPLE_INPUTS = [
    "จ่ายค่าไฟ พรุ่งนี้ 10:00 !ด่วน",
    "นัดหมอฟัน มะรืน บ่าย 2 ครึ่ง",
    "ส่งรายงาน ศุกร์หน้า 09.30 น.",
    "ปิดเตาอบ อีก 2 ชั่วโมง",
    "ยื่นภาษี 15/12/2569 ทุ่มครึ่ง",
]


def main() -> int:
    now_utc = datetime.now(timezone.utc)
    inputs = sys.argv[1:] if len(sys.argv) > 1 else SAMPLE_INPUTS

    print(f"Reference Now (Asia/Bangkok): {now_utc.astimezone(BANGKOK_TZ).isoformat()}")
    print("-" * 72)
    for raw in inputs:
        parsed = parse_task_quick_input(raw, now_utc=now_utc, tz=BANGKOK_TZ)
        output = {
            "raw_input": raw,
            "title": parsed.title,
            "priority": parsed.priority,
            "due_at_bangkok": format_bangkok_dt(parsed.due_at_utc, BANGKOK_TZ),
            "due_at_utc": parsed.due_at_utc.isoformat() if parsed.due_at_utc else None,
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
