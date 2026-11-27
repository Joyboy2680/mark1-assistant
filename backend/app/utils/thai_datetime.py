"""Deterministic Thai & English date-time parser and Asia/Bangkok <-> UTC normalizer.

Handles:
- Thai numerals (`๐-๙`) and basic Thai number words (`หนึ่ง`/`นึง`, `สอง`, ..., `ครึ่ง`)
- Relative offsets: `อีก 2 ชั่วโมง`, `อีก 45 นาที`, `อีก 1 ชม. ครึ่ง`, `อีก 3 วัน`, `in 2 hours`, `in 30m`
- Relative days: `วันนี้`, `พรุ่งนี้`, `มะรืน` / `มะรืนนี้`, `สัปดาห์หน้า`, `today`, `tomorrow`
- Thai & English weekdays: `ศุกร์นี้`, `ศุกร์หน้า`, `วันจันทร์หน้า`, `next friday`
  - Mon(0)..Sun(6) week semantics: `หน้า` jumps to next Mon-Sun week when target day > current day,
    or resolves to the upcoming day in the new week when target day <= current day.
- Explicit dates (CE & Buddhist Era พ.ศ. >= 2400): `2026-12-15`, `15/12/2569`, `15/12/69`, `15 ธ.ค. 69`
- Colloquial Thai clock & 24h time: `14:30`, `09.30 น.`, `บ่าย 2 ครึ่ง`, `10 โมงเช้า`, `ทุ่มครึ่ง`, `ตี 5`
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal, Optional
from zoneinfo import ZoneInfo

BANGKOK_TZ = ZoneInfo("Asia/Bangkok")

PriorityLevel = Literal["low", "normal", "high"]

_THAI_DIGITS_MAP = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")

_THAI_WORD_NUMBERS: list[tuple[str, str]] = [
    ("สี่สิบห้า", "45"),
    ("สามสิบ", "30"),
    ("ยี่สิบ", "20"),
    ("สิบห้า", "15"),
    ("สิบสอง", "12"),
    ("สิบเอ็ด", "11"),
    ("สิบ", "10"),
    ("เก้า", "9"),
    ("แปด", "8"),
    ("เจ็ด", "7"),
    ("หก", "6"),
    ("ห้า", "5"),
    ("สี่", "4"),
    ("สาม", "3"),
    ("สอง", "2"),
    ("หนึ่ง", "1"),
]

# ISO weekday index: Monday = 0 ... Sunday = 6
_WEEKDAY_TOKENS: list[tuple[str, int]] = [
    ("พฤหัสบดี", 3),
    ("พฤหัส", 3),
    ("วันอาทิตย์", 6),
    ("จันทร์", 0),
    ("อังคาร", 1),
    ("พุธ", 2),
    ("ศุกร์", 4),
    ("เสาร์", 5),
    ("monday", 0),
    ("tuesday", 1),
    ("wednesday", 2),
    ("thursday", 3),
    ("friday", 4),
    ("saturday", 5),
    ("sunday", 6),
]

_THAI_MONTHS: dict[str, int] = {
    "มกราคม": 1,
    "ม.ค.": 1,
    "มค": 1,
    "กุมภาพันธ์": 2,
    "ก.พ.": 2,
    "กพ": 2,
    "มีนาคม": 3,
    "มี.ค.": 3,
    "มีค": 3,
    "เมษายน": 4,
    "เม.ย.": 4,
    "เมย": 4,
    "พฤษภาคม": 5,
    "พ.ค.": 5,
    "พค": 5,
    "มิถุนายน": 6,
    "มิ.ย.": 6,
    "มิย": 6,
    "กรกฎาคม": 7,
    "ก.ค.": 7,
    "กค": 7,
    "สิงหาคม": 8,
    "ส.ค.": 8,
    "สค": 8,
    "กันยายน": 9,
    "ก.ย.": 9,
    "กย": 9,
    "ตุลาคม": 10,
    "ต.ค.": 10,
    "ตค": 10,
    "พฤศจิกายน": 11,
    "พ.ย.": 11,
    "พย": 11,
    "ธันวาคม": 12,
    "ธ.ค.": 12,
    "ธค": 12,
}

_THAI_WEEKDAY_SHORT = ("จ.", "อ.", "พ.", "พฤ.", "ศ.", "ส.", "อา.")
_EN_MONTH_SHORT = (
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


@dataclass(frozen=True)
class ParsedTaskInput:
    """Result of deterministic parsing on a quick-add task string."""

    title: str
    priority: PriorityLevel
    due_at_utc: Optional[datetime]
    remind_at_utc: Optional[datetime]


def normalize_year_to_ce(year: int, *, two_digit: bool = False) -> int:
    """Normalize Gregorian CE / Thai Buddhist Era (พ.ศ.) years into 4-digit CE."""
    if two_digit:
        # In Thailand, 2-digit years >= 60 (e.g. 69 = พ.ศ. 2569 -> 2026) represent Buddhist Era
        if year >= 60:
            return (2500 + year) - 543
        return 2000 + year
    if year >= 2400:
        return year - 543
    return year


def normalize_iso_to_utc(iso_str: str, default_tz: ZoneInfo = BANGKOK_TZ) -> datetime:
    """Parse an ISO-8601 datetime string, fix Buddhist Era years if present, and return UTC."""
    cleaned = iso_str.strip().translate(_THAI_DIGITS_MAP)
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"

    year_match = re.match(r"^(\d{4})(-.*)$", cleaned)
    if year_match:
        ce_year = normalize_year_to_ce(int(year_match.group(1)))
        cleaned = f"{ce_year:04d}{year_match.group(2)}"

    parsed = datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=default_tz)
    return parsed.astimezone(timezone.utc)


def format_bangkok_dt(dt_utc: Optional[datetime], tz: ZoneInfo = BANGKOK_TZ) -> str:
    """Format a UTC timestamp into a concise Thai/English Bangkok display string."""
    if dt_utc is None:
        return "ไม่ระบุเวลา"
    local_dt = dt_utc.astimezone(tz)
    wd_label = _THAI_WEEKDAY_SHORT[local_dt.weekday()]
    month_label = _EN_MONTH_SHORT[local_dt.month]
    return f"{wd_label} {local_dt.day:02d} {month_label} {local_dt.year} {local_dt.strftime('%H:%M')} น."


def _replace_thai_number_words_in_time_context(text: str) -> str:
    """Convert Thai number words used inside temporal expressions into ASCII digits."""
    out = text.translate(_THAI_DIGITS_MAP)
    # Handle special idioms first
    out = re.sub(r"อีก\s*ครึ่ง\s*(ชั่วโมง|ชม\.?)", "อีก 30 นาที", out)
    out = re.sub(r"ทุ่ม\s*(นึง|หนึ่ง)", "1 ทุ่ม", out)
    out = re.sub(r"บ่าย\s*โมง", "บ่าย 1 โมง", out)
    for word, digit in _THAI_WORD_NUMBERS:
        out = re.sub(
            rf"(อีก|ตี|บ่าย)\s*{word}",
            rf"\1 {digit}",
            out,
        )
        out = re.sub(
            rf"{word}(?=\s*(?:ชั่วโมง|ชม\.?|นาที|วัน|ทุ่ม|โมง))",
            f"{digit}",
            out,
        )
    return out


def _extract_priority(text: str) -> tuple[str, PriorityLevel]:
    """Extract `!ด่วน` / `!high` / `!low` markers and return cleaned text + priority."""
    high_pattern = re.compile(r"(?:^|\s)!(?:ด่วนมาก|ด่วน|สำคัญ|high|urgent)(?=\s|$)", re.IGNORECASE)
    low_pattern = re.compile(r"(?:^|\s)!(?:ชิว|ไม่ด่วน|low)(?=\s|$)", re.IGNORECASE)

    if high_pattern.search(text):
        return high_pattern.sub(" ", text).strip(), "high"
    if low_pattern.search(text):
        return low_pattern.sub(" ", text).strip(), "low"
    return text.strip(), "normal"


def _parse_relative_offset(norm_text: str) -> Optional[tuple[timedelta, tuple[int, int]]]:
    """Match relative offsets like `อีก 2 ชั่วโมง`, `อีก 1 ชม. ครึ่ง`, `อีก 45 นาที`, `in 2 hours`."""
    # Thai relative hours + optional half/minutes
    m_th_hm = re.search(
        r"อีก\s*(\d+(?:\.\d+)?)\s*(?:ชั่วโมง|ชม\.?)(?:\s*(ครึ่ง|(\d+)\s*นาที))?",
        norm_text,
    )
    if m_th_hm:
        hours = float(m_th_hm.group(1))
        extra_mins = 30 if m_th_hm.group(2) == "ครึ่ง" else int(m_th_hm.group(3) or 0)
        return timedelta(minutes=round(hours * 60) + extra_mins), m_th_hm.span()

    # Thai relative minutes
    m_th_m = re.search(r"อีก\s*(\d+)\s*นาที", norm_text)
    if m_th_m:
        return timedelta(minutes=int(m_th_m.group(1))), m_th_m.span()

    # Thai relative days (returns None here if followed by explicit clock time? Handled as date if needed,
    # Wait: if no clock time, `อีก 3 วัน` can still be parsed as a date offset so clock time works too!)
    # English relative hours / minutes
    m_en = re.search(
        r"\bin\s+(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m)\b",
        norm_text,
        re.IGNORECASE,
    )
    if m_en:
        val = float(m_en.group(1))
        unit = m_en.group(2).lower()
        if unit.startswith("h"):
            return timedelta(minutes=round(val * 60)), m_en.span()
        return timedelta(minutes=round(val)), m_en.span()

    return None


def _resolve_weekday(current_date: date, target_wd: int, modifier: Optional[str]) -> date:
    """Resolve Thai/English weekday relative to `current_date` (Monday=0 .. Sunday=6)."""
    current_wd = current_date.weekday()
    days_ahead = (target_wd - current_wd) % 7

    if modifier in ("หน้า", "next"):
        # Mon-Sun week rule:
        # If target_wd > current_wd, target is later in THIS week -> jump +7 to next week.
        # If target_wd <= current_wd, upcoming occurrence (1..7 days ahead) is already in next week.
        if target_wd > current_wd:
            return current_date + timedelta(days=days_ahead + 7)
        return current_date + timedelta(days=days_ahead if days_ahead > 0 else 7)

    if modifier in ("นี้", "this"):
        return current_date + timedelta(days=days_ahead)

    # Bare weekday (e.g., `วันศุกร์`) -> upcoming occurrence (today if same day; caller rolls +7 if time passed)
    return current_date + timedelta(days=days_ahead)


def _parse_date_component(
    norm_text: str, now_local: datetime
) -> tuple[Optional[date], bool, list[tuple[int, int]]]:
    """Extract target date, whether it was a bare same-day weekday, and matched spans."""
    spans: list[tuple[int, int]] = []
    today = now_local.date()

    # 1. Explicit ISO date: YYYY-MM-DD
    m_iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", norm_text)
    if m_iso:
        y = normalize_year_to_ce(int(m_iso.group(1)))
        dt_val = date(y, int(m_iso.group(2)), int(m_iso.group(3)))
        spans.append(m_iso.span())
        return dt_val, False, spans

    # 2. Explicit slash date: DD/MM/YYYY or DD/MM/YY
    m_slash = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", norm_text)
    if m_slash:
        day_i, month_i, raw_y = int(m_slash.group(1)), int(m_slash.group(2)), m_slash.group(3)
        if 1 <= month_i <= 12 and 1 <= day_i <= 31:
            if raw_y is not None:
                y = normalize_year_to_ce(int(raw_y), two_digit=(len(raw_y) == 2))
                dt_val = date(y, month_i, day_i)
            else:
                dt_val = date(today.year, month_i, day_i)
                if dt_val < today:
                    dt_val = date(today.year + 1, month_i, day_i)
            spans.append(m_slash.span())
            return dt_val, False, spans

    # 3. Thai month names: `15 ธ.ค. 2569`, `15 ธันวาคม`, `5 ม.ค. 70`
    month_keys = sorted(_THAI_MONTHS.keys(), key=len, reverse=True)
    month_regex = "|".join(re.escape(k) for k in month_keys)
    m_th_month = re.search(
        rf"(?:วันที่\s*)?(\d{{1,2}})\s*({month_regex})(?:\s*(?:พ\.ศ\.|ค\.ศ\.)?\s*(\d{{2,4}}))?",
        norm_text,
    )
    if m_th_month:
        day_i = int(m_th_month.group(1))
        month_i = _THAI_MONTHS[m_th_month.group(2)]
        raw_y = m_th_month.group(3)
        if raw_y:
            y = normalize_year_to_ce(int(raw_y), two_digit=(len(raw_y) == 2))
            dt_val = date(y, month_i, day_i)
        else:
            dt_val = date(today.year, month_i, day_i)
            if dt_val < today:
                dt_val = date(today.year + 1, month_i, day_i)
        spans.append(m_th_month.span())
        return dt_val, False, spans

    # 4. Relative multi-day offset: `อีก 3 วัน` / `in 3 days`
    m_days_th = re.search(r"อีก\s*(\d+)\s*วัน", norm_text)
    if m_days_th:
        spans.append(m_days_th.span())
        return today + timedelta(days=int(m_days_th.group(1))), False, spans

    m_days_en = re.search(r"\bin\s+(\d+)\s*days?\b", norm_text, re.IGNORECASE)
    if m_days_en:
        spans.append(m_days_en.span())
        return today + timedelta(days=int(m_days_en.group(1))), False, spans

    # 5. Named relative days (`มะรืน` before `วันนี้`/`พรุ่งนี้`)
    m_maruen = re.search(r"(?:วัน)?มะรืน(?:นี้)?|\bday after tomorrow\b", norm_text, re.IGNORECASE)
    if m_maruen:
        spans.append(m_maruen.span())
        return today + timedelta(days=2), False, spans

    m_tmr = re.search(r"(?:วัน)?พรุ่งนี้|\btomorrow\b|\btmr\b", norm_text, re.IGNORECASE)
    if m_tmr:
        spans.append(m_tmr.span())
        return today + timedelta(days=1), False, spans

    # Match `วันอาทิตย์(หน้า|นี้)?` BEFORE `อาทิตย์หน้า` so Sunday is never shadowed by "next week"
    m_sunday_th = re.search(r"วัน\s*อาทิตย์\s*(หน้า|นี้)?", norm_text)
    if m_sunday_th:
        mod = m_sunday_th.group(1)
        spans.append(m_sunday_th.span())
        resolved = _resolve_weekday(today, 6, mod)
        return resolved, (mod is None and resolved == today), spans

    m_next_week = re.search(r"(?:สัปดาห์|อาทิตย์)หน้า|\bnext\s+week\b", norm_text, re.IGNORECASE)
    if m_next_week:
        spans.append(m_next_week.span())
        return today + timedelta(days=7), False, spans

    # 6. Thai & English weekdays (`วันศุกร์หน้า`, `ศุกร์หน้า`, `ศุกร์นี้`, `next friday`)
    for token, wd_idx in _WEEKDAY_TOKENS:
        if token == "วันอาทิตย์":
            continue
        if token.isascii():
            m_wd = re.search(
                rf"\b(?:(next|this)\s+)?{token}\b",
                norm_text,
                re.IGNORECASE,
            )
            if m_wd:
                mod = m_wd.group(1).lower() if m_wd.group(1) else None
                spans.append(m_wd.span())
                resolved = _resolve_weekday(today, wd_idx, mod)
                return resolved, (mod is None and resolved == today), spans
        else:
            pattern = (
                rf"(?:วัน\s*{token}\s*(หน้า|นี้)?|{token}\s*(หน้า|นี้)|(?:^|(?<=\s)){token}(?=\s|$))"
            )
            m_wd = re.search(pattern, norm_text)
            if m_wd:
                mod = m_wd.group(1) or m_wd.group(2)
                spans.append(m_wd.span())
                resolved = _resolve_weekday(today, wd_idx, mod)
                return resolved, (mod is None and resolved == today), spans

    # 7. Today markers (`วันนี้`, `คืนนี้`, `เย็นนี้`, `เช้านี้`, `บ่ายนี้`, `today`, `tonight`)
    m_today = re.search(
        r"วันนี้|คืนนี้|เย็นนี้|บ่ายนี้|เช้านี้|\btoday\b|\btonight\b",
        norm_text,
        re.IGNORECASE,
    )
    if m_today:
        spans.append(m_today.span())
        return today, False, spans

    return None, False, spans


def _parse_time_component(norm_text: str) -> tuple[Optional[time], list[tuple[int, int]]]:
    """Extract explicit clock time or period-of-day default from normalized text."""
    spans: list[tuple[int, int]] = []

    # 1. Explicit 12h AM/PM: `2:30pm`, `9am`
    m_ampm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", norm_text, re.IGNORECASE)
    if m_ampm:
        hh = int(m_ampm.group(1))
        mm = int(m_ampm.group(2) or 0)
        meridiem = m_ampm.group(3).lower()
        if 1 <= hh <= 12 and 0 <= mm <= 59:
            if meridiem == "pm" and hh != 12:
                hh += 12
            elif meridiem == "am" and hh == 12:
                hh = 0
            spans.append(m_ampm.span())
            return time(hh, mm), spans

    # 2. Explicit 24h clock: `14:30`, `14:30 น.`, `09.30 น.`
    # Require `:` OR trailing `น.` for dot notation so decimals like `2.5` are not mistaken for time.
    m_24h = re.search(
        r"(?:เวลา\s*)?(?<!\d)([01]?\d|2[0-3])(?::([0-5]\d)\s*(?:น\.?)?|\.([0-5]\d)\s*น\.?)",
        norm_text,
    )
    if m_24h:
        hh = int(m_24h.group(1))
        mm = int(m_24h.group(2) or m_24h.group(3))
        spans.append(m_24h.span())
        return time(hh, mm), spans

    # 3. Thai midnight / noon: `เที่ยงคืน(ครึ่ง)?`, `เที่ยง(ตรง|ครึ่ง)?`
    m_midnight = re.search(r"(?:ตอน\s*)?เที่ยงคืน(?:\s*(ครึ่ง|(\d{1,2})\s*นาที))?", norm_text)
    if m_midnight:
        mm = 30 if m_midnight.group(1) == "ครึ่ง" else int(m_midnight.group(2) or 0)
        spans.append(m_midnight.span())
        return time(0, min(mm, 59)), spans

    m_noon = re.search(r"(?:ตอน\s*)?เที่ยง(?:\s*ตรง|\s*(ครึ่ง|(\d{1,2})\s*นาที))?", norm_text)
    if m_noon:
        mm = 30 if m_noon.group(1) == "ครึ่ง" else int(m_noon.group(2) or 0)
        spans.append(m_noon.span())
        return time(12, min(mm, 59)), spans

    # 4. Thai `ตี 1..5` (01:00..05:00)
    m_tee = re.search(r"(?:เวลา\s*|ตอน\s*)?ตี\s*([1-5])(?:\s*(ครึ่ง|(\d{1,2})\s*นาที))?", norm_text)
    if m_tee:
        hh = int(m_tee.group(1))
        mm = 30 if m_tee.group(2) == "ครึ่ง" else int(m_tee.group(3) or 0)
        spans.append(m_tee.span())
        return time(hh, min(mm, 59)), spans

    # 5. Thai afternoon `บ่าย 1..4 (โมง)? (ครึ่ง)?`
    m_bai = re.search(
        r"(?:เวลา\s*|ตอน\s*)?บ่าย\s*([1-4])(?:\s*โมง)?(?:\s*(ครึ่ง|(\d{1,2})\s*นาที))?",
        norm_text,
    )
    if m_bai:
        hh = 12 + int(m_bai.group(1))
        mm = 30 if m_bai.group(2) == "ครึ่ง" else int(m_bai.group(3) or 0)
        spans.append(m_bai.span())
        return time(hh, min(mm, 59)), spans

    # 6. Thai night `1..5 ทุ่ม` or `ทุ่มครึ่ง`
    m_thum = re.search(
        r"(?:เวลา\s*|ตอน\s*)?(?:([1-5])\s*)?ทุ่ม(?:\s*(ครึ่ง|(\d{1,2})\s*นาที))?",
        norm_text,
    )
    if m_thum:
        base_thum = int(m_thum.group(1) or 1)
        hh = 18 + base_thum
        mm = 30 if m_thum.group(2) == "ครึ่ง" else int(m_thum.group(3) or 0)
        spans.append(m_thum.span())
        return time(hh, min(mm, 59)), spans

    # 7. Thai `โมง` (`6..11 โมง(เช้า)?`, `4..6 โมงเย็น`, `1..3 โมงบ่าย`)
    m_mong = re.search(
        r"(?:เวลา\s*|ตอน\s*)?(\d{1,2})\s*โมง(?:\s*(เช้า|บ่าย|เย็น))?(?:\s*(ครึ่ง|(\d{1,2})\s*นาที))?",
        norm_text,
    )
    if m_mong:
        raw_h = int(m_mong.group(1))
        period = m_mong.group(2)
        mm = 30 if m_mong.group(3) == "ครึ่ง" else int(m_mong.group(4) or 0)
        if period == "เย็น" or (period is None and 1 <= raw_h <= 5):
            hh = raw_h + 12 if raw_h < 12 else raw_h
        elif period == "บ่าย":
            hh = raw_h + 12 if raw_h < 12 else raw_h
        else:
            # 6..11 โมง or โมงเช้า -> morning; 12 โมง -> 12:00
            hh = raw_h if raw_h <= 12 else raw_h % 24
        if 0 <= hh <= 23:
            spans.append(m_mong.span())
            return time(hh, min(mm, 59)), spans

    # 8. Coarse period-of-day hints (`เช้า`, `บ่าย`, `เย็น`, `ค่ำ`, `คืนนี้`, `tonight`)
    if re.search(r"ตอนเช้า|เช้านี้|\bmorning\b", norm_text, re.IGNORECASE):
        m = re.search(r"ตอนเช้า|\bmorning\b", norm_text, re.IGNORECASE)
        if m:
            spans.append(m.span())
        return time(9, 0), spans

    if re.search(r"ตอนบ่าย|บ่ายนี้|\bafternoon\b", norm_text, re.IGNORECASE):
        m = re.search(r"ตอนบ่าย|\bafternoon\b", norm_text, re.IGNORECASE)
        if m:
            spans.append(m.span())
        return time(14, 0), spans

    if re.search(r"ตอนเย็น|เย็นนี้|\bevening\b", norm_text, re.IGNORECASE):
        m = re.search(r"ตอนเย็น|\bevening\b", norm_text, re.IGNORECASE)
        if m:
            spans.append(m.span())
        return time(18, 0), spans

    if re.search(r"ตอนค่ำ|คืนนี้|ตอนดึก|\btonight\b", norm_text, re.IGNORECASE):
        m = re.search(r"ตอนค่ำ|ตอนดึก|\btonight\b", norm_text, re.IGNORECASE)
        if m:
            spans.append(m.span())
        return time(20, 0), spans

    return None, spans


def _strip_spans_for_title(norm_text: str, spans: list[tuple[int, int]], fallback: str) -> str:
    """Remove matched date/time spans cleanly to isolate the actionable task title."""
    if not spans:
        return fallback.strip()

    chars = list(norm_text)
    for start, end in spans:
        for idx in range(max(0, start), min(len(chars), end)):
            chars[idx] = " "

    candidate = "".join(chars)
    candidate = re.sub(r"\s+", " ", candidate).strip()
    candidate = re.sub(r"^(?:(?:ตอน|เวลา|วันที่|ภายใน|at|on|by)\s+)+", "", candidate, flags=re.IGNORECASE)
    candidate = re.sub(r"(?:\s+(?:ตอน|เวลา|วันที่|ภายใน|at|on|by))+$", "", candidate, flags=re.IGNORECASE)
    candidate = candidate.strip(" -–—,|")
    return candidate if candidate else fallback.strip()


def parse_task_quick_input(
    raw_input: str,
    *,
    now_utc: Optional[datetime] = None,
    tz: ZoneInfo = BANGKOK_TZ,
) -> ParsedTaskInput:
    """Deterministically parse a mixed Thai/English task string into title, priority, and UTC schedule."""
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(tz)

    text_no_prio, priority = _extract_priority(raw_input)
    if not text_no_prio:
        raise ValueError("Task title cannot be empty.")

    norm_text = _replace_thai_number_words_in_time_context(text_no_prio)

    # 1. Check exact relative offset first (`อีก 2 ชั่วโมง`, `อีก 30 นาที`, `in 2 hours`)
    rel_offset = _parse_relative_offset(norm_text)
    if rel_offset is not None:
        delta, span = rel_offset
        target_local = (now_local + delta).replace(second=0, microsecond=0)
        target_utc = target_local.astimezone(timezone.utc)
        title = _strip_spans_for_title(norm_text, [span], fallback=text_no_prio)
        return ParsedTaskInput(
            title=title,
            priority=priority,
            due_at_utc=target_utc,
            remind_at_utc=target_utc,
        )

    # 2. Parse date & time components independently
    parsed_date, is_bare_same_weekday, date_spans = _parse_date_component(norm_text, now_local)
    parsed_time, time_spans = _parse_time_component(norm_text)

    if parsed_date is None and parsed_time is None:
        return ParsedTaskInput(
            title=text_no_prio.strip(),
            priority=priority,
            due_at_utc=None,
            remind_at_utc=None,
        )

    effective_time = parsed_time if parsed_time is not None else time(9, 0)

    if parsed_date is None:
        # Time given without date -> today if still upcoming, else tomorrow
        candidate_dt = datetime.combine(now_local.date(), effective_time, tzinfo=tz)
        if candidate_dt <= now_local:
            candidate_dt += timedelta(days=1)
    else:
        candidate_dt = datetime.combine(parsed_date, effective_time, tzinfo=tz)
        if is_bare_same_weekday and candidate_dt <= now_local:
            candidate_dt += timedelta(days=7)

    due_utc = candidate_dt.astimezone(timezone.utc)
    title = _strip_spans_for_title(norm_text, date_spans + time_spans, fallback=text_no_prio)

    return ParsedTaskInput(
        title=title,
        priority=priority,
        due_at_utc=due_utc,
        remind_at_utc=due_utc,
    )
