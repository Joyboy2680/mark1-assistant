"""Unit tests for Thai/English relative date-time parsing and Asia/Bangkok <-> UTC normalization."""

from datetime import datetime, timezone

import pytest

from app.utils.thai_datetime import (
    BANGKOK_TZ,
    format_bangkok_dt,
    normalize_iso_to_utc,
    parse_task_quick_input,
)

# Anchor: Wednesday, 2026-11-25 13:00:00+07:00 == 2026-11-25 06:00:00+00:00
ANCHOR_WED_UTC = datetime(2026, 11, 25, 6, 0, 0, tzinfo=timezone.utc)

# Anchor: Friday, 2026-11-27 15:30:00+07:00 == 2026-11-27 08:30:00+00:00
ANCHOR_FRI_UTC = datetime(2026, 11, 27, 8, 30, 0, tzinfo=timezone.utc)


def test_tomorrow_and_priority_extraction() -> None:
    res = parse_task_quick_input("จ่ายค่าไฟ พรุ่งนี้ 10:00 !ด่วน", now_utc=ANCHOR_WED_UTC)
    assert res.title == "จ่ายค่าไฟ"
    assert res.priority == "high"
    # 2026-11-26 10:00+07:00 == 2026-11-26 03:00+00:00
    assert res.due_at_utc == datetime(2026, 11, 26, 3, 0, tzinfo=timezone.utc)


def test_day_after_tomorrow_maruen() -> None:
    res = parse_task_quick_input("นัดหมอฟัน มะรืน บ่าย 2 ครึ่ง", now_utc=ANCHOR_WED_UTC)
    assert res.title == "นัดหมอฟัน"
    # Wed Nov 25 + 2d = Fri Nov 27 at 14:30+07:00 == 07:30+00:00
    assert res.due_at_utc == datetime(2026, 11, 27, 7, 30, tzinfo=timezone.utc)


def test_thai_weekday_this_vs_next_from_wednesday() -> None:
    # From Wednesday Nov 25:
    # `ศุกร์นี้` = Friday Nov 27 (same Mon-Sun week)
    this_fri = parse_task_quick_input("ส่ง draft ศุกร์นี้ 16:00", now_utc=ANCHOR_WED_UTC)
    assert this_fri.due_at_utc == datetime(2026, 11, 27, 9, 0, tzinfo=timezone.utc)

    # `ศุกร์หน้า` = Friday Dec 4 (next Mon-Sun week)
    next_fri = parse_task_quick_input("ส่งรายงาน ศุกร์หน้า บ่าย 2", now_utc=ANCHOR_WED_UTC)
    assert next_fri.title == "ส่งรายงาน"
    assert next_fri.due_at_utc == datetime(2026, 12, 4, 7, 0, tzinfo=timezone.utc)


def test_thai_weekday_next_from_friday() -> None:
    # From Friday Nov 27:
    # `ศุกร์หน้า` = Friday Dec 4 (+7 days)
    next_fri = parse_task_quick_input("ประชุมทีม ศุกร์หน้า 09.30 น.", now_utc=ANCHOR_FRI_UTC)
    assert next_fri.due_at_utc == datetime(2026, 12, 4, 2, 30, tzinfo=timezone.utc)

    # `จันทร์หน้า` from Friday Nov 27 = upcoming Monday Nov 30 (+3 days, start of next week)
    next_mon = parse_task_quick_input("โทรหาลูกค้า จันทร์หน้า 10 โมงเช้า", now_utc=ANCHOR_FRI_UTC)
    assert next_mon.due_at_utc == datetime(2026, 11, 30, 3, 0, tzinfo=timezone.utc)


def test_sunday_vs_next_week_disambiguation() -> None:
    # From Wednesday Nov 25:
    # `วันอาทิตย์นี้` -> Sunday Nov 29
    sun = parse_task_quick_input("กินข้าวกับที่บ้าน วันอาทิตย์นี้ เที่ยง", now_utc=ANCHOR_WED_UTC)
    assert sun.due_at_utc == datetime(2026, 11, 29, 5, 0, tzinfo=timezone.utc)

    # Bare `อาทิตย์หน้า` -> +7 days (Wednesday Dec 2 at default 09:00+07:00 == 02:00 UTC)
    nw = parse_task_quick_input("ต่ออายุประกัน อาทิตย์หน้า", now_utc=ANCHOR_WED_UTC)
    assert nw.due_at_utc == datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("raw_text", "expected_title", "expected_utc"),
    [
        (
            "ปิดเตาอบ อีก 2 ชั่วโมง",
            "ปิดเตาอบ",
            datetime(2026, 11, 27, 10, 30, tzinfo=timezone.utc),
        ),
        (
            "เช็คเสื้อผ้า อีกสองชั่วโมง",
            "เช็คเสื้อผ้า",
            datetime(2026, 11, 27, 10, 30, tzinfo=timezone.utc),
        ),
        (
            "โทรกลับหาทีม อีก 45 นาที",
            "โทรกลับหาทีม",
            datetime(2026, 11, 27, 9, 15, tzinfo=timezone.utc),
        ),
        (
            "พักสายตา อีกครึ่งชั่วโมง",
            "พักสายตา",
            datetime(2026, 11, 27, 9, 0, tzinfo=timezone.utc),
        ),
        (
            "ตรวจเซิร์ฟเวอร์ อีก ๑ ชม. ครึ่ง",
            "ตรวจเซิร์ฟเวอร์",
            datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc),
        ),
    ],
)
def test_relative_hour_and_minute_offsets(
    raw_text: str,
    expected_title: str,
    expected_utc: datetime,
) -> None:
    res = parse_task_quick_input(raw_text, now_utc=ANCHOR_FRI_UTC)
    assert res.title == expected_title
    assert res.due_at_utc == expected_utc


def test_thai_night_time_and_buddhist_era_dates() -> None:
    # 15/12/2569 (พ.ศ.) at ทุ่มครึ่ง (19:30+07:00 == 12:30 UTC on 2026-12-15)
    res = parse_task_quick_input("ยื่นภาษี 15/12/2569 ทุ่มครึ่ง", now_utc=ANCHOR_FRI_UTC)
    assert res.title == "ยื่นภาษี"
    assert res.due_at_utc == datetime(2026, 12, 15, 12, 30, tzinfo=timezone.utc)

    # Thai month abbr + 2-digit Buddhist year `69` -> 2026
    res2 = parse_task_quick_input("จ่ายค่าส่วนกลาง 20 ธ.ค. 69", now_utc=ANCHOR_FRI_UTC)
    assert res2.title == "จ่ายค่าส่วนกลาง"
    assert res2.due_at_utc == datetime(2026, 12, 20, 2, 0, tzinfo=timezone.utc)


def test_iso_buddhist_year_normalizer_and_formatter() -> None:
    utc_dt = normalize_iso_to_utc("2569-11-28T07:30:00+07:00")
    assert utc_dt == datetime(2026, 11, 28, 0, 30, tzinfo=timezone.utc)
    formatted = format_bangkok_dt(utc_dt, BANGKOK_TZ)
    assert formatted == "ส. 28 Nov 2026 07:30 น."


def test_task_without_any_schedule() -> None:
    res = parse_task_quick_input("ซื้อถ่านไฟฉาย AAA !low", now_utc=ANCHOR_FRI_UTC)
    assert res.title == "ซื้อถ่านไฟฉาย AAA"
    assert res.priority == "low"
    assert res.due_at_utc is None
    assert res.remind_at_utc is None
