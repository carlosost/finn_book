"""Dates in the user's calendar (America/Sao_Paulo), never the host's UTC."""

import calendar
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from finn_book.domain.errors import ValidationError

TIMEZONE = ZoneInfo("America/Sao_Paulo")
MIN_DATE = date(1900, 1, 1)
MAX_DATE = date(2100, 12, 31)
# After the closing auction and the after-market.
B3_SESSION_END = time(18, 30)
_ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def today(now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(TIMEZONE).date()


def last_closed_day(now: datetime | None = None) -> date:
    """The newest day whose price can be called a close."""
    local = (now or datetime.now(UTC)).astimezone(TIMEZONE)
    return local.date() if local.time() >= B3_SESSION_END else local.date() - timedelta(days=1)


def parse_date(text: str | None) -> date:
    if not text:
        raise ValidationError("Informe a data.")
    try:
        parsed = date.fromisoformat(text) if _ISO.fullmatch(text) else None
    except ValueError:
        parsed = None
    if parsed is None or not MIN_DATE <= parsed <= MAX_DATE:
        raise ValidationError("Data inválida.")
    return parsed


def format_date(day: date) -> str:
    return day.strftime("%d/%m/%Y")


@dataclass(frozen=True)
class Period:
    """A date range including both ends; None means unbounded."""

    start: date | None = None
    end: date | None = None

    def __post_init__(self) -> None:
        if self.start and self.end and self.start > self.end:
            raise ValidationError("A data inicial deve ser anterior ou igual à data final.")

    def contains(self, day: date) -> bool:
        return (self.start is None or day >= self.start) and (self.end is None or day <= self.end)


def months_before(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def period_for(key: str | None, now: date, start: str | None = None, end: str | None = None) -> Period:
    month_end = now.replace(day=calendar.monthrange(now.year, now.month)[1])
    match key:
        case "month":
            return Period(now.replace(day=1), month_end)
        case "year":
            return Period(date(now.year, 1, 1), date(now.year, 12, 31))
        case "last12":
            return Period(months_before(now.replace(day=1), 11), month_end)
        case "custom":
            return Period(parse_date(start) if start else None, parse_date(end) if end else None)
        case _:
            return Period()
