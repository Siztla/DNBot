from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


def next_month_day(today: date, day_num: int) -> date:
    """Ближайший день месяца, включая сегодня. 31-е в коротком месяце сдвигается на последний день."""
    if not 1 <= day_num <= 31:
        raise ValueError("день месяца от 1 до 31")
    year, month = today.year, today.month
    for _ in range(14):
        last = (date(year + (month == 12), 1 if month == 12 else month + 1, 1) - timedelta(days=1)).day
        candidate = date(year, month, min(day_num, last))
        if candidate >= today:
            return candidate
        month += 1
        if month == 13:
            month = 1
            year += 1
    raise RuntimeError("день ежемесячного платежа не найден")


def shift_days(doc_date: date, days: int) -> date:
    if days < 0:
        raise ValueError("срок оплаты не может быть отрицательным")
    return doc_date + timedelta(days=days)


def nearest_payment_day(start: date, weekdays: set[int]) -> date:
    allowed = {day for day in weekdays if 1 <= day <= 7}
    if not allowed:
        raise ValueError("не заданы платёжные дни")
    for offset in range(0, 370):
        candidate = start + timedelta(days=offset)
        if candidate.isoweekday() in allowed:
            return candidate
    raise RuntimeError("платёжный день не найден")


def parse_weekdays(raw: str | None) -> set[int]:
    found: set[int] = set()
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit() and 1 <= int(part) <= 7:
            found.add(int(part))
    return found or {1, 4}


def parse_user_date(raw: str) -> date | None:
    match = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{2,4})", (raw or "").strip())
    if not match:
        return None
    day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None


def as_timezone(value: datetime, timezone: str) -> datetime:
    zone = ZoneInfo(timezone)
    if value.tzinfo is None:
        return value.replace(tzinfo=zone)
    return value.astimezone(zone)


def today_in(timezone: str, now: datetime | None = None) -> date:
    current = now or datetime.now(ZoneInfo(timezone))
    return as_timezone(current, timezone).date()
